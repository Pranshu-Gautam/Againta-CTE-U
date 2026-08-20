"""Operational counters for one run.

The numbers that make selectivity and bounded autonomy visible rather than
claimed. ``avoided_model_calls`` is the one worth looking at first: work the
system decided not to do because arithmetic had already settled the question.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.agent.contracts import OutcomeStatus, RuntimeModel, ToolOutcome


class RunMetrics(RuntimeModel):
    """Counters accumulated across a run."""

    steps: int = Field(default=0, ge=0)
    searches: int = Field(default=0, ge=0)
    clarifications: int = Field(default=0, ge=0)
    inspections: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    avoided_model_calls: int = Field(default=0, ge=0)
    duplicates_blocked: int = Field(default=0, ge=0)
    failures: int = Field(default=0, ge=0)
    assessments_invalidated: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    elapsed_ms: float = Field(default=0.0, ge=0)
    forced_termination: bool = False

    def record_model_call(self, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.model_calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens

    def record_failure(self) -> None:
        self.failures += 1

    def absorb(self, action_type: str, outcome: ToolOutcome[Any, Any]) -> None:
        """Fold in one executed action."""
        if action_type == "SEARCH_TRIALS":
            self.searches += 1
        elif action_type == "ASK_USER":
            self.clarifications += 1
        elif action_type == "INSPECT_TRIALS":
            signals = outcome.progress_signals
            self.inspections += getattr(signals, "trials_inspected", 0)

        self.model_calls += outcome.metrics.model_calls
        self.avoided_model_calls += outcome.metrics.avoided_model_calls
        if outcome.status is OutcomeStatus.FAILURE:
            self.failures += 1

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def render(self) -> str:
        return (
            f"steps {self.steps} | searches {self.searches} | "
            f"inspections {self.inspections} | questions {self.clarifications} | "
            f"model calls {self.model_calls} | avoided {self.avoided_model_calls} | "
            f"duplicates blocked {self.duplicates_blocked} | failures {self.failures}"
        )
