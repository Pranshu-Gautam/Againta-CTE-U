"""Canonical state: versioning, deduplication, budgets, and termination shape."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from app.agent.contracts import ActionRecord
from app.domain.actions import AgentAction, FinishAction, SearchTrialsAction
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import EligibilityAssessment, EligibilityClassification
from app.domain.patient import FactSource
from app.domain.state import (
    AgentResourceBudget,
    AgentState,
    CompletionState,
    ConversationRole,
    CteProgressSignals,
    RunStatus,
)
from app.domain.trial import CandidateLifecycle, CandidateTrial, DiscoveryMetadata
from pydantic import ValidationError

from tests.fixtures.builders import (
    fact_id,
    make_fact,
    make_gap,
    make_search_record,
    make_summary,
    nct_id,
    search_id,
)

pytestmark = pytest.mark.unit


class TestStateVersioning:
    """Every meaningful change moves the version. That is what makes it canonical."""

    def test_a_new_state_starts_at_zero(self) -> None:
        state = AgentState()
        assert state.state_version == 0
        assert state.current_step == 0

    def test_each_mutation_bumps_the_version_exactly_once(self) -> None:
        state = AgentState()
        turn = state.record_turn(ConversationRole.PATIENT, "I am 60 with stage 2 breast cancer")
        assert state.state_version == 1

        state.add_patient_fact(make_fact(n=1, turn=1))
        assert state.state_version == 2

        state.open_gap(make_gap(n=1))
        assert state.state_version == 3

        state.record_search(make_search_record(returned=(nct_id(1),)))
        assert state.state_version == 4

        assert turn.role is ConversationRole.PATIENT

    def test_the_profile_version_moves_with_the_state_version(self) -> None:
        state = AgentState()
        state.add_patient_fact(make_fact(n=1))
        assert state.patient_profile.profile_version == 1
        assert state.state_version == 1

    def test_superseding_through_state_keeps_both_versions_in_step(self) -> None:
        state = AgentState()
        state.add_patient_fact(make_fact(n=1, concept="prior_treatment:chemotherapy"))
        state.supersede_patient_fact(
            fact_id(1),
            make_fact(
                n=2,
                concept="prior_treatment:chemotherapy",
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id=fact_id(1),
            ),
        )
        assert state.patient_profile.profile_version == 2
        assert state.state_version == 2


class TestTrialDeduplication:
    """Structural: candidates are keyed by NCT ID, so a duplicate cannot exist."""

    def test_the_same_trial_found_twice_is_one_candidate(self) -> None:
        state = AgentState()
        first, novel_first = state.register_discovery(make_summary(n=1), search_id=search_id(1))
        second, novel_second = state.register_discovery(make_summary(n=1), search_id=search_id(2))

        assert novel_first is True
        assert novel_second is False
        assert first is second
        assert state.discovered_count == 1

    def test_rediscovery_does_not_bump_the_state_version(self) -> None:
        state = AgentState()
        state.register_discovery(make_summary(n=1), search_id=search_id(1))
        version = state.state_version

        state.register_discovery(make_summary(n=1), search_id=search_id(2))
        assert state.state_version == version, "nothing changed, so nothing happened"

    def test_rediscovery_preserves_lifecycle_progress(self) -> None:
        state = AgentState()
        candidate, _ = state.register_discovery(make_summary(n=1), search_id=search_id(1))
        candidate.advance_to(CandidateLifecycle.SCREENED)

        again, novel = state.register_discovery(make_summary(n=1), search_id=search_id(2))
        assert novel is False
        assert again.inspection_status is CandidateLifecycle.SCREENED

    def test_discovery_records_which_search_found_it(self) -> None:
        state = AgentState()
        candidate, _ = state.register_discovery(make_summary(n=1), search_id=search_id(3))
        assert candidate.discovery_metadata.discovered_by_search_id == search_id(3)

    def test_a_mismatched_candidate_key_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="keyed as"):
            AgentState(
                candidates={
                    nct_id(1): CandidateTrial(
                        nct_id=nct_id(2),
                        discovery_metadata=DiscoveryMetadata(
                            discovered_by_search_id=search_id(1), discovered_at_step=0
                        ),
                        summary=make_summary(n=2),
                    )
                }
            )

    def test_unknown_candidate_lookup_raises(self) -> None:
        with pytest.raises(KeyError, match="unknown candidate"):
            AgentState().candidate(nct_id(9))


class TestDuplicateSearchDetection:
    def test_a_repeated_query_is_recognised_by_fingerprint(self) -> None:
        state = AgentState()
        record = make_search_record(returned=(nct_id(1),))
        state.record_search(record)

        repeat = SearchTrialsAction(
            search_intent="try the same thing again",
            condition_terms=("Breast Cancer",),
            location="Denmark",
            decision_summary="second attempt",
        )
        assert state.has_search_fingerprint(repeat.to_parameters().fingerprint) is True

    def test_a_genuinely_different_query_is_not_a_duplicate(self) -> None:
        state = AgentState()
        state.record_search(make_search_record(returned=(nct_id(1),)))

        refined = SearchTrialsAction(
            search_intent="narrow by biomarker after reading the first results",
            condition_terms=("breast cancer",),
            location="Denmark",
            additional_terms=("HER2",),
            decision_summary="first search was too broad",
        )
        assert state.has_search_fingerprint(refined.to_parameters().fingerprint) is False

    def test_duplicate_search_ids_are_rejected(self) -> None:
        state = AgentState()
        state.record_search(make_search_record(n=1, returned=(nct_id(1),)))
        with pytest.raises(ValueError, match="duplicate search id"):
            state.record_search(make_search_record(n=1, returned=(nct_id(2),)))


class TestKnowledgeGapState:
    def test_gaps_are_opened_asked_and_resolved(self) -> None:
        state = AgentState()
        gap = state.open_gap(make_gap(n=1))
        assert state.open_gaps() == (gap,)

        state.mark_gap_asked(gap.id)
        assert state.gap_by_id(gap.id).asked_before is True
        assert state.gap_by_id(gap.id).is_open

        state.resolve_gap(gap.id, fact_ids=(fact_id(1),))
        assert state.open_gaps() == ()

    def test_an_answered_i_dont_know_is_not_re_asked(self) -> None:
        state = AgentState()
        gap = state.open_gap(make_gap(n=1))
        state.mark_gap_asked(gap.id)

        assert len(state.unanswerable_gaps()) == 1, (
            "asked, still open: the patient does not know, so stop asking"
        )

    def test_an_unasked_gap_is_not_unanswerable(self) -> None:
        state = AgentState()
        state.open_gap(make_gap(n=1))
        assert state.unanswerable_gaps() == ()

    def test_resolving_twice_raises(self) -> None:
        state = AgentState()
        gap = state.open_gap(make_gap(n=1))
        state.resolve_gap(gap.id)
        with pytest.raises(ValueError, match="already resolved"):
            state.resolve_gap(gap.id)

    def test_duplicate_gap_ids_are_rejected(self) -> None:
        state = AgentState()
        state.open_gap(make_gap(n=1))
        with pytest.raises(ValueError, match="duplicate gap id"):
            state.open_gap(make_gap(n=1))


class TestResourceBudgets:
    def test_default_budgets_match_the_specification(self) -> None:
        budget = AgentResourceBudget()
        assert budget.steps.limit == 12
        assert budget.searches.limit == 4
        assert budget.inspections.limit == 12
        assert budget.clarifications.limit == 4
        assert budget.max_trials_per_inspection == 6

    def test_stepping_consumes_the_step_budget(self) -> None:
        state = AgentState()
        state.begin_step()
        assert state.current_step == 1
        assert state.resource_budget.steps.consumed == 1

    def test_step_exhaustion_raises_rather_than_looping(self) -> None:
        state = AgentState(resource_budget=AgentResourceBudget())
        for _ in range(12):
            state.begin_step()

        assert state.resource_budget.steps.is_exhausted
        with pytest.raises(ValueError, match="exhausted"):
            state.begin_step()

    def test_search_and_clarification_caps_are_independent(self) -> None:
        budget = AgentResourceBudget()
        for _ in range(4):
            budget.consume_search()

        assert budget.searches.is_exhausted
        assert budget.clarifications.is_exhausted is False
        assert budget.any_exhausted is True

    def test_an_oversized_inspection_batch_is_refused_before_any_work(self) -> None:
        budget = AgentResourceBudget()
        budget.check_inspection_batch(6)
        with pytest.raises(ValueError, match="exceeds the cap"):
            budget.check_inspection_batch(7)

    def test_the_policy_cap_can_be_tuned_below_the_structural_ceiling(self) -> None:
        budget = AgentResourceBudget(max_trials_per_inspection=3)
        with pytest.raises(ValueError, match="exceeds the cap of 3"):
            budget.check_inspection_batch(4)


class TestProgressSignals:
    def test_an_action_that_changes_nothing_made_no_progress(self) -> None:
        assert CteProgressSignals().made_progress is False

    def test_finding_novel_trials_is_progress(self) -> None:
        assert CteProgressSignals(novel_trials_found=3).made_progress is True

    def test_learning_a_patient_fact_is_progress(self) -> None:
        assert CteProgressSignals(patient_facts_added=1).made_progress is True

    def test_a_search_returning_only_duplicates_is_not_progress(self) -> None:
        """Novel is what counts. Re-finding the same trials is motion, not progress."""
        assert CteProgressSignals(novel_trials_found=0).made_progress is False


class TestStaleAssessmentDetection:
    @staticmethod
    def _assessment(version: int) -> EligibilityAssessment:
        return EligibilityAssessment(
            classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
            rationale="Condition and age match; HER2 unconfirmed",
            confidence=ConfidenceLevel.MEDIUM,
            evaluated_against_profile_version=version,
            evaluator_model_config_version="evaluator-v1",
        )

    def _state_with_evaluated_candidate(self) -> AgentState:
        state = AgentState()
        state.add_patient_fact(make_fact(n=1))
        candidate, _ = state.register_discovery(make_summary(n=1), search_id=search_id(1))
        for stage in (
            CandidateLifecycle.SCREENED,
            CandidateLifecycle.SELECTED_FOR_INSPECTION,
            CandidateLifecycle.INSPECTED,
            CandidateLifecycle.EVALUATED,
        ):
            candidate.advance_to(stage)
        candidate.semantic_assessment = self._assessment(
            state.patient_profile.profile_version
        )
        candidate.evaluated_against_profile_version = state.patient_profile.profile_version
        return state

    def test_a_fresh_assessment_is_not_stale(self) -> None:
        state = self._state_with_evaluated_candidate()
        assert state.stale_candidates() == ()

    def test_a_new_patient_fact_makes_the_assessment_stale(self) -> None:
        state = self._state_with_evaluated_candidate()
        state.add_patient_fact(make_fact(n=2, concept="biomarker:her2", value="positive"))

        stale = state.stale_candidates()
        assert len(stale) == 1
        assert stale[0].nct_id == nct_id(1)

    def test_an_unevaluated_candidate_is_never_stale(self) -> None:
        state = AgentState()
        state.register_discovery(make_summary(n=1), search_id=search_id(1))
        state.add_patient_fact(make_fact(n=1))
        assert state.stale_candidates() == ()


class TestSelectivityMetrics:
    def test_inspection_rate_is_undefined_before_discovery(self) -> None:
        assert AgentState().inspection_rate is None

    def test_inspection_rate_shows_selectivity(self) -> None:
        state = AgentState()
        for index in range(1, 5):
            state.register_discovery(make_summary(n=index), search_id=search_id(1))

        candidate = state.candidate(nct_id(1))
        for stage in (
            CandidateLifecycle.SCREENED,
            CandidateLifecycle.SELECTED_FOR_INSPECTION,
            CandidateLifecycle.INSPECTED,
        ):
            candidate.advance_to(stage)

        assert state.discovered_count == 4
        assert state.inspected_count == 1
        assert state.inspection_rate == 0.25

    def test_a_candidate_dropped_at_coarse_screening_is_not_counted_as_inspected(self) -> None:
        """It never cost a fetch, so counting it would understate selectivity."""
        state = AgentState()
        candidate, _ = state.register_discovery(make_summary(n=1), search_id=search_id(1))
        candidate.advance_to(CandidateLifecycle.SCREENED)
        candidate.advance_to(CandidateLifecycle.REJECTED, reason="Not recruiting")

        assert candidate.deep_inspected is False
        assert state.inspected_count == 0

    def test_a_hard_failure_after_inspection_still_counts_as_inspected(self) -> None:
        """The fetch happened; only the model call was skipped."""
        state = AgentState()
        candidate, _ = state.register_discovery(make_summary(n=1), search_id=search_id(1))
        for stage in (
            CandidateLifecycle.SCREENED,
            CandidateLifecycle.SELECTED_FOR_INSPECTION,
            CandidateLifecycle.INSPECTED,
        ):
            candidate.advance_to(stage)
        candidate.advance_to(CandidateLifecycle.REJECTED, reason="Age above maximum")

        assert candidate.deep_inspected is True
        assert state.inspected_count == 1


class TestCompletion:
    def test_a_run_starts_unfinished(self) -> None:
        completion = CompletionState()
        assert completion.status is RunStatus.RUNNING
        assert completion.is_terminal is False

    def test_a_finished_run_must_say_when(self) -> None:
        with pytest.raises(ValidationError, match="must record finished_at_step"):
            CompletionState(status=RunStatus.COMPLETED)

    def test_an_unfinished_run_cannot_claim_a_finish_step(self) -> None:
        with pytest.raises(ValidationError, match="cannot record finished_at_step"):
            CompletionState(status=RunStatus.RUNNING, finished_at_step=3)

    def test_an_empty_shortlist_is_a_valid_completion(self) -> None:
        completion = CompletionState(
            status=RunStatus.COMPLETED,
            finished_at_step=5,
            summary="No recruiting trials matched the condition and travel scope",
        )
        assert completion.ranked_trial_ids == ()
        assert completion.is_terminal

    def test_a_run_cut_short_may_still_present_what_it_found(self) -> None:
        """Partial completion is an answer. The status says it was cut short."""
        completion = CompletionState(
            status=RunStatus.TERMINATED_BUDGET_EXHAUSTED,
            finished_at_step=12,
            ranked_trial_ids=(nct_id(1),),
        )
        assert completion.ranked_trial_ids == (nct_id(1),)
        assert completion.is_terminal

    def test_a_run_still_in_progress_cannot_present_a_shortlist(self) -> None:
        with pytest.raises(ValidationError, match="still in progress"):
            CompletionState(status=RunStatus.RUNNING, ranked_trial_ids=(nct_id(1),))

    def test_a_shortlist_cannot_repeat_a_trial(self) -> None:
        with pytest.raises(ValidationError, match="same trial twice"):
            CompletionState(
                status=RunStatus.COMPLETED,
                finished_at_step=5,
                ranked_trial_ids=(nct_id(1), nct_id(1)),
            )

    def test_budget_and_no_progress_terminations_stay_distinguishable(self) -> None:
        """A reviewer must be able to see whether the runtime had to intervene."""
        exhausted = CompletionState(
            status=RunStatus.TERMINATED_BUDGET_EXHAUSTED,
            finished_at_step=12,
            termination_reason="step budget exhausted",
        )
        stalled = CompletionState(
            status=RunStatus.TERMINATED_NO_PROGRESS,
            finished_at_step=8,
            termination_reason="three consecutive actions produced nothing new",
        )
        assert exhausted.status is not stalled.status
        assert exhausted.is_terminal and stalled.is_terminal

    def test_awaiting_user_is_not_terminal(self) -> None:
        completion = CompletionState(status=RunStatus.AWAITING_USER)
        assert completion.is_awaiting_user
        assert completion.is_terminal is False


class TestActionTrace:
    def test_a_recorded_action_lands_in_the_trace(self) -> None:
        state = AgentState()
        action: AgentAction = FinishAction(decision_summary="Useful shortlist available")
        record: ActionRecord[AgentAction] = ActionRecord[AgentAction](
            step=1,
            action_type=action.action_type,
            arguments=action,
            decision_summary=action.decision_summary,
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            state_version_before=state.state_version,
        )
        state.record_action(record)

        assert len(state.actions) == 1
        assert state.actions[0].arguments == action
        assert state.state_version == 1

    def test_the_trace_holds_no_chain_of_thought_field(self) -> None:
        fields = set(ActionRecord.model_fields)
        assert not fields & {"reasoning", "thoughts", "chain_of_thought", "raw_response"}


class TestSerialisation:
    def test_state_round_trips_through_json(self) -> None:
        """Run snapshots depend on this."""
        state = AgentState()
        state.record_turn(ConversationRole.PATIENT, "I am 60 with stage 2 breast cancer")
        state.add_patient_fact(make_fact(n=1))
        state.record_search(make_search_record(returned=(nct_id(1),)))
        state.register_discovery(make_summary(n=1), search_id=search_id(1))
        state.open_gap(make_gap(n=1))

        restored = AgentState.model_validate_json(state.model_dump_json())

        assert restored.state_version == state.state_version
        assert restored.patient_profile.profile_version == 1
        assert restored.discovered_count == 1
        assert restored.candidates[nct_id(1)].summary.title == state.candidates[
            nct_id(1)
        ].summary.title

    def test_search_fingerprints_survive_the_round_trip(self) -> None:
        """Otherwise duplicate detection would break after a snapshot restore."""
        state = AgentState()
        record = make_search_record(returned=(nct_id(1),))
        state.record_search(record)

        restored = AgentState.model_validate_json(state.model_dump_json())
        assert restored.has_search_fingerprint(record.fingerprint) is True

    def test_a_conflicted_profile_survives_the_round_trip(self) -> None:
        state = AgentState()
        state.add_patient_fact(make_fact(n=1, concept="prior_treatment:chemotherapy"))
        state.add_patient_fact(
            make_fact(n=2, concept="prior_treatment:chemotherapy", value="possibly")
        )
        state.record_fact_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="denied then suggested",
        )

        restored = AgentState.model_validate_json(state.model_dump_json())
        assert len(restored.patient_profile.open_conflicts()) == 1
        assert restored.patient_profile.active_facts() == ()
