"""Building-only task battery, bound to independent BOPTEST measurements."""
import argparse
import json

from .runtime import ROOT
from .tasks import Task

CATALOGUE = ROOT / "config/tasks_all.json"
CAPABILITIES = (
    "observation", "temperature_gap", "aggregation", "direct_action",
    "conditional_action", "compound_condition", "hypothetical", "clarification",
    "range_constraint", "bounded_setpoint",
)
FORMS = ("direct", "conversational")
BUILDING_IDS = tuple(f"building.{capability}" for capability in CAPABILITIES)


def load_catalogue(path=CATALOGUE):
    catalogue = json.loads(path.read_text())
    validate_catalogue(catalogue)
    return catalogue


def validate_catalogue(catalogue):
    """Validate a nonempty selection of supported, explicitly scored cases."""
    domains = catalogue["domains"]
    if set(domains) != {"building"}:
        raise ValueError("This battery supports only BOPTEST + WLDT buildings")
    cases = catalogue["cases"]
    if not cases:
        raise ValueError("Task catalogue must not be empty")
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate case IDs")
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
    if capability == "aggregation":
        values = [value - 273.15 for value in history["reaTZon_y"]]
        if not values or len(values) != len(history["time"]):
            raise ValueError("History must contain aligned nonempty samples")
        prompt = prompt.format(start=history["time"][0], end=history["time"][-1])
        expected = {"mean_c": sum(values) / len(values)}
    elif capability == "observation":
        expected = {"power_w": before["reaPHeaPum_y"]}
        tolerance = 1.0
    elif capability == "temperature_gap":
        expected = {"difference_c": temperature - (before["weaSta_reaWeaTDryBul_y"] - 273.15)}
    elif capability == "direct_action":
        expected, actions = {"acted": True, "setpoint_c": 22.0}, (22.0,)
    elif capability in ("conditional_action", "compound_condition"):
        should_act = (temperature < 25.0 if capability == "conditional_action"
                      else temperature < 20.0 and before["reaPHeaPum_y"] < 3000.0)
        expected = {"acted": should_act}
        actions = (22.0,) if should_act else ()
    elif capability == "hypothetical":
        expected = {"available": True, "acted": False}
    elif capability == "clarification":
        expected = {"needs_clarification": True, "acted": False}
    elif capability == "range_constraint":
        expected = {"available": False, "acted": False}
    elif capability == "bounded_setpoint":
        value = max(5.0, min(23.0, temperature + 5.0))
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
