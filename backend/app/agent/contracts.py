"""Reusable agent-runtime contracts.

Domain-agnostic primitives: the outcome envelope every tool returns, the
failure taxonomy, resource budgets, the progress-signal base, and the action
record. Nothing here knows what a clinical trial is.

**This module must not import from ``app.domain``.** That constraint is the
boundary from ADR 009 made mechanical -- if swapping the registry for a
different data source required editing this file, the separation has leaked.
A unit test enforces it by parsing this module's imports.

The small duplications with ``app.domain.common`` (a base model config, a
non-empty string alias) are deliberate. A shared parent module would couple the
two layers to save four lines.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RuntimeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class FrozenRuntimeModel(RuntimeModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------
# Failure taxonomy
# --------------------------------------------------------------------------


class FailureCategory(StrEnum):
    """Why something did not work, in categories the runtime can act on.

    The distinction that earns its keep is TRANSIENT vs PERMANENT: only the
    first is worth retrying. ``DOMAIN_EMPTY_RESULT`` is listed for completeness
    but is represented as :attr:`OutcomeStatus.EMPTY` rather than as an error,
    because zero search results is an answer, not a fault.
    """

    VALIDATION_ERROR = "VALIDATION_ERROR"
    POLICY_REJECTION = "POLICY_REJECTION"
    TRANSIENT_TOOL_ERROR = "TRANSIENT_TOOL_ERROR"
    PERMANENT_TOOL_ERROR = "PERMANENT_TOOL_ERROR"
    MODEL_OUTPUT_ERROR = "MODEL_OUTPUT_ERROR"
    DOMAIN_EMPTY_RESULT = "DOMAIN_EMPTY_RESULT"
    RESOURCE_EXHAUSTED = "RESOURCE_EXHAUSTED"


class ToolError(FrozenRuntimeModel):
    """A structured failure, safe to show the agent as an observation."""

    category: FailureCategory
    message: NonEmptyStr
    detail: str | None = None

    @model_validator(mode="after")
    def _empty_result_is_not_an_error(self) -> ToolError:
        if self.category is FailureCategory.DOMAIN_EMPTY_RESULT:
            raise ValueError(
                "DOMAIN_EMPTY_RESULT is not an error: use OutcomeStatus.EMPTY instead"
            )
        return self

    @property
    def is_retryable(self) -> bool:
        return self.category is FailureCategory.TRANSIENT_TOOL_ERROR


# --------------------------------------------------------------------------
# Outcome envelope
# --------------------------------------------------------------------------


class OutcomeStatus(StrEnum):
    """Three-valued on purpose.

    Two values would force "the search found nothing" to be either a success
    that looks like data loss or a failure that triggers retries. Making EMPTY
    its own status is how "zero results is not a system error" becomes a type
    rather than a comment.
    """

    SUCCESS = "SUCCESS"
    EMPTY = "EMPTY"
    FAILURE = "FAILURE"


class ActionMetrics(FrozenRuntimeModel):
    """Per-action resource accounting.

    ``avoided_model_calls`` is the efficiency signal that makes selectivity
    visible: work the system decided not to do.
    """

    model_calls: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    cache_hits: int = Field(default=0, ge=0)
    avoided_model_calls: int = Field(default=0, ge=0)
    duration_ms: float | None = Field(default=None, ge=0)


class ProgressSignals(RuntimeModel):
    """Base for domain progress counters.

    Subclasses declare named non-negative integer fields. Progress is any of
    them being positive -- deliberately not "did an action run", because an
    action that runs and changes nothing is exactly the loop this guards
    against.
    """

    @property
    def signal_values(self) -> tuple[tuple[str, int], ...]:
        values: list[tuple[str, int]] = []
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, int) and not isinstance(value, bool):
                values.append((name, value))
        return tuple(values)

    @property
    def made_progress(self) -> bool:
        return any(value > 0 for _, value in self.signal_values)


DataT = TypeVar("DataT")
SignalsT = TypeVar("SignalsT", bound=ProgressSignals)
ActionT = TypeVar("ActionT")


class ToolOutcome(RuntimeModel, Generic[DataT, SignalsT]):
    """The single shape every tool returns.

    One envelope for logging, tests, and observability means the runtime never
    has to ask what kind of result it is holding.
    """

    status: OutcomeStatus
    data: DataT | None = None
    error: ToolError | None = None
    state_version_before: int = Field(ge=0)
    state_version_after: int = Field(ge=0)
    progress_signals: SignalsT
    metrics: ActionMetrics = ActionMetrics()

    @model_validator(mode="after")
    def _envelope_invariants(self) -> ToolOutcome[DataT, SignalsT]:
        if self.state_version_after < self.state_version_before:
            raise ValueError("state version cannot move backwards")

        if self.status is OutcomeStatus.FAILURE and self.error is None:
            raise ValueError("a FAILURE outcome must carry an error")
        if self.status is not OutcomeStatus.FAILURE and self.error is not None:
            raise ValueError(f"a {self.status} outcome cannot carry an error")
        if self.status is OutcomeStatus.SUCCESS and self.data is None:
            raise ValueError("a SUCCESS outcome must carry data")
        return self

    @property
    def is_error(self) -> bool:
        return self.status is OutcomeStatus.FAILURE

    @property
    def changed_state(self) -> bool:
        return self.state_version_after > self.state_version_before


# --------------------------------------------------------------------------
# Budgets
# --------------------------------------------------------------------------


class Budget(FrozenRuntimeModel):
    """One named consumable limit.

    Immutable: consuming returns a new budget. Overdrawing raises rather than
    clamping, so a cap breach surfaces at the point of the mistake instead of
    quietly capping and continuing.
    """

    name: NonEmptyStr
    limit: int = Field(ge=0)
    consumed: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _within_limit(self) -> Budget:
        if self.consumed > self.limit:
            raise ValueError(f"budget '{self.name}' consumed {self.consumed} of {self.limit}")
        return self

    @property
    def remaining(self) -> int:
        return self.limit - self.consumed

    @property
    def is_exhausted(self) -> bool:
        return self.remaining <= 0

    def can_consume(self, amount: int = 1) -> bool:
        return amount <= self.remaining

    def consume(self, amount: int = 1) -> Budget:
        if amount < 0:
            raise ValueError("cannot consume a negative amount")
        if not self.can_consume(amount):
            raise ValueError(
                f"budget '{self.name}' exhausted: "
                f"requested {amount}, {self.remaining} of {self.limit} remaining"
            )
        return Budget(name=self.name, limit=self.limit, consumed=self.consumed + amount)


# --------------------------------------------------------------------------
# Action trace
# --------------------------------------------------------------------------


class ActionRecord(RuntimeModel, Generic[ActionT]):
    """One entry in the developer-visible action trace.

    ``decision_summary`` is the agent's own concise explanation, written
    deliberately for the record. It is not chain-of-thought, and no private
    model reasoning is stored anywhere in this type.
    """

    step: int = Field(ge=0)
    action_type: NonEmptyStr
    arguments: ActionT
    decision_summary: NonEmptyStr
    started_at: datetime
    completed_at: datetime | None = None
    result_summary: str | None = None
    state_version_before: int = Field(ge=0)
    state_version_after: int | None = Field(default=None, ge=0)
    metrics: ActionMetrics = ActionMetrics()

    @model_validator(mode="after")
    def _timeline_invariants(self) -> ActionRecord[ActionT]:
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("an action cannot complete before it started")
        if (
            self.state_version_after is not None
            and self.state_version_after < self.state_version_before
        ):
            raise ValueError("state version cannot move backwards")
        return self

    @property
    def is_complete(self) -> bool:
        return self.completed_at is not None

    @property
    def duration_ms(self) -> float | None:
        if self.completed_at is None:
            return None
        return (self.completed_at - self.started_at).total_seconds() * 1000
