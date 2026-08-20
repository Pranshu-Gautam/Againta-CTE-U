"""Reusable runtime primitives, tested with no clinical concept in scope.

That is deliberate. If these tests ever need a trial or a patient to make
sense, the foundations/domain boundary from ADR 009 has leaked.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.agent import contracts
from app.agent.contracts import (
    ActionMetrics,
    ActionRecord,
    Budget,
    FailureCategory,
    OutcomeStatus,
    ProgressSignals,
    ToolError,
    ToolOutcome,
)
from pydantic import Field, ValidationError

pytestmark = pytest.mark.unit

_T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class _ExampleSignals(ProgressSignals):
    """A stand-in domain signal set, defined here so the test needs no domain."""

    things_found: int = Field(default=0, ge=0)
    things_resolved: int = Field(default=0, ge=0)


_Outcome = ToolOutcome[str, _ExampleSignals]


class TestFoundationsBoundary:
    """The mechanical version of "reusable means reusable"."""

    def test_contracts_imports_nothing_from_the_cte_domain(self) -> None:
        source = Path(contracts.__file__).read_text(encoding="utf-8")
        offenders: list[str] = []

        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.domain"):
                offenders.append(node.module or "")
            if isinstance(node, ast.Import):
                offenders.extend(
                    alias.name for alias in node.names if alias.name.startswith("app.domain")
                )

        assert offenders == [], f"runtime foundations must not import domain code: {offenders}"

    def test_contracts_imports_no_app_code_at_all(self) -> None:
        source = Path(contracts.__file__).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("app."), node.module


class TestFailureTaxonomy:
    def test_only_transient_errors_are_retryable(self) -> None:
        transient = ToolError(
            category=FailureCategory.TRANSIENT_TOOL_ERROR, message="registry timed out"
        )
        permanent = ToolError(
            category=FailureCategory.PERMANENT_TOOL_ERROR, message="registry returned 404"
        )
        assert transient.is_retryable is True
        assert permanent.is_retryable is False

    def test_empty_results_cannot_be_dressed_up_as_an_error(self) -> None:
        """Zero search results is an answer, not a fault."""
        with pytest.raises(ValidationError, match="is not an error"):
            ToolError(category=FailureCategory.DOMAIN_EMPTY_RESULT, message="no trials")

    def test_the_taxonomy_is_complete(self) -> None:
        assert {member.value for member in FailureCategory} == {
            "VALIDATION_ERROR",
            "POLICY_REJECTION",
            "TRANSIENT_TOOL_ERROR",
            "PERMANENT_TOOL_ERROR",
            "MODEL_OUTPUT_ERROR",
            "DOMAIN_EMPTY_RESULT",
            "RESOURCE_EXHAUSTED",
        }


class TestToolOutcome:
    @staticmethod
    def _outcome(**overrides: object) -> _Outcome:
        defaults: dict[str, object] = {
            "status": OutcomeStatus.SUCCESS,
            "data": "payload",
            "state_version_before": 4,
            "state_version_after": 5,
            "progress_signals": _ExampleSignals(things_found=1),
        }
        return _Outcome(**{**defaults, **overrides})  # type: ignore[arg-type]

    def test_a_failure_must_carry_an_error(self) -> None:
        with pytest.raises(ValidationError, match="must carry an error"):
            self._outcome(status=OutcomeStatus.FAILURE, data=None)

    def test_a_success_cannot_carry_an_error(self) -> None:
        with pytest.raises(ValidationError, match="cannot carry an error"):
            self._outcome(
                error=ToolError(category=FailureCategory.VALIDATION_ERROR, message="bad")
            )

    def test_a_success_must_carry_data(self) -> None:
        with pytest.raises(ValidationError, match="must carry data"):
            self._outcome(data=None)

    def test_empty_is_a_success_shaped_outcome_with_no_error(self) -> None:
        outcome = self._outcome(status=OutcomeStatus.EMPTY, data=None)
        assert outcome.error is None
        assert outcome.is_error is False

    def test_state_version_cannot_move_backwards(self) -> None:
        with pytest.raises(ValidationError, match="cannot move backwards"):
            self._outcome(state_version_before=9, state_version_after=8)

    def test_an_unchanged_state_version_is_permitted(self) -> None:
        outcome = self._outcome(state_version_before=5, state_version_after=5)
        assert outcome.changed_state is False

    def test_progress_signals_keep_their_concrete_type(self) -> None:
        outcome = self._outcome(progress_signals=_ExampleSignals(things_resolved=2))
        assert outcome.progress_signals.things_resolved == 2


class TestProgressSignals:
    def test_no_movement_is_no_progress(self) -> None:
        assert _ExampleSignals().made_progress is False

    def test_any_positive_counter_is_progress(self) -> None:
        assert _ExampleSignals(things_found=1).made_progress is True

    def test_signals_are_enumerated_by_name(self) -> None:
        signals = _ExampleSignals(things_found=3, things_resolved=1)
        assert dict(signals.signal_values) == {"things_found": 3, "things_resolved": 1}

    def test_counters_cannot_go_negative(self) -> None:
        with pytest.raises(ValidationError):
            _ExampleSignals(things_found=-1)


class TestBudget:
    def test_consuming_returns_a_new_budget(self) -> None:
        budget = Budget(name="searches", limit=4)
        after = budget.consume()

        assert budget.consumed == 0, "the original is immutable"
        assert after.consumed == 1
        assert after.remaining == 3

    def test_a_budget_can_be_spent_exactly_to_its_limit(self) -> None:
        budget = Budget(name="searches", limit=2).consume(2)
        assert budget.remaining == 0
        assert budget.is_exhausted

    def test_overdrawing_raises_rather_than_clamping(self) -> None:
        """A cap breach surfaces where the mistake is, not silently later."""
        budget = Budget(name="searches", limit=2).consume(2)
        with pytest.raises(ValueError, match="exhausted"):
            budget.consume()

    def test_a_large_request_is_refused_whole(self) -> None:
        budget = Budget(name="inspections", limit=12).consume(10)
        assert budget.can_consume(2) is True
        assert budget.can_consume(3) is False
        with pytest.raises(ValueError, match="requested 3, 2 of 12 remaining"):
            budget.consume(3)

    def test_negative_consumption_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="negative"):
            Budget(name="steps", limit=5).consume(-1)

    def test_a_budget_cannot_start_overdrawn(self) -> None:
        with pytest.raises(ValidationError, match="consumed 6 of 5"):
            Budget(name="steps", limit=5, consumed=6)

    def test_a_zero_limit_budget_is_born_exhausted(self) -> None:
        assert Budget(name="clarifications", limit=0).is_exhausted is True


class TestActionRecord:
    @staticmethod
    def _record(**overrides: object) -> ActionRecord[str]:
        defaults: dict[str, object] = {
            "step": 1,
            "action_type": "SEARCH_TRIALS",
            "arguments": "condition=breast cancer",
            "decision_summary": "No candidates yet; start from the stated condition",
            "started_at": _T0,
            "state_version_before": 3,
        }
        return ActionRecord[str](**{**defaults, **overrides})  # type: ignore[arg-type]

    def test_a_record_requires_a_decision_summary(self) -> None:
        with pytest.raises(ValidationError):
            self._record(decision_summary="  ")

    def test_an_in_flight_action_is_incomplete(self) -> None:
        record = self._record()
        assert record.is_complete is False
        assert record.duration_ms is None

    def test_duration_is_derived_from_the_timestamps(self) -> None:
        record = self._record(completed_at=_T0 + timedelta(milliseconds=250))
        assert record.duration_ms == pytest.approx(250.0)

    def test_an_action_cannot_finish_before_it_starts(self) -> None:
        with pytest.raises(ValidationError, match="cannot complete before it started"):
            self._record(completed_at=_T0 - timedelta(seconds=1))

    def test_state_version_cannot_move_backwards(self) -> None:
        with pytest.raises(ValidationError, match="cannot move backwards"):
            self._record(state_version_before=5, state_version_after=4)

    def test_metrics_default_to_zero(self) -> None:
        assert self._record().metrics == ActionMetrics()

    def test_avoided_model_calls_are_recorded(self) -> None:
        record = self._record(metrics=ActionMetrics(model_calls=2, avoided_model_calls=4))
        assert record.metrics.avoided_model_calls == 4

    def test_the_record_is_generic_over_the_action_type(self) -> None:
        """The runtime does not know what a CTE action is, and does not need to."""
        assert self._record().arguments == "condition=breast cancer"
