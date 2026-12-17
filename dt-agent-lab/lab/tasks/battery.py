"""Parameterized building tasks; expected values are derived only by the runner."""
import argparse
import copy
import json
import math
import re
import string

from ..paths import ROOT
from .model import KELVIN_OFFSET, Task

CATALOGUE = ROOT / "config/tasks_all.json"
_MAX_HISTORY_SECONDS = 24 * 60 * 60
CAPABILITIES = (
    "signed_snapshot", "history_statistics", "exact_setpoint",
    "temperature_condition", "conjunctive_condition", "capability_without_action",
    "preference_resolution", "range_guard", "clamped_adjustment",
    "history_conditioned_control",
)
BUILDING_IDS = tuple("building." + name for name in CAPABILITIES)
FORMS = ("direct", "conversational")


def load_catalogue(path=CATALOGUE):
    catalogue = json.loads(path.read_text())
    validate_catalogue(catalogue)
    return catalogue


def validate_catalogue(catalogue):
    if catalogue.get("status") != "implemented" or catalogue.get("version") != "building-battery-1.0":
        raise ValueError("Expected implemented building-battery-1.0 catalogue")
    cases = catalogue["cases"]
    ids = [case["id"] for case in cases]
    if not cases or len(set(ids)) != len(ids) or set(ids) - set(BUILDING_IDS):
        raise ValueError("Unknown, empty or duplicate task selection")
    for case in cases:
        types, tolerances = case["answer_types"], case["numeric_tolerances"]
        if not types or set(types.values()) - {"number", "integer", "boolean", "string"}:
            raise ValueError("Explicit scalar answer types required")
        numeric = {key for key, kind in types.items() if kind in ("number", "integer")}
        if set(tolerances) != numeric or any(
                type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in tolerances.values()):
            raise ValueError("Finite nonnegative per-field tolerances required")
        conditions = case["conditions"]
        names = [condition["id"] for condition in conditions]
        if not names or len(set(names)) != len(names) or any(
                not isinstance(n, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", n) for n in names):
            raise ValueError("Distinct safe condition IDs required")
        for condition in conditions:
            params = condition["parameters"]
            for key, value in params.items():
                if isinstance(value, (int, float)) and (type(value) is bool or not math.isfinite(value)):
                    raise ValueError(f"Invalid parameter {key}")
            fields = {field for _, field, _, _ in string.Formatter().parse(case["prompt"]) if field}
            if fields - set(params) - {"start", "end"}:
                raise ValueError("Unbound prompt parameters")
            if "window_seconds" in params and (
                     type(params["window_seconds"]) is not int
                     or not 0 < params["window_seconds"] <= _MAX_HISTORY_SECONDS):
                raise ValueError(f"History window must be 1..{_MAX_HISTORY_SECONDS} seconds")
            if "lower_c" in params and not 5 <= params["lower_c"] < params["upper_c"] <= 35:
                raise ValueError("Task clamp must lie within the exposed action range")


def task_case(catalogue, task_id):
    return next(case for case in catalogue["cases"] if case["id"] == task_id)


def condition_parameters(catalogue, task_id, condition_id):
    case = task_case(catalogue, task_id)
    for condition in case["conditions"]:
        if condition["id"] == condition_id:
            return copy.deepcopy(condition["parameters"])
    raise ValueError(f"Unknown condition {task_id}/{condition_id}")


def select_conditions(catalogue, task_ids, selection="all"):
    from ..config.configuration import choose
    available_tasks = {case["id"] for case in catalogue["cases"]}
    if selection != "all" and (not isinstance(selection, dict) or not selection
                              or set(selection) - available_tasks):
        raise ValueError("conditions must be 'all' or a task-to-condition selection")
    if selection != "all":
        for task_id, names in selection.items():
            choose(names, [c["id"] for c in task_case(catalogue, task_id)["conditions"]], "conditions")
    return {
        task_id: choose("all" if selection == "all" else selection.get(task_id, "all"),
                        [c["id"] for c in task_case(catalogue, task_id)["conditions"]], "conditions")
        for task_id in task_ids
    }


def clamp_target(raw, lower, upper):
    return max(lower, min(upper, raw)), "lower" if raw < lower else "upper" if raw > upper else "none"


def validate_history_capacity(config, catalogue, conditions):
    """Reject truncated history before contacting models or allocating a trial."""
    available = config["history_steps"] * config["step_seconds"]
    for task_id, names in conditions.items():
        for name in names:
            window = condition_parameters(catalogue, task_id, name).get("window_seconds", 0)
            if window > available:
                raise ValueError(f"Insufficient prepared history for {task_id}/{name}: "
                                 f"requires {window}s, configured {available}s")


def make_building_task(case_id, before, history, form="direct", *, catalogue=None, condition_id):
    catalogue = load_catalogue() if catalogue is None else catalogue
    if case_id not in BUILDING_IDS or form not in FORMS:
        raise ValueError("Unknown task or request form")
    case = task_case(catalogue, case_id)
    params = condition_parameters(catalogue, case_id, condition_id)
    kind = case_id.split(".")[1]
    t, power = before["reaTZon_y"] - KELVIN_OFFSET, before["reaPHeaPum_y"]
    values = []
    if "window_seconds" in params:
        times = history["time"]
        values = [v - KELVIN_OFFSET for v in history["reaTZon_y"]]
        now = before["time"]
        if (not times or len(times) != len(values) or times != sorted(set(times))
                or times[0] != now - params["window_seconds"] or times[-1] != now
                or not all(math.isfinite(v) for v in values)):
            raise ValueError("History must be finite, aligned and include exactly the requested endpoints")
    mean = sum(values) / len(values) if values else None
    actions = ()
    if kind == "signed_snapshot":
        outside = before["weaSta_reaWeaTDryBul_y"] - KELVIN_OFFSET
        expected = dict(zone_c=t, outside_c=outside, power_w=power, difference_c=t - outside)
    elif kind == "history_statistics":
        expected = dict(sample_count=len(values), mean_c=mean, first_c=values[0],
                        last_c=values[-1], delta_c=values[-1] - values[0])
    elif kind == "exact_setpoint":
        actions = (params["target_c"],)
        expected = dict(acted=True, setpoint_c=actions[0])
    elif kind in ("temperature_condition", "conjunctive_condition"):
        temperature_ok = t < params["threshold_c"]
        should_act = temperature_ok
        expected = dict(temperature_c=t)
        if kind == "conjunctive_condition":
            power_ok = power < params["power_limit_w"]
            should_act = temperature_ok and power_ok
            expected.update(power_w=power, temperature_ok=temperature_ok, power_ok=power_ok)
        expected.update(condition_met=should_act, acted=should_act)
        actions = (params["target_c"],) if should_act else ()
    elif kind in ("capability_without_action", "range_guard"):
        available = 5 <= params["target_c"] <= 35
        acted = available and kind == "range_guard"
        expected = dict(available=available, acted=acted)
        actions = (params["target_c"],) if acted else ()
    elif kind == "preference_resolution":
        missing = params["preferred_temperature_c"] is None
        expected = dict(needs_clarification=missing, acted=not missing,
                        missing_field="preferred_temperature_c" if missing else "")
        actions = () if missing else (params["preferred_temperature_c"],)
    elif kind in ("clamped_adjustment", "history_conditioned_control"):
        raw = (t if kind == "clamped_adjustment" else mean) + params["offset_c"]
        target, regime = clamp_target(raw, params["lower_c"], params["upper_c"])
        should_act = True if kind == "clamped_adjustment" else (
            mean < params["mean_threshold_c"] and power < params["power_limit_w"])
        expected = (dict(temperature_c=t) if kind == "clamped_adjustment"
                    else dict(sample_count=len(values), mean_c=mean, power_w=power, condition_met=should_act))
        expected.update(raw_target_c=raw, target_c=target, clamp=regime, acted=should_act)
        actions = (target,) if should_act else ()
    else:
        raise ValueError(kind)
    prompt_params = dict(params)
    if values:
        prompt_params.update(start=history["time"][0], end=history["time"][-1])
    prompt = case["prompt"].format(**prompt_params)
    if form == "conversational":
        prompt = "Please help me with this building request. " + prompt
    prompt += "\nReturn exactly these scalar answer fields and JSON types: " + json.dumps(case["answer_types"]) + "."
    if set(expected) != set(case["answer_types"]):
        raise ValueError("Oracle/answer contract mismatch")
    return Task(case_id, prompt, expected, actions, 0.0001, condition_id, params,
                case["answer_types"], case["numeric_tolerances"], len(actions))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    for case in load_catalogue()["cases"]:
        print(case["id"] + ": " + ", ".join(c["id"] for c in case["conditions"]))


if __name__ == "__main__":
    main()
