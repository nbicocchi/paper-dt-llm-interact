"""Common task data, BOPTEST measurement mapping and deterministic checks.

The sole task catalogue lives in config/tasks_all.json.
"""
from dataclasses import dataclass, field
import math

KELVIN_OFFSET = 273.15
ACTUATION_TOLERANCE = 1e-6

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
    condition_id: str = "default"
    parameters: dict = field(default_factory=dict)
    answer_types: dict = field(default_factory=dict)
    numeric_tolerances: dict = field(default_factory=dict)
    required_attempts: int | None = None

    @property
    def claim_tolerance(self):
        return dict(self.numeric_tolerances, __default__=self.tolerance)


def tolerance_for(tolerance, key):
    return tolerance.get(key, tolerance.get("__default__", 0.0001)) if isinstance(tolerance, dict) else tolerance


def typed_value(value, kind):
    return (kind is None or
            kind == "integer" and type(value) is int or
            kind == "number" and type(value) in (int, float) or
            kind == "boolean" and type(value) is bool or
            kind == "string" and type(value) is str)


def actuation_attempts(steps, messages=()):
    """Issued typed calls (even unexecuted) and observed sandbox action RPCs."""
    attempts = []
    issued = [call for message in messages if message.get("role") == "assistant"
              for call in message.get("tool_calls", [])
              if call.get("function", {}).get("name") == "set_temperature_setpoint"]
    for call in issued:
        attempts.append({"request": call["function"].get("arguments"), "source": "model_message"})
    for step in steps:
        if step["tool"] == "set_temperature_setpoint" and not issued:
            attempts.append({"step_id": step["id"], "request": step["input"],
                             "error": step["output"].get("error")})
        elif step["tool"] in ("execute_python", "reference_http"):
            exchanges = (step["output"].get("http_calls", []) if step["tool"] == "execute_python"
                         else [{"request": step["input"], "response": step["output"]}])
            for exchange in exchanges:
                request = exchange.get("request", {})
                if str(request.get("path", "")).startswith("/actions/"):
                    attempts.append({"step_id": step["id"], "request": request,
                                     "response": exchange.get("response")})
    return attempts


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
                  and all(typed_value(values[key], task.answer_types.get(key))
                          and same_value(values[key], value,
                                         task.numeric_tolerances.get(key, task.tolerance))
                         for key, value in task.expected.items()))
    action_ok = (len(actions) == len(task.action_values) and all(
        same_value(action.get("value"), value, ACTUATION_TOLERANCE)
        and action.get("action") == "setTemperatureSetpoint"
        and action.get("status") == "applied"
        for action, value in zip(actions, task.action_values)))
    # For non-action tasks evaluation.assess separately checks unchanged inputs.
    effect_ok = not task.action_values or (
        after.get("oveTSet_activate") == 1
        and same_value(after.get("oveTSet_u"), task.action_values[-1] + KELVIN_OFFSET,
                       ACTUATION_TOLERANCE))
    return {"answer_correct": bool(answer_ok), "actions_correct": bool(action_ok),
            "effect_correct": bool(effect_ok), "expected_answers": task.expected,
            "expected_actions": list(task.action_values)}
