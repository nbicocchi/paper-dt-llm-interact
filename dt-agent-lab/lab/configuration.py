"""One experiment file: shared runtime, inline model definitions and selection."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re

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
    if not isinstance(experiment.get("name"), str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]*", experiment["name"]):
        raise ValueError("Experiment name must use letters, digits, hyphens or underscores")
    runtime = experiment["runtime"]
    if runtime["backend"] not in ("ollama", "lmstudio"):
        raise ValueError("backend must be ollama or lmstudio")
    selection = experiment["selection"]
    if type(selection["repetitions"]) is not int or selection["repetitions"] < 1:
        raise ValueError("repetitions must be a positive integer")
    if type(selection["schedule_seed"]) is not int:
        raise ValueError("schedule_seed must be an integer")
    if type(selection.get("allow_reasoning_differences", False)) is not bool:
        raise ValueError("allow_reasoning_differences must be a boolean")
    if type(runtime["generation"]["seed"]) is not int:
        raise ValueError("generation.seed must be an integer")
    models = experiment["models"]
    choose("all", [model["id"] for model in models], "models")
    allowed = {"id", "model", "model_variant", "model_size_bytes", "quantization",
               "reasoning_effort", "model_digest"}
    for model in models:
        if set(model) - allowed:
            raise ValueError("Model entries may specify identity/reasoning only, not shared budgets")
        if not model.get("model"):
            raise ValueError("Each model requires a model name")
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
