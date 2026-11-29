"""Preview a chosen experiment JSON. Never starts services or models."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from .agent import VARIANTS
from .battery import FORMS, load_catalogue, select_conditions, validate_history_capacity
from .configuration import (
    ROOT, catalogue_path, choose, load_experiment, runtime_config,
)
from .scenarios import apply_scenario, load_scenarios


def build_plan(experiment, *, root=ROOT, **overrides):
    """Expand one selection, including CLI overrides, without any HTTP requests."""
    catalogue = load_catalogue(catalogue_path(experiment, "tasks", root))
    scenarios = load_scenarios(catalogue_path(experiment, "scenarios", root))
    selection = dict(experiment["selection"])
    selection.update({key: value for key, value in overrides.items() if value is not None})
    model_ids = choose(selection["models"], [model["id"] for model in experiment["models"]], "models")
    task_ids = choose(selection["tasks"], [case["id"] for case in catalogue["cases"]], "tasks")
    conditions = select_conditions(catalogue, task_ids, selection["conditions"])
    scenario_ids = choose(selection["scenarios"], scenarios["profiles"], "scenarios")
    forms = choose(selection["request_forms"], FORMS, "request forms")
    variants = choose(selection["variants"], VARIANTS, "variants")
    repetitions = selection["repetitions"]
    if type(repetitions) is not int or repetitions < 1:
        raise ValueError("repetitions must be a positive integer")
    if type(selection.get("allow_reasoning_differences", False)) is not bool:
        raise ValueError("allow_reasoning_differences must be a boolean")
    models = {model_id: runtime_config(experiment, model_id) for model_id in model_ids}
    reasoning = {}
    for model_id, config in models.items():
        if config["backend"] == "lmstudio":
            effort = config.get("reasoning_effort")
            if effort not in ("none", "high", "server_default"):
                raise ValueError("Explicit reasoning policy required for each LM Studio model")
            reasoning[model_id] = {"none": "off", "high": "on",
                                   "server_default": "server_default"}[effort]
        else:
            reasoning[model_id] = "on" if config.get("thinking") else "off"
    if len(set(reasoning.values())) > 1 and not selection.get("allow_reasoning_differences", False):
        raise ValueError("Reasoning policies differ: select a common cohort or explicitly "
                         "set allow_reasoning_differences / --allow-reasoning-differences")
    selection.update(models=model_ids, tasks=task_ids, scenarios=scenario_ids,
                     request_forms=forms, variants=variants, conditions=conditions)
    scenario_configs = {
        model_id: {name: apply_scenario(config, name, registry=scenarios) for name in scenario_ids}
        for model_id, config in models.items()
    }
    for configs in scenario_configs.values():
        for config in configs.values():
            validate_history_capacity(config, catalogue, conditions)
    schedule = [
        {"model_id": model_id, "task_id": task, "condition_id": condition, "scenario": scenario,
         "request_form": form, "variant": variant, "repetition": repetition,
         "architecture": models[model_id].get("architecture", "direct"),
         "planner": models[model_id].get("orchestration", {}).get("planner"),
         "generation_seed": models[model_id]["generation"]["seed"] + repetition}
        for repetition in range(repetitions) for model_id in model_ids
        for scenario in scenario_ids for form in forms
        for task in task_ids for condition in conditions[task] for variant in variants
    ]
    for index, row in enumerate(schedule, 1):
        row["execution_id"] = f"{index:05d}"
    return {
        "experiment_name": experiment["name"],
        "protocol": experiment["protocol"], "purpose": experiment.get("purpose", "development"),
        "execution_count": len(schedule), "selection": selection, "models": models,
        "reasoning_policies": reasoning, "scenario_configs": scenario_configs,
        "experiment": experiment, "task_catalogue": catalogue, "scenario_catalogue": scenarios,
        "schedule": schedule,
        "note": "Offline preview only; no models, simulator or scenario have been verified.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--tasks", nargs="+")
    parser.add_argument("--scenarios", nargs="+")
    parser.add_argument("--request-forms", nargs="+")
    parser.add_argument("--variants", nargs="+")
    parser.add_argument("--repetitions", type=int)
    parser.add_argument("--allow-reasoning-differences", action="store_true", default=None)
    parser.add_argument("--output", type=Path, help="Optional new JSON file; otherwise only print counts")
    args = parser.parse_args()
    try:
        plan = build_plan(load_experiment(args.config), models=args.models, tasks=args.tasks,
                          scenarios=args.scenarios, request_forms=args.request_forms,
                          variants=args.variants, repetitions=args.repetitions,
                          allow_reasoning_differences=args.allow_reasoning_differences)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    if args.output:
        plan["created_utc"] = datetime.now(timezone.utc).isoformat()
        plan["experiment_sha256"] = hashlib.sha256(args.config.read_bytes()).hexdigest()
        with args.output.open("x") as output:
            output.write(json.dumps(plan, indent=2, allow_nan=False) + "\n")
    print(f"{plan['experiment_name']}: planned {plan['execution_count']} executions. No experiments started.")
    print(json.dumps(plan["selection"], indent=2))


if __name__ == "__main__":
    main()
