"""One experiment file: shared runtime, inline model definitions and selection."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path

from ..adapters.lmstudio_wire import LMStudioProfile, PROFILE_MODELS
from ..paths import ROOT
from ..variants import VARIANTS
from .schema import validate_experiment


def require_direct(config):
    """Require an explicit Direct architecture."""
    if config.get("architecture") != "direct" or "orchestration" in config:
        raise ValueError("Only direct architecture is supported")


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
    validate_experiment(experiment)
    runtime = experiment["runtime"]
    models = experiment["models"]
    choose("all", [model["id"] for model in models], "models")
    for model in models:
        profile = LMStudioProfile(model.get("lmstudio_profile", LMStudioProfile.NATIVE))
        if profile is not LMStudioProfile.NATIVE and (
                runtime["backend"] != "lmstudio" or model["model"] != PROFILE_MODELS[profile]):
            raise ValueError("lmstudio_profile does not match the backend/model")
        if model.get("allow_missing_variant") and (
                "model_variant" not in model or model["model_variant"] is not None
                or not isinstance(model.get("quantization"), str) or not model["quantization"]
                or type(model.get("model_size_bytes")) is not int or model["model_size_bytes"] <= 0):
            raise ValueError("Missing variant requires explicit null, known quantization and positive size pin")
    choose(experiment["selection"]["models"], [model["id"] for model in models], "models")
    choose(experiment["selection"]["variants"], VARIANTS, "variants")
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
