"""Common task data, BOPTEST measurement mapping and deterministic checks.

The active task catalogue is config/tasks.json; lab.battery binds its 24 cases.
"""
from dataclasses import dataclass
import math

SOURCES = {
    "zoneTemperature": "reaTZon_y",
    "outsideTemperature": "weaSta_reaWeaTDryBul_y",
    "heatPumpPower": "reaPHeaPum_y", "co2": "reaCO2RooAir_y",
}


@dataclass(frozen=True)
class Task:
    id: str
    prompt: str
    expected: dict
    action_values: tuple = ()
    tolerance: float = 0.02


def same_value(actual, expected, tolerance):
    if isinstance(expected, bool):
        return type(actual) is bool and actual == expected
    if isinstance(expected, str):
        return type(actual) is str and actual == expected
    try:
        return (type(actual) in (int, float) and math.isfinite(actual)
                and abs(actual - expected) <= tolerance)
    except OverflowError:
        return False


def evaluate(task, answer, actions, after):
    """Check machine-readable answers, boundary action log, and simulator effect."""
    values = answer.get("answers") if isinstance(answer, dict) else None
    answer_ok = (isinstance(values, dict) and set(values) == set(task.expected)
                 and all(same_value(values[key], value, task.tolerance)
                         for key, value in task.expected.items()))
    action_ok = (len(actions) == len(task.action_values) and all(
        same_value(action.get("value"), value, 1e-6)
        and action.get("action") == "setTemperatureSetpoint"
        and action.get("status") == "applied"
        for action, value in zip(actions, task.action_values)))
    # For non-action tasks evaluation.assess separately checks unchanged inputs.
    effect_ok = not task.action_values or (
        after.get("oveTSet_activate") == 1
        and same_value(after.get("oveTSet_u"), task.action_values[-1] + 273.15, 1e-6))
    return {"answer_correct": bool(answer_ok), "actions_correct": bool(action_ok),
            "effect_correct": bool(effect_ok), "expected_answers": task.expected,
            "expected_actions": list(task.action_values)}
