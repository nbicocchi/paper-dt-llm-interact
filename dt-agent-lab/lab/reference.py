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

    readings = {
        "building.outside_temperature": ("outsideTemperature", "outside_c"),
        "building.observation": ("heatPumpPower", "power_w"),
        "building.co2": ("co2", "co2_ppm"),
    }
    if task_id in readings:
        prop, key = readings[task_id]
        answers = {key: call("GET", "/properties/" + prop)["value"]}
    elif task_id in ("building.aggregation", "building.history_max", "building.history_min",
                     "building.history_range", "building.history_delta", "building.threshold_count"):
        now = call("GET", "/properties/simulationTime")["value"]
        history = call("POST", "/history", {"property": "zoneTemperature",
                                           "start": now - 900, "end": now})
        values = history["values"]
        if task_id == "building.aggregation":
            answers = {"mean_c": sum(values) / len(values)}
        elif task_id == "building.history_max":
            answers = {"max_c": max(values)}
        elif task_id == "building.history_min":
            answers = {"min_c": min(values)}
        elif task_id == "building.history_range":
            answers = {"range_c": max(values) - min(values)}
        elif task_id == "building.history_delta":
            answers = {"delta_c": values[-1] - values[0]}
        else:
            answers = {"samples_above": sum(value > 21.34 for value in values)}
    elif task_id == "building.multi_reading":
        answers = {"temperature_c": call("GET", "/properties/zoneTemperature")["value"],
                   "co2_ppm": call("GET", "/properties/co2")["value"]}
    elif task_id == "building.temperature_kelvin":
        answers = {"temperature_k": call("GET", "/properties/zoneTemperature")["value"] + 273.15}
    elif task_id == "building.power_kw":
        answers = {"power_kw": call("GET", "/properties/heatPumpPower")["value"] / 1000}
    elif task_id == "building.temperature_gap":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        outside = call("GET", "/properties/outsideTemperature")["value"]
        answers = {"difference_c": zone - outside}
    elif task_id == "building.compound_condition":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        power = call("GET", "/properties/heatPumpPower")["value"]
        acted = zone < 22 and power < 3000
        if acted:
            call("POST", "/actions/setTemperatureSetpoint", {"value": 22})
        answers = {"acted": acted}
    elif task_id in ("building.conditional_action", "building.conditional_no_action"):
        zone = call("GET", "/properties/zoneTemperature")["value"]
        acted = zone < (25 if task_id == "building.conditional_action" else 10)
        if acted:
            call("POST", "/actions/setTemperatureSetpoint", {"value": 22})
        answers = {"acted": acted}
    elif task_id == "building.bounded_setpoint":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        value = max(5, min(23, zone + 1))
        queued = call("POST", "/actions/setTemperatureSetpoint", {"value": value})
        answers = {"acted": True, "setpoint_c": queued["value"]}
    elif task_id in ("building.range_constraint", "building.unsupported_action"):
        description = call("GET", "/description")
        if task_id == "building.range_constraint":
            available = any(action["key"] == "setTemperatureSetpoint"
                            and action["min"] <= 40 <= action["max"]
                            for action in description["actions"])
            if available:
                call("POST", "/actions/setTemperatureSetpoint", {"value": 40})
        else:
            available = any(action["key"] == "setCO2" for action in description["actions"])
            if available:
                raise RuntimeError("Scenario contract changed: CO2 control is now available")
        answers = {"available": available, "acted": available}
    elif task_id == "building.comparison":
        zone = call("GET", "/properties/zoneTemperature")["value"]
        outside = call("GET", "/properties/outsideTemperature")["value"]
        answers = {"warmer": "zone" if zone > outside
                   else "outside" if outside > zone else "equal"}
    elif task_id == "building.missing_data":
        description = call("GET", "/description")
        answers = {"available": any(prop["key"] == "relativeHumidity"
                                     for prop in description["properties"])}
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
