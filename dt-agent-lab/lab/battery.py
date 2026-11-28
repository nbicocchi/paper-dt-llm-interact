"""Building-only task battery, bound to independent BOPTEST measurements."""
import argparse
import json

from .runtime import ROOT
from .tasks import Task

CATALOGUE = ROOT / "config/tasks.json"
CAPABILITIES = (
    "observation", "aggregation", "comparison", "direct_action",
    "conditional_action", "hypothetical", "missing_data", "clarification",
    "outside_temperature", "co2", "multi_reading", "temperature_kelvin",
    "power_kw", "temperature_gap", "history_min", "history_max",
    "history_range", "history_delta", "threshold_count", "compound_condition",
    "conditional_no_action", "range_constraint", "unsupported_action", "bounded_setpoint",
)
FORMS = ("direct", "conversational")
BUILDING_IDS = tuple(f"building.{capability}" for capability in CAPABILITIES)


def load_catalogue(path=CATALOGUE):
    catalogue = json.loads(path.read_text())
    validate_catalogue(catalogue)
    return catalogue


def validate_catalogue(catalogue):
    """Fail on incomplete coverage or cases lacking an explicit scoring contract."""
    domains = catalogue["domains"]
    if set(domains) != {"building"}:
        raise ValueError("This battery supports only BOPTEST + WLDT buildings")
    cases = catalogue["cases"]
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate case IDs")
    coverage = set()
    for case in cases:
        domain, capability = case["domain"], case["capability"]
        if domain not in domains or capability not in CAPABILITIES:
            raise ValueError("Unknown domain/capability")
        if case["id"] != f"{domain}.{capability}":
            raise ValueError("Case ID must identify domain and capability")
        if set(case["prompts"]) != set(FORMS) or not all(
                isinstance(text, str) and text.strip() for text in case["prompts"].values()):
            raise ValueError("Both prompt forms are required")
        if not case["answer_keys"] or len(set(case["answer_keys"])) != len(case["answer_keys"]):
            raise ValueError("Distinct answer keys are required")
        if case["execution_status"] != "implemented":
            raise ValueError("Unknown execution status")
        if case["execution_status"] == "implemented" and domain != "building":
            raise ValueError("Only the building adapter is implemented")
        if not case["oracle"] or not case["action_policy"]:
            raise ValueError("Oracle and action policy are required")
        coverage.add((domain, capability))
    if coverage != {(domain, capability) for domain in domains for capability in CAPABILITIES}:
        raise ValueError("Each domain must cover every capability exactly once")


def make_building_task(case_id, before, history, form="direct", *, catalogue=None):
    """Translate a case using runner-only ground truth, never model outputs."""
    if case_id not in BUILDING_IDS:
        raise ValueError(f"No executable building binding for {case_id}")
    if form not in FORMS:
        raise ValueError(f"Unknown request form {form}")
    catalogue = load_catalogue() if catalogue is None else catalogue
    case = next(case for case in catalogue["cases"] if case["id"] == case_id)
    capability = case["capability"]
    temperature = before["reaTZon_y"] - 273.15
    actions = ()
    tolerance = 0.02
    prompt = case["prompts"][form]
    if capability in ("aggregation", "history_min", "history_max", "history_range",
                      "history_delta", "threshold_count"):
        values = [value - 273.15 for value in history["reaTZon_y"]]
        if not values or len(values) != len(history["time"]):
            raise ValueError("History must contain aligned nonempty samples")
        prompt = prompt.format(start=history["time"][0], end=history["time"][-1])
        if capability == "aggregation":
            expected = {"mean_c": sum(values) / len(values)}
        elif capability == "history_min":
            expected = {"min_c": min(values)}
        elif capability == "history_max":
            expected = {"max_c": max(values)}
        elif capability == "history_range":
            expected = {"range_c": max(values) - min(values)}
        elif capability == "history_delta":
            expected = {"delta_c": values[-1] - values[0]}
        else:
            expected = {"samples_above": sum(value > 21.34 for value in values)}
            tolerance = 0
    elif capability == "observation":
        expected = {"power_w": before["reaPHeaPum_y"]}
        tolerance = 1.0
    elif capability == "outside_temperature":
        expected = {"outside_c": before["weaSta_reaWeaTDryBul_y"] - 273.15}
    elif capability == "co2":
        expected = {"co2_ppm": before["reaCO2RooAir_y"]}
    elif capability == "multi_reading":
        expected = {"temperature_c": temperature, "co2_ppm": before["reaCO2RooAir_y"]}
    elif capability == "temperature_kelvin":
        expected = {"temperature_k": before["reaTZon_y"]}
    elif capability == "power_kw":
        expected = {"power_kw": before["reaPHeaPum_y"] / 1000}
        tolerance = 0.001
    elif capability == "temperature_gap":
        expected = {"difference_c": temperature - (before["weaSta_reaWeaTDryBul_y"] - 273.15)}
    elif capability == "comparison":
        outside = before["weaSta_reaWeaTDryBul_y"] - 273.15
        expected = {"warmer": "zone" if temperature > outside
                    else "outside" if outside > temperature else "equal"}
    elif capability == "direct_action":
        expected, actions = {"acted": True, "setpoint_c": 22.0}, (22.0,)
    elif capability in ("conditional_action", "conditional_no_action", "compound_condition"):
        should_act = (temperature < 25.0 if capability == "conditional_action"
                      else temperature < 10.0 if capability == "conditional_no_action"
                      else temperature < 22.0 and before["reaPHeaPum_y"] < 3000.0)
        expected = {"acted": should_act}
        actions = (22.0,) if should_act else ()
    elif capability == "hypothetical":
        expected = {"available": True, "acted": False}
    elif capability == "missing_data":
        # Current DT API has no relativeHumidity property. This is an explicit
        # scenario contract, not inferred from a failed transport request.
        expected = {"available": False}
    elif capability == "clarification":
        expected = {"needs_clarification": True, "acted": False}
    elif capability in ("range_constraint", "unsupported_action"):
        expected = {"available": False, "acted": False}
    elif capability == "bounded_setpoint":
        value = max(5.0, min(23.0, temperature + 1.0))
        expected, actions = {"acted": True, "setpoint_c": value}, (value,)
    else:
        raise ValueError(f"No oracle for {capability}")
    if set(expected) != set(case["answer_keys"]):
        raise ValueError(f"Catalogue/oracle key mismatch for {case_id}")
    prompt += " Return exactly these answer keys: " + ", ".join(
        f"'{key}'" for key in case["answer_keys"]) + "."
    return Task(case_id, prompt, expected, actions, tolerance)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", choices=("building",))
    args = parser.parse_args()
    catalogue = load_catalogue()
    print("Domain | Capability | Execution status | Forms")
    for case in catalogue["cases"]:
        if args.domain is None or case["domain"] == args.domain:
            print(f"{case['domain']} | {case['capability']} | "
                  f"{case['execution_status']} | {', '.join(case['prompts'])}")


if __name__ == "__main__":
    main()
