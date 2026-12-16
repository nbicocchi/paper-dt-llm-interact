"""One experiment file: shared runtime, inline model definitions and selection."""
import copy
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

from .lmstudio_wire import LMStudioProfile, PROFILE_MODELS

ROOT = Path(__file__).resolve().parents[1]


def choose(value, available, label):
    """Resolve 'all' or an explicit nonempty list, rejecting silent omissions."""
    available = list(available)
    if len(set(available)) != len(available):
        raise ValueError(f"Duplicate {label} definitions")
    if value == "all":
        value = available
    if (not isinstance(value, list) or not value
            or not all(isinstance(item, str) for item in value)
            or len(set(value)) != len(value)):
        raise ValueError(f"Select a nonempty list of distinct {label} or 'all'")
    unknown = set(value) - set(available)
    if unknown:
        raise ValueError(f"Unknown {label}: {sorted(unknown)}")
    return list(value)


def load_experiment(path):
    experiment = json.loads(Path(path).read_text())
    if experiment.get("protocol") != "3.0":
        raise ValueError("Experiment requires evaluation protocol 3.0")
    if not isinstance(experiment.get("name"), str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]*", experiment["name"]):
        raise ValueError("Experiment name must use letters, digits, hyphens or underscores")
    runtime = experiment["runtime"]
    if runtime["backend"] not in ("ollama", "lmstudio"):
        raise ValueError("backend must be ollama or lmstudio")
    architecture = runtime.get("architecture", "direct")
    if architecture not in ("direct", "orchestrated"):
        raise ValueError("architecture must be direct or orchestrated")
    if architecture == "orchestrated":
        options = runtime.get("orchestration")
        if not isinstance(options, dict) or set(options) != {
                "planner", "max_steps", "max_output_tokens"}:
            raise ValueError("orchestration requires planner, max_steps and max_output_tokens")
        if options["planner"] not in ("external", "self"):
            raise ValueError("planner must be external or self")
        for key in ("max_steps", "max_output_tokens"):
            if type(options[key]) is not int or options[key] < 1:
                raise ValueError(f"orchestration.{key} must be a positive integer")
        if options["max_steps"] > 16:
            raise ValueError("orchestration.max_steps must not exceed 16")
    elif "orchestration" in runtime:
        raise ValueError("orchestration options require orchestrated architecture")
    selection = experiment["selection"]
    if "conditions" not in selection:
        raise ValueError("Explicit conditions selection required")
    if type(selection["repetitions"]) is not int or selection["repetitions"] < 1:
        raise ValueError("repetitions must be a positive integer")
    if type(selection.get("allow_reasoning_differences", False)) is not bool:
        raise ValueError("allow_reasoning_differences must be a boolean")
    if type(runtime["generation"]["seed"]) is not int:
        raise ValueError("generation.seed must be an integer")
    for key in ("max_model_turns", "max_tool_calls", "step_seconds", "history_steps"):
        if type(runtime[key]) is not int or runtime[key] < 1:
            raise ValueError(f"{key} must be a positive integer")
    for key in ("validation_retries", "scenario_start", "warmup_seconds"):
        if type(runtime[key]) is not int or runtime[key] < 0:
            raise ValueError(f"{key} must be a nonnegative integer")
    for key in ("task_timeout_seconds", "request_timeout_seconds", "sandbox_timeout_seconds"):
        value = runtime[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} must be finite and positive")
    for key in ("num_ctx", "num_predict"):
        value = runtime["generation"][key]
        if type(value) is not int or value < 1:
            raise ValueError(f"generation.{key} must be a positive integer")
    temperature = runtime["generation"]["temperature"]
    if (type(temperature) not in (int, float) or not math.isfinite(temperature)
            or temperature < 0):
        raise ValueError("generation.temperature must be finite and nonnegative")
    models = experiment["models"]
    choose("all", [model["id"] for model in models], "models")
    allowed = {"id", "model", "model_variant", "model_size_bytes", "quantization", "allow_missing_variant",
               "reasoning_effort", "model_digest", "lmstudio_profile"}
    for model in models:
        if set(model) - allowed:
            raise ValueError("Model entries may specify identity/reasoning only, not shared budgets")
        if not model.get("model"):
            raise ValueError("Each model requires a model name")
        profile = LMStudioProfile(model.get("lmstudio_profile", LMStudioProfile.NATIVE))
        if profile is not LMStudioProfile.NATIVE and (
                runtime["backend"] != "lmstudio" or model["model"] != PROFILE_MODELS[profile]):
            raise ValueError("lmstudio_profile does not match the backend/model")
        if type(model.get("allow_missing_variant", False)) is not bool:
            raise ValueError("allow_missing_variant must be a boolean")
        if model.get("allow_missing_variant") and (
                "model_variant" not in model or model["model_variant"] is not None
                or not isinstance(model.get("quantization"), str) or not model["quantization"]
                or type(model.get("model_size_bytes")) is not int or model["model_size_bytes"] <= 0):
            raise ValueError("Missing variant requires explicit null, known quantization and positive size pin")
    choose(experiment["selection"]["models"], [model["id"] for model in models], "models")
    for catalogue in ("tasks", "scenarios"):
        if not isinstance(experiment["catalogues"][catalogue], str):
            raise ValueError(f"Missing {catalogue} catalogue path")
    return experiment


def catalogue_path(experiment, name, root=ROOT):
    """Paths in experiment.json are relative to the laboratory root."""
    return Path(root) / experiment["catalogues"][name]


def runtime_config(experiment, model_id=None):
    config = copy.deepcopy(experiment["runtime"])
    if model_id is None:
        return config
    choose([model_id], [model["id"] for model in experiment["models"]], "models")
    model = next(model for model in experiment["models"] if model["id"] == model_id)
    config.update({key: copy.deepcopy(value) for key, value in model.items() if key != "id"})
    config["model_id"] = model_id
    return config


def load_config(path, model_id=None):
    """Return resolved runtime; model_id is explicit for inference, omitted for setup."""
    return runtime_config(load_experiment(path), model_id)


def result_name(experiment, now=None):
    """Readable experiment name followed by a UTC timestamp, never a model alias."""
    now = datetime.now(timezone.utc) if now is None else now
    return experiment["name"] + "__" + now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
