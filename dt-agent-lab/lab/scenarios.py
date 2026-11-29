"""Named BOPTEST start-time profiles; do not synthesize or overwrite sensors."""
import copy
import json

from .runtime import ROOT


def validate_scenarios(registry):
    if not isinstance(registry, dict) or not isinstance(registry.get("case"), str) or not registry["case"]:
        raise ValueError("Scenario catalogue requires a BOPTEST case")
    profiles = registry.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("Scenario catalogue requires nonempty profiles")
    for name, profile in profiles.items():
        if not isinstance(name, str) or not name or not isinstance(profile, dict):
            raise ValueError("Invalid scenario profile")
        overrides = profile.get("overrides")
        if not isinstance(overrides, dict) or set(overrides) - {"scenario_start"}:
            raise ValueError("Scenario profiles may only override physical start time")
        if "scenario_start" in overrides and (
                type(overrides["scenario_start"]) is not int or overrides["scenario_start"] < 0):
            raise ValueError("Scenario start must be a nonnegative integer")
        if name == "configured" and overrides:
            raise ValueError("configured must preserve the explicit experiment runtime")
    return registry


def load_scenarios(path=ROOT / "config/scenarios.json"):
    return validate_scenarios(json.loads(path.read_text()))


def apply_scenario(config, scenario_id, *, registry=None):
    registry = load_scenarios() if registry is None else registry
    validate_scenarios(registry)
    if scenario_id not in registry["profiles"]:
        raise ValueError(f"Unknown scenario: {scenario_id}")
    profile = registry["profiles"][scenario_id]
    if config["case"] != registry["case"]:
        raise ValueError("Scenario belongs to another BOPTEST case")
    result = copy.deepcopy(config)
    result.update(profile["overrides"])
    return result
