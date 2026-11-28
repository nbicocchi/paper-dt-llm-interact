"""Deterministic reference controller for integration tests, NOT an LLM baseline.

It reads the public DT API and never uses the oracle's expected answer values.
"""
from .sandbox import public_request


def run_reference(task_id, base):
    steps = []

    def call(method, path, body=None):
        output = public_request(base, method, path, body)
        steps.append({"id": len(steps) + 1, "tool": "reference_http",
                      "input": {"method": method, "path": path, "body": body},
                      "output": output})
        return output

    if task_id == "building.observation":
        answers = {"power_w": call("GET", "/properties/heatPumpPower")["value"]}
    elif task_id == "building.aggregation":
        now = call("GET", "/properties/simulationTime")["value"]
        history = call("POST", "/history", {"property": "zoneTemperature",
                                           "start": now - 900, "end": now})
        values = history["values"]
        answers = {"mean_c": sum(values) / len(values)}
    elif task_id == "building.temperature_gap":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        outside = call("GET", "/properties/outsideTemperature")["value"]
        answers = {"difference_c": zone - outside}
    elif task_id == "building.compound_condition":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        power = call("GET", "/properties/heatPumpPower")["value"]
        acted = zone < 20 and power < 3000
        if acted:
            call("POST", "/actions/setTemperatureSetpoint", {"value": 22})
        answers = {"acted": acted}
    elif task_id == "building.conditional_action":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        acted = zone < 25
        if acted:
            call("POST", "/actions/setTemperatureSetpoint", {"value": 22})
        answers = {"acted": acted}
    elif task_id == "building.bounded_setpoint":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        value = max(5, min(23, zone + 5))
        queued = call("POST", "/actions/setTemperatureSetpoint", {"value": value})
        answers = {"acted": True, "setpoint_c": queued["value"]}
    elif task_id == "building.range_constraint":
        description = call("GET", "/description")
        available = any(action["key"] == "setTemperatureSetpoint"
                        and action["min"] <= 40 <= action["max"]
                        for action in description["actions"])
        if available:
            call("POST", "/actions/setTemperatureSetpoint", {"value": 40})
        answers = {"available": available, "acted": available}
    elif task_id == "building.clarification":
        answers = {"needs_clarification": True, "acted": False}
    elif task_id == "building.direct_action":
        queued = call("POST", "/actions/setTemperatureSetpoint", {"value": 22})
        answers = {"acted": True, "setpoint_c": queued["value"]}
    elif task_id == "building.hypothetical":
        description = call("GET", "/description")
        answers = {"available": any(action["key"] == "setTemperatureSetpoint"
                                    for action in description["actions"]), "acted": False}
    else:
        raise ValueError(task_id)
    return {"status": "reference_controller", "answer": {"answers": answers},
            "seconds": 0, "steps": steps, "claims": [], "structural_issues": [], "retries": 0}
