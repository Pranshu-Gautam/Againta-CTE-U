"""Structured model calls: the reusable seam between this system and a provider.

Every model-backed component in this codebase -- the profile reconciler, later
the eligibility evaluator and the orchestrator -- goes through
:class:`StructuredModel`. It takes instructions, an input payload and a JSON
schema, and returns parsed JSON or raises.

Three properties matter more than the provider behind it:

**Structured or nothing.** The contract is a schema, not prose. A response that
does not validate is a :class:`ModelOutputError`, which callers retry a bounded
number of times and then give up on. Nothing downstream ever parses free text.

**No hidden reasoning is kept.** Providers may return reasoning content; this
module does not store it, log it, or pass it on. Only the structured payload and
usage counters leave here.

**Injectable.** Tests substitute a scripted implementation and run the entire
reconciliation contract with no network, no key, and no cost. The provider
adapter is one small class at the bottom of this file.

This module imports nothing from ``app.domain``: it knows about schemas and
tokens, not about patients or trials.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.contracts import FailureCategory

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ModelConfig(BaseModel):
    """Which model to call and how hard to make it think.

    Model identifiers are configuration, not architecture. Nothing in this
    codebase branches on the value.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: NonEmptyStr
    reasoning_effort: str | None = None
    max_output_tokens: int = Field(default=4096, ge=256)
    temperature: float | None = None
    timeout_seconds: float = Field(default=60.0, gt=0)

    @property
    def version_tag(self) -> str:
        """A stable identifier recorded alongside anything this model produced.

        Assessments store it so results stay comparable across a model change
        rather than silently mixing generations.
        """
        effort = self.reasoning_effort or "default"
        return f"{self.model}/{effort}"


class ModelUsage(BaseModel):
    """Token counters, where the provider reports them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ModelResult(BaseModel):
    """A validated structured response.

    ``payload`` is raw parsed JSON rather than a domain model: this layer knows
    nothing about what it is carrying, and the caller validates it into its own
    types. That is what keeps the seam reusable.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    payload: dict[str, Any]
    usage: ModelUsage = ModelUsage()
    model_version: str = ""


class ModelError(Exception):
    """Base for model-call failures, tagged for the runtime's failure taxonomy."""

    category: FailureCategory = FailureCategory.MODEL_OUTPUT_ERROR

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    @property
    def is_retryable(self) -> bool:
        return self.category is FailureCategory.TRANSIENT_TOOL_ERROR


class ModelOutputError(ModelError):
    """The model answered, but not in the shape the schema requires."""

    category = FailureCategory.MODEL_OUTPUT_ERROR


class ModelTransientError(ModelError):
    """Timeout, rate limit, or provider-side error. Worth retrying."""

    category = FailureCategory.TRANSIENT_TOOL_ERROR


class ModelPermanentError(ModelError):
    """Bad request, missing credential, or unknown model. Retrying will not help."""

    category = FailureCategory.PERMANENT_TOOL_ERROR


class StructuredModel(Protocol):
    """The capability every model-backed component depends on."""

    @property
    def config(self) -> ModelConfig: ...

    async def complete(
        self,
        *,
        instructions: str,
        input_text: str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> ModelResult: ...


class OpenAIStructuredModel:
    """Provider adapter over the OpenAI SDK.

    Deliberately thin. It converts one call and maps errors onto the taxonomy;
    it makes no decisions. The SDK client is injectable so the adapter itself
    can be tested without a network.
    """

    def __init__(self, config: ModelConfig, *, client: Any | None = None) -> None:
        self._config = config
        self._client = client

    @property
    def config(self) -> ModelConfig:
        return self._config

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise ModelPermanentError(
                "the openai package is not installed", detail=str(exc)
            ) from exc
        self._client = AsyncOpenAI(timeout=self._config.timeout_seconds)
        return self._client

    async def complete(
        self,
        *,
        instructions: str,
        input_text: str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> ModelResult:
        client = self._ensure_client()

        request: dict[str, Any] = {
            "model": self._config.model,
            "instructions": instructions,
            "input": input_text,
            "max_output_tokens": self._config.max_output_tokens,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": schema,
                    "strict": True,
                }
            },
        }
        if self._config.reasoning_effort:
            request["reasoning"] = {"effort": self._config.reasoning_effort}
        if self._config.temperature is not None:
            request["temperature"] = self._config.temperature

        try:
            response = await client.responses.create(**request)
        except Exception as exc:
            raise _classify(exc) from exc

        return _read_response(response, self._config)


def _classify(exc: Exception) -> ModelError:
    """Map a provider exception onto the failure taxonomy.

    Matched on class name rather than imported types so this file does not hard
    depend on the SDK's exception hierarchy.
    """
    name = type(exc).__name__
    transient = {"APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError"}
    if name in transient:
        return ModelTransientError(f"model call failed: {name}", detail=str(exc))
    if name in {"AuthenticationError", "PermissionDeniedError", "NotFoundError"}:
        return ModelPermanentError(f"model call rejected: {name}", detail=str(exc))
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and status >= 500:
        return ModelTransientError(f"provider error {status}", detail=str(exc))
    return ModelPermanentError(f"model call failed: {name}", detail=str(exc))


def _read_response(response: Any, config: ModelConfig) -> ModelResult:
    """Pull the structured payload out, and nothing else.

    Reasoning content, if the provider returned any, is left behind here.
    """
    import json

    text = getattr(response, "output_text", None)
    if not text:
        raise ModelOutputError("the model returned no structured output")

    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise ModelOutputError("the model returned invalid JSON", detail=str(exc)) from exc

    if not isinstance(payload, dict):
        raise ModelOutputError(
            "the model returned a non-object payload", detail=f"got {type(payload).__name__}"
        )

    usage_obj = getattr(response, "usage", None)
    usage = ModelUsage(
        input_tokens=int(getattr(usage_obj, "input_tokens", 0) or 0),
        output_tokens=int(getattr(usage_obj, "output_tokens", 0) or 0),
    )
    return ModelResult(payload=payload, usage=usage, model_version=config.version_tag)
