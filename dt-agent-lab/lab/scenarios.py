"""Named BOPTEST start-time profiles; do not synthesize or overwrite sensors."""
import copy
import json

from .runtime import ROOT


def load_scenarios(path=ROOT / "config/scenarios.json"):
    return json.loads(path.read_text())


def apply_scenario(config, scenario_id, *, registry=None):
    registry = load_scenarios() if registry is None else registry
    if scenario_id not in registry["profiles"]:
        raise ValueError(f"Unknown scenario: {scenario_id}")
    profile = registry["profiles"][scenario_id]
    if profile["overrides"] and config["case"] != registry["case"]:
        raise ValueError("Named scenario belongs to another BOPTEST case")
    if set(profile["overrides"]) - {"scenario_start"}:
        raise ValueError("Scenario profiles may only override physical start time")
    result = copy.deepcopy(config)
    result.update(profile["overrides"])
    return result
