"""Strict input schemas; domain checks remain in configuration.py."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

_PositiveInt = Annotated[StrictInt, Field(gt=0)]
_NonnegativeInt = Annotated[StrictInt, Field(ge=0)]
_FiniteNumber = Annotated[StrictInt | StrictFloat, Field(allow_inf_nan=False)]
_PositiveNumber = Annotated[_FiniteNumber, Field(gt=0)]
_NonnegativeNumber = Annotated[_FiniteNumber, Field(ge=0)]
_Selection = Literal["all"] | list[str]


class _Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")


class _Generation(_Input):
    seed: StrictInt
    temperature: _NonnegativeNumber
    num_ctx: _PositiveInt
    num_predict: _PositiveInt


class _Runtime(_Input):
    backend: Literal["ollama", "lmstudio"]
    architecture: Literal["direct"]
    generation: _Generation
    max_model_turns: _PositiveInt
    max_tool_calls: _PositiveInt
    validation_retries: _NonnegativeInt
    scenario_start: _NonnegativeInt
    warmup_seconds: _NonnegativeInt
    step_seconds: _PositiveInt
    history_steps: _PositiveInt
    task_timeout_seconds: _PositiveNumber
    request_timeout_seconds: _PositiveNumber
    sandbox_timeout_seconds: _PositiveNumber

    @model_validator(mode="before")
    @classmethod
    def reject_removed_options(cls, value):
        if isinstance(value, dict) and "orchestration" in value:
            raise ValueError("orchestration is no longer supported")
        return value


class _Model(_Input):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: str
    model: Annotated[str, Field(min_length=1)]
    model_variant: str | None = None
    model_size_bytes: _PositiveInt | None = None
    quantization: str | None = None
    allow_missing_variant: bool = False
    reasoning_effort: Literal["none", "high", "server_default"] | None = None
    model_digest: str | None = None
    lmstudio_profile: Literal["native", "mistral_nemo", "nemotron_v2"] = "native"


class _SelectionInput(_Input):
    models: _Selection
    tasks: _Selection
    conditions: Literal["all"] | dict[str, list[str]]
    scenarios: list[str]
    request_forms: list[str]
    variants: list[str]
    repetitions: _PositiveInt
    allow_reasoning_differences: bool = False


class _Catalogues(_Input):
    tasks: str
    scenarios: str


class _Experiment(_Input):
    protocol: Literal["3.0"]
    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
    runtime: _Runtime
    models: Annotated[list[_Model], Field(min_length=1)]
    selection: _SelectionInput
    catalogues: _Catalogues


def validate_experiment(value):
    # Validate without dumping: preserve explicit nulls, numeric types and omissions.
    _Experiment.model_validate(value)
