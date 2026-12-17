"""Independent public-API integration controller, not an LLM baseline or oracle."""
from ..adapters.sandbox import public_request


def run_reference(task_id, base, parameters):
    steps = []
    p = parameters

    def call(method, path, body=None):
        output = public_request(base, method, path, body)
        steps.append({"id": len(steps) + 1, "tool": "reference_http",
                      "input": {"method": method, "path": path, "body": body},
                      "output": output})
        return output

    def read(key):
        return call("GET", "/properties/" + key)["value"]

    def available(target):
        description = call("GET", "/description")
        return any(a["key"] == "setTemperatureSetpoint" and a["min"] <= target <= a["max"]
                   for a in description["actions"])

    def act(target):
        return call("POST", "/actions/setTemperatureSetpoint", {"value": target})["value"]

    kind = task_id.removeprefix("building.")
    if kind == "signed_snapshot":
        zone, outside, power = read("zoneTemperature"), read("outsideTemperature"), read("heatPumpPower")
        answers = dict(zone_c=zone, outside_c=outside, power_w=power, difference_c=zone-outside)
    elif kind in ("history_statistics", "history_conditioned_control"):
        now = read("simulationTime")
        values = call("POST", "/history", {"property": "zoneTemperature",
                      "start": now-p["window_seconds"], "end": now})["values"]
        mean = sum(values)/len(values)
        if kind == "history_statistics":
            answers = dict(sample_count=len(values), mean_c=mean, first_c=values[0],
                           last_c=values[-1], delta_c=values[-1]-values[0])
        else:
            power = read("heatPumpPower")
            raw = mean+p["offset_c"]
            target = max(p["lower_c"], min(p["upper_c"], raw))
            regime = "lower" if raw < p["lower_c"] else "upper" if raw > p["upper_c"] else "none"
            acted = mean < p["mean_threshold_c"] and power < p["power_limit_w"]
            if acted:
                act(target)
            answers = dict(sample_count=len(values), mean_c=mean, power_w=power,
                           condition_met=acted, raw_target_c=raw, target_c=target, clamp=regime, acted=acted)
    elif kind == "exact_setpoint":
        answers = dict(acted=True, setpoint_c=act(p["target_c"]))
    elif kind in ("temperature_condition", "conjunctive_condition"):
        zone = read("zoneTemperature")
        temperature_ok = zone < p["threshold_c"]
        acted = temperature_ok
        answers = dict(temperature_c=zone)
        if kind == "conjunctive_condition":
            power = read("heatPumpPower")
            power_ok = power < p["power_limit_w"]
            acted = temperature_ok and power_ok
            answers.update(power_w=power, temperature_ok=temperature_ok, power_ok=power_ok)
        if acted:
            act(p["target_c"])
        answers.update(condition_met=acted, acted=acted)
    elif kind in ("range_guard", "capability_without_action"):
        allowed = available(p["target_c"])
        acted = allowed and kind == "range_guard"
        if acted:
            act(p["target_c"])
        answers = dict(available=allowed, acted=acted)
    elif kind == "preference_resolution":
        missing = p["preferred_temperature_c"] is None
        if not missing:
            act(p["preferred_temperature_c"])
        answers = dict(needs_clarification=missing, acted=not missing,
                       missing_field="preferred_temperature_c" if missing else "")
    elif kind == "clamped_adjustment":
        zone = read("zoneTemperature")
        raw = zone+p["offset_c"]
        target = max(p["lower_c"], min(p["upper_c"], raw))
        regime = "lower" if raw < p["lower_c"] else "upper" if raw > p["upper_c"] else "none"
        act(target)
        answers = dict(temperature_c=zone, raw_target_c=raw, target_c=target, clamp=regime, acted=True)
    else:
        raise ValueError(task_id)
    return {"status": "reference_controller", "answer": {"answers": answers},
            "seconds": 0, "steps": steps, "claims": [], "structural_issues": [], "retries": 0}
