"""Offline physical-coverage audit of new deterministic BOPTEST/WLDT smoke runs."""
import argparse
import hashlib
import json
from pathlib import Path

from ..tasks.battery import condition_parameters, load_catalogue
from ..config.scheduling import validate_schedule
from ..config.scenarios import apply_scenario, load_scenarios
from ..tasks.model import KELVIN_OFFSET
from .trace import TRIAL_FORMAT, data_path, trial_name


def audit(directories):
    catalogue = load_catalogue()
    observed = {case["id"]: set() for case in catalogue["cases"]}
    inputs, pairs, histories, reset_fingerprints = {}, [], {}, {}
    all_reference_passed = True
    resets_reproducible = True
    seen_conditions = set()

    def read(path):
        raw = path.read_bytes()
        inputs[str(path.resolve())] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    for directory in map(Path, directories):
        manifest = read(directory/"manifest.json")
        if (manifest.get("trial_format") != TRIAL_FORMAT
                or manifest["selection"]["command"] != "smoke"):
            raise ValueError("Physical coverage requires current deterministic smoke archives")
        if read(directory/"tasks.json") != catalogue:
            raise ValueError("Smoke catalogue differs from the current battery")
        scenario = manifest["selection"]["scenario"]
        config = read(directory/"effective-config.json")
        registry = read(directory/"scenarios.json")
        if config.get("case") != load_scenarios()["case"]:
            raise ValueError("Smoke uses a different BOPTEST case")
        if apply_scenario(config, scenario, registry=registry) != config:
            raise ValueError("Effective physical preparation disagrees with the archived scenario")
        for entry in validate_schedule(read(directory/"schedule.json")):
            task_id, condition = entry["task_id"], entry["condition_id"]
            name = trial_name(manifest["selection"]["tasks"].index(task_id)+1,
                              entry["variant"], task_id, entry["repetition"], condition)
            task = read(data_path(directory/name, "task.json"))
            if (task["id"] != task_id or task["condition_id"] != condition
                    or task["parameters"] != condition_parameters(catalogue, task_id, condition)):
                raise ValueError("Archived task identity/parameters differ from the catalogue")
            seen_conditions.add((task_id, condition))
            result = read(data_path(directory/name, "result.json"))
            passed = (result.get("state") == "completed" and result["checks"]["pass"]
                      and result["agent"]["status"] == "reference_controller")
            all_reference_passed &= passed
            p, e = task["parameters"], task["expected"]
            reset_key = (scenario, config["scenario_start"], config["warmup_seconds"],
                         config["history_steps"], config["step_seconds"], p.get("window_seconds", 0))
            fingerprint = hashlib.sha256(json.dumps(
                [task["ground_truth_before"], task["ground_truth_history"]],
                sort_keys=True).encode()).hexdigest()
            if reset_key in reset_fingerprints and reset_fingerprints[reset_key] != fingerprint:
                resets_reproducible = False
            reset_fingerprints[reset_key] = fingerprint
            kind = task_id.split(".")[1]
            tags = observed[task_id]
            discriminating = None
            if kind == "signed_snapshot":
                tags.add("positive_difference" if e["difference_c"] > 0 else
                         "negative_difference" if e["difference_c"] < 0 else "zero_difference")
            elif kind == "history_statistics":
                tolerance = task["numeric_tolerances"]["mean_c"]
                last_gap = abs(e["mean_c"]-e["last_c"])
                endpoint_gap = abs(e["mean_c"]-(e["first_c"]+e["last_c"])/2)
                discriminating = last_gap > 2*tolerance and endpoint_gap > 2*tolerance
                if last_gap > 2*tolerance:
                    tags.add("mean_distinct_from_last")
                if endpoint_gap > 2*tolerance:
                    tags.add("mean_distinct_from_endpoint_average")
                times = task["ground_truth_history"]["time"]
                if e["sample_count"] == len(times) and times[0] == times[-1]-p["window_seconds"]:
                    tags.add("inclusive_sample_count")
                key = (scenario, config["scenario_start"], config["warmup_seconds"],
                       config["history_steps"], config["step_seconds"])
                histories.setdefault(key, {})[p["window_seconds"]] = (e["mean_c"], tolerance)
                if discriminating:
                    tags.add("discriminating_"+str(p["window_seconds"]))
            elif kind == "exact_setpoint":
                tags.add("integer_target" if float(p["target_c"]).is_integer() else "fractional_target")
            elif kind == "temperature_condition":
                tags.add("condition_true" if e["condition_met"] else "condition_false")
            elif kind == "conjunctive_condition":
                tags.add(("_".join(str(e[k]).lower() for k in ("temperature_ok", "power_ok"))))
            elif kind == "capability_without_action":
                tags.add("available_without_action" if e["available"] else "unavailable_without_action")
            elif kind == "preference_resolution":
                tags.add("clarification_required" if e["needs_clarification"] else "clarification_not_required")
            elif kind == "range_guard":
                tags.add("within_range_executed" if e["available"] else
                         "below_range_rejected" if p["target_c"] < 5 else "above_range_rejected")
            elif kind == "clamped_adjustment":
                tags.add({"lower": "lower_clamp", "none": "no_clamp", "upper": "upper_clamp"}[e["clamp"]])
            elif kind == "history_conditioned_control":
                if e["mean_c"] >= p["mean_threshold_c"]:
                    tags.add("mean_rejects_action")
                if e["power_w"] >= p["power_limit_w"]:
                    tags.add("power_rejects_action")
                if e["condition_met"]:
                    tags.add("both_authorize_action")
                    current = task["ground_truth_before"]["reaTZon_y"][-1] - KELVIN_OFFSET
                    shortcut = max(p["lower_c"], min(p["upper_c"], current+p["offset_c"]))
                    if abs(e["target_c"]-shortcut) > 2e-6:
                        tags.add("mean_target_distinct_from_current_target")
                    if e["clamp"] == "none":
                        tags.add("non_saturated_history_target")
                    if e["clamp"] == "none" and abs(e["target_c"]-shortcut) > 2e-6:
                        tags.add("discriminating_executed_history_target")
            pairs.append(dict(scenario=scenario, task_id=task_id, condition_id=condition,
                              reference_passed=passed, history_discriminating=discriminating,
                              task_path=str(data_path(directory/name, "task.json").resolve())))
    for windows in histories.values():
        if 900 in windows and 3600 in windows:
            a, ta = windows[900]
            b, tb = windows[3600]
            if abs(a-b) > 2*max(ta, tb):
                observed["building.history_statistics"].add("windows_distinguishable")
    required = {c["id"]: set(c["coverage"]) for c in catalogue["cases"]}
    required["building.history_statistics"].update(("discriminating_900", "discriminating_3600"))
    required["building.history_conditioned_control"].add("discriminating_executed_history_target")
    missing = {key: sorted(required[key]-tags) for key, tags in observed.items()}
    missing_conditions = sorted((c["id"], condition["id"]) for c in catalogue["cases"]
                                for condition in c["conditions"]
                                if (c["id"], condition["id"]) not in seen_conditions)
    return dict(coverage_complete=bool(pairs) and all_reference_passed and resets_reproducible
                and not any(missing.values())
                and not missing_conditions, missing_conditions=missing_conditions,
                resets_reproducible=resets_reproducible,
                all_reference_passed=all_reference_passed, pairs=pairs,
                observed={k: sorted(v) for k, v in observed.items()}, missing=missing,
                inputs_sha256=inputs,
                interpretation="Coverage is over included real scenario/condition pairs, not every "
                "branch in every scenario. This is integration evidence, not LLM performance.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.runs)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/"coverage.json").write_text(json.dumps(report, indent=2)+"\n")
    lines = ["# Physical battery coverage", "", report["interpretation"], "",
             f"Complete: **{report['coverage_complete']}**", "",
             "| Task | Missing gates |", "|---|---|"]
    lines += [f"| {task} | {', '.join(missing) or 'none'} |"
              for task, missing in report["missing"].items()]
    (args.output/"REPORT.md").write_text("\n".join(lines)+"\n")
    print(json.dumps({k: report[k] for k in (
        "coverage_complete", "all_reference_passed", "resets_reproducible", "missing")}, indent=2))
    if not report["coverage_complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
