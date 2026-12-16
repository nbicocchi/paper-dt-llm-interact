"""LM Studio native tool transport, identity checks and owned model lifecycle."""
from contextlib import contextmanager

from .http import request
from .lmstudio_wire import LMStudioProfile, wire_messages
from .trace import save


def lmstudio_chat(config, messages, tools, seed, timeout, *, transport=request):
    generation = config["generation"]
    unsupported = set(generation) - {"temperature", "seed", "num_ctx", "num_predict",
                                     "top_p", "top_k", "repeat_penalty"}
    if unsupported:
        raise ValueError(f"Unmapped LM Studio generation settings: {sorted(unsupported)}")
    outgoing = wire_messages(config, messages)
    for wire in outgoing:
        if wire["role"] == "tool":
            wire.pop("tool_name", None)
            if not wire.get("tool_call_id"):
                raise ValueError("LM Studio tool result requires the native tool-call ID")
    body = {
        "model": config["model"], "messages": outgoing, "tools": tools,
        "stream": False, "seed": seed, "temperature": generation["temperature"],
        "max_tokens": generation["num_predict"],
    }
    for key in ("top_p", "top_k", "repeat_penalty"):
        if key in generation:
            body[key] = generation[key]
    effort = config.get("reasoning_effort")
    if effort not in ("none", "high", "server_default"):
        raise ValueError("Set reasoning_effort explicitly: none, high or server_default")
    if effort != "server_default":
        body["reasoning_effort"] = effort
    response = transport(config["lmstudio_url"], "POST", "/v1/chat/completions",
                         body, timeout=timeout)
    choice = response["choices"][0]
    message = choice["message"]
    ids = [call.get("id") for call in message.get("tool_calls") or []]
    if any(not item for item in ids) or len(ids) != len(set(ids)):
        raise ValueError("Missing or duplicate native tool-call IDs")
    return {
        "message": message, "backend": "lmstudio", "request": body,
        "raw_response": response,
        "finish_reason": choice.get("finish_reason"), "usage": response.get("usage"),
    }


def model_chat(config, messages, tools, seed, timeout):
    backend = config.get("backend", "ollama")
    if backend == "lmstudio":
        return lmstudio_chat(config, messages, tools, seed, timeout, transport=request)
    if backend != "ollama":
        raise ValueError("Unknown backend")

    return request(config["ollama_url"], "POST", "/api/chat", {
        "model": config["model"], "messages": messages, "tools": tools,
        "stream": False, "think": config["thinking"],
        "options": dict(config["generation"], seed=seed),
    }, timeout=timeout)


def inspect_lmstudio(config, *, transport=request):
    inventory = transport(config["lmstudio_url"], "GET", "/api/v1/models")
    model = next((item for item in inventory["models"] if item["key"] == config["model"]), None)
    if model is None:
        raise RuntimeError("Configured LM Studio model is not available")
    missing_variant_allowed = (
        config.get("allow_missing_variant") is True
        and "model_variant" in config and config["model_variant"] is None
        and model.get("selected_variant") is None
        and isinstance(config.get("quantization"), str) and bool(config["quantization"])
        and type(config.get("model_size_bytes")) is int and config["model_size_bytes"] > 0
    )
    for field, actual in (
        ("model_variant", model.get("selected_variant")),
        ("model_size_bytes", model.get("size_bytes")),
        ("quantization", (model.get("quantization") or {}).get("name")),
    ):
        missing_import_metadata = (
            field in ("model_variant", "quantization")
            and model.get("publisher") == "ollama"
            and field in config and config[field] is None and actual is None
        )
        missing_metadata_allowed = missing_import_metadata or (
            field == "model_variant" and missing_variant_allowed)
        if not missing_metadata_allowed and (not config.get(field) or config[field] != actual):
            raise RuntimeError(f"LM Studio identity mismatch or missing pin: {field}")
    reasoning = model.get("capabilities", {}).get("reasoning", {})
    effort = config.get("reasoning_effort")
    if effort == "none" and reasoning and "off" not in reasoning.get("allowed_options", []):
        raise RuntimeError("This model cannot disable reasoning")
    if effort not in ("none", "high", "server_default"):
        raise RuntimeError("Explicit reasoning policy required")
    return {
        "backend": "lmstudio", "model": model,
        "lmstudio_profile": config.get("lmstudio_profile", LMStudioProfile.NATIVE.value),
        "reasoning_requested": effort, "reasoning_capabilities": reasoning,
        "weight_provenance": (
            "metadata_only: key/size pins; imported model variant and quantization unavailable, not a file hash"
            if model.get("publisher") == "ollama" and not model.get("selected_variant")
            else "metadata_only: key/quantization/size pins; server variant unavailable by explicit policy, not a file hash"
            if missing_variant_allowed
            else "metadata_only: variant/quantization/size pins, not a file hash"
        ),
        "runtime_provenance": "load config and prompt template captured; remote runtime version/hardware require independent documentation",
    }


def inspect_model(config):
    backend = config.get("backend", "ollama")
    if backend == "lmstudio":
        return {
            **inspect_lmstudio(config),
            "inference_location": config["lmstudio_url"],
            "gpu_scope": "Runner host only, NOT the remote inference server",
        }
    if backend != "ollama":
        raise RuntimeError("Unknown backend")

    base = config["ollama_url"]
    tags = request(base, "GET", "/api/tags")["models"]
    model = next((item for item in tags if item["name"] == config["model"]), None)
    if model is None:
        raise RuntimeError(f"Model absent. Run: ollama pull {config['model']}")
    if config.get("model_digest") and model["digest"] != config["model_digest"]:
        raise RuntimeError("Installed model digest differs from the configured model_digest")
    version = request(base, "GET", "/api/version")
    details = request(base, "POST", "/api/show", {"model": config["model"]})
    if "tools" not in details.get("capabilities", []):
        raise RuntimeError("Model must support native tool calling")
    return {"model": model, "ollama_version": version, "model_details": details}


def ollama_residency(config):
    return request(config["ollama_url"], "GET", "/api/ps")


@contextmanager
def model_session(config, directory):
    """Own only the instance we load; never evict user-owned loaded instances."""
    if config.get("backend", "ollama") == "ollama":
        yield
        return
    base = config["lmstudio_url"]
    info = inspect_lmstudio(config)
    if info["model"].get("loaded_instances"):
        raise RuntimeError("Model already loaded; refusing to change a user-owned instance")
    instance = None
    try:
        loaded = request(base, "POST", "/api/v1/models/load", {
            "model": config["model"], "context_length": config["generation"]["num_ctx"],
            "echo_load_config": True}, timeout=240)
        instance = loaded["instance_id"]
        save(directory / "model-load.json", loaded)
        if loaded.get("load_config", {}).get("context_length") != config["generation"]["num_ctx"]:
            raise RuntimeError("Server did not apply the requested context length")
        # Use the loaded instance identifier for inference, not an ambiguous alias.
        previous_model = config["model"]
        config["model"] = instance
        try:
            yield
        finally:
            config["model"] = previous_model
    finally:
        if instance is not None:
            response = request(base, "POST", "/api/v1/models/unload",
                               {"instance_id": instance}, timeout=60)
            save(directory / "model-unload.json", response)
