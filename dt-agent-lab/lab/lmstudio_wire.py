"""Explicit wire compatibility; never interpret text as executable tool calls."""
from copy import deepcopy
from enum import Enum


class LMStudioProfile(str, Enum):
    NATIVE = "native"
    NEMO = "mistral_nemo"
    NEMOTRON = "nemotron_v2"


MISTRAL_ID_LENGTH = 9
NO_THINK = "/no_think"
PROFILE_MODELS = {
    LMStudioProfile.NEMO: "mistralai/mistral-nemo-instruct-2407",
    LMStudioProfile.NEMOTRON: "nvidia_nvidia-nemotron-nano-12b-v2",
}


def wire_messages(config, messages):
    profile = LMStudioProfile(config.get("lmstudio_profile", LMStudioProfile.NATIVE))
    wire = deepcopy(messages)

    # The template consumes this control token; domain instructions stay unchanged.
    if profile is LMStudioProfile.NEMOTRON and config.get("reasoning_effort") == "none":
        user = next((message for message in reversed(wire) if message["role"] == "user"), None)
        if user is None or not isinstance(user.get("content"), str):
            raise ValueError("Nemotron reasoning control requires a text user message")
        user["content"] += "\n" + NO_THINK

    if profile is not LMStudioProfile.NEMO:
        return wire

    # Nemo otherwise drops system text once a tool result becomes the last turn.
    # Folding it into the first user matches the template's initial-turn format.
    if wire and wire[0]["role"] == "system":
        if len(wire) < 2 or wire[1]["role"] != "user":
            raise ValueError("Nemo system context requires an initial user message")
        system = wire.pop(0)
        wire[0]["content"] = system["content"] + "\n\n" + wire[0]["content"]

    # Keep server IDs in the trace; map both sides only in the outgoing history.
    ids = {}
    for message in wire:
        for call in message.get("tool_calls") or []:
            native = call.get("id")
            if not isinstance(native, str) or not native:
                raise ValueError("Missing native tool-call ID")
            if native not in ids:
                ids[native] = str(len(ids) + 1).zfill(MISTRAL_ID_LENGTH)
            call["id"] = ids[native]

        if message["role"] != "tool":
            continue
        native = message.get("tool_call_id")
        if native not in ids:
            raise ValueError("Unknown tool-call ID in tool result")
        message["tool_call_id"] = ids[native]
    return wire
