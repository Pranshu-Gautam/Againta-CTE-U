"""The control loop: trajectories, guards, and guaranteed termination.

Deterministic. Scripted models stand in for the orchestrator, evaluator and
reconciler, so these tests exercise the *runtime* -- what it permits, what it
refuses, and how it ends. Whether a real model chooses well is answered by
``test_live_orchestrator.py``.
"""

from __future__ import annotations

import pytest
from app.agent.model import ModelTransientError
from app.agent.runtime import RuntimePolicy
from app.domain.state import AgentState, RunStatus
from app.domain.trial import CandidateLifecycle
from app.trials.client import TransientRegistryError

from tests.fixtures.agent_support import (
    FixtureRegistry,
    ask_decision,
    build_runtime,
    criterion,
    finish_decision,
    inspect_decision,
    search_decision,
    study,
)
from tests.fixtures.builders import criterion_id
from tests.fixtures.model_support import (
    assessment_payload,
    criterion_payload,
    fact_payload,
    patch_payload,
)
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.behavior

GOLDEN = (
    "I am a 60 year old woman in Copenhagen with stage 2 breast cancer. "
    "I can travel within Denmark but not abroad."
)

TRIAL_A = "NCT04000001"
TRIAL_B = "NCT04000002"
TRIAL_C = "NCT04000003"


def profile_facts() -> dict:
    """A reconciler response establishing the golden patient."""
    return patch_payload(
        add_facts=[
            fact_payload(
                concept="age",
                value="60",
                normalized_value=60,
                evidence_text="I am a 60 year old woman in Copenhagen with stage 2 breast cancer.",
            ),
            fact_payload(
                concept="condition",
                value="breast cancer",
                normalized_value="breast cancer",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I am a 60 year old woman in Copenhagen with stage 2 breast cancer.",
            ),
            fact_payload(
                concept="travel:countries",
                value="Denmark",
                normalized_value="Denmark",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I can travel within Denmark but not abroad.",
            ),
        ],
        summary="recorded the patient's situation",
    )


def match(index: int = 1, **overrides) -> dict:  # type: ignore[no-untyped-def]
    return assessment_payload(criterion_payload(criterion_id=criterion_id(index), **overrides))


def three_danish_trials() -> tuple:
    return (
        study(TRIAL_A, title="Trial A"),
        study(TRIAL_B, title="Trial B"),
        study(TRIAL_C, title="Trial C"),
    )


# --------------------------------------------------------------------------
# A. Detailed patient: SEARCH -> INSPECT -> FINISH
# --------------------------------------------------------------------------


class TestStraightforwardTrajectory:
    def test_search_inspect_finish(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A, TRIAL_B),
                finish_decision(TRIAL_A, TRIAL_B),
            ],
            registry=registry,
            evaluator_responses=[match(), match()],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.trajectory == ("SEARCH_TRIALS", "INSPECT_TRIALS", "FINISH")
        assert outcome.status is RunStatus.COMPLETED
        assert outcome.shortlist == (TRIAL_A, TRIAL_B)

    def test_discovery_is_cheap_and_inspection_is_selective(self) -> None:
        """Three trials found, two read closely. The third costs nothing."""
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A, TRIAL_B),
                finish_decision(TRIAL_A),
            ],
            registry=registry,
            evaluator_responses=[match(), match()],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.state.discovered_count == 3
        assert registry.details == [TRIAL_A, TRIAL_B]
        assert models["evaluator"].call_count == 2, "the third trial was never evaluated"

    def test_the_trace_records_a_reason_for_every_action(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert all(record.decision_summary for record in outcome.trace.records)
        assert all(record.result_summary for record in outcome.trace.records)


# --------------------------------------------------------------------------
# B. Clarification and resume
# --------------------------------------------------------------------------


class TestClarificationAndResume:
    HER2 = (criterion(1, "HER2-positive breast cancer"),)

    def test_ask_user_pauses_the_run(self) -> None:
        registry = FixtureRegistry(default=(study(TRIAL_A, criteria=self.HER2),))
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                ask_decision("Do you know your HER2 status?"),
            ],
            registry=registry,
            evaluator_responses=[
                match(outcome="UNKNOWN", missing_information="HER2 status")
            ],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.awaiting_user
        assert outcome.pending_question == "Do you know your HER2 status?"
        assert outcome.trajectory == ("SEARCH_TRIALS", "INSPECT_TRIALS", "ASK_USER")

    def test_the_run_resumes_from_canonical_state(self) -> None:
        registry = FixtureRegistry(default=(study(TRIAL_A, criteria=self.HER2),))
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                ask_decision("Do you know your HER2 status?"),
                inspect_decision(TRIAL_A, summary="re-check with the new answer"),
                finish_decision(TRIAL_A),
            ],
            registry=registry,
            evaluator_responses=[
                match(outcome="UNKNOWN", missing_information="HER2 status"),
                match(),
            ],
            reconciler_responses=[
                profile_facts(),
                patch_payload(
                    add_facts=[
                        fact_payload(
                            concept="biomarker:her2",
                            value="positive",
                            normalized_value="positive",
                            source_type="PATIENT_EXPLICIT",
                            evidence_text="Yes, I am HER2 positive",
                        )
                    ],
                    summary="recorded HER2 status",
                ),
            ],
        )
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("Yes, I am HER2 positive"))

        assert outcome.status is RunStatus.COMPLETED
        assert outcome.trajectory[-1] == "FINISH"
        concepts = {
            fact.concept for fact in outcome.state.patient_profile.active_facts()
        }
        assert "biomarker:her2" in concepts

    def test_resuming_a_run_that_is_not_paused_is_refused(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        run_async(runtime.start(GOLDEN))
        with pytest.raises(RuntimeError, match="not waiting"):
            run_async(runtime.resume("anything"))


# --------------------------------------------------------------------------
# C, D. Refinement and honest emptiness
# --------------------------------------------------------------------------


class TestSearchRefinement:
    def test_a_poor_first_search_can_be_refined(self) -> None:
        broad = search_decision("cancer", summary="start broad")
        narrow = search_decision("breast cancer", "her2", summary="narrow to the subtype")

        from app.domain.trial import SearchParameters

        registry = FixtureRegistry(
            default=(),
            by_fingerprint={
                SearchParameters.normalized(
                    condition_terms=["breast cancer", "her2"]
                ).fingerprint: three_danish_trials()
            },
        )
        runtime, _ = build_runtime(
            decisions=[broad, narrow, inspect_decision(TRIAL_A), finish_decision(TRIAL_A)],
            registry=registry,
            evaluator_responses=[match()],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.trajectory == (
            "SEARCH_TRIALS",
            "SEARCH_TRIALS",
            "INSPECT_TRIALS",
            "FINISH",
        )
        assert outcome.status is RunStatus.COMPLETED

    def test_no_candidates_finishes_honestly_empty(self) -> None:
        """Zero good trials is a valid answer. Inventing one is not."""
        registry = FixtureRegistry(default=())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                search_decision("breast carcinoma", location="Denmark"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.status is RunStatus.COMPLETED
        assert outcome.shortlist == ()
        assert "no suitable" in (outcome.state.completion.summary or "")


# --------------------------------------------------------------------------
# E. Hard-failure bypass through the whole loop
# --------------------------------------------------------------------------


class TestHardFailureBypass:
    def test_a_hard_mismatch_costs_no_evaluator_call(self) -> None:
        """Age 60 against an 18-45 trial. Arithmetic settles it."""
        registry = FixtureRegistry(
            default=(study(TRIAL_A, minimum_age=18.0, maximum_age=45.0),)
        )
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[],  # any call is an assertion failure
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert models["evaluator"].call_count == 0
        assert outcome.metrics.avoided_model_calls == 1
        assert (
            outcome.state.candidate(TRIAL_A).inspection_status is CandidateLifecycle.REJECTED
        )

    def test_a_geographically_unreachable_trial_is_rejected_at_discovery(self) -> None:
        registry = FixtureRegistry(
            default=(study(TRIAL_A, country="Germany", city="Berlin"),)
        )
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer", location="Denmark"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert (
            outcome.state.candidate(TRIAL_A).inspection_status is CandidateLifecycle.REJECTED
        )

    def test_a_hard_failed_trial_cannot_be_shortlisted(self) -> None:
        registry = FixtureRegistry(
            default=(study(TRIAL_A, minimum_age=18.0, maximum_age=45.0),)
        )
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                finish_decision(TRIAL_A),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.shortlist == ()
        assert outcome.metrics.duplicates_blocked >= 1


# --------------------------------------------------------------------------
# F, G. Duplicate and repeated-question protection
# --------------------------------------------------------------------------


class TestDuplicateProtection:
    def test_an_equivalent_search_is_blocked(self) -> None:
        """"Breast Cancer" and "breast cancer " are the same search."""
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                search_decision("Breast Cancer ", location="Denmark "),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert len(registry.searches) == 1, "the duplicate never reached the registry"
        assert outcome.metrics.duplicates_blocked == 1
        assert outcome.status is RunStatus.COMPLETED

    def test_a_blocked_action_tells_the_agent_why(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                search_decision("breast cancer"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        run_async(runtime.start(GOLDEN))
        assert "already been run" in models["orchestrator"].last_input

    def test_re_inspecting_a_trial_is_blocked(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                inspect_decision(TRIAL_A),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[match()],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert registry.details == [TRIAL_A]
        assert outcome.metrics.duplicates_blocked == 1

    def test_the_same_question_is_not_asked_twice(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                ask_decision("Do you know your HER2 status?"),
                ask_decision("Do you know your HER2 status?"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts(), patch_payload()],
        )
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("I don't know"))

        assert outcome.metrics.clarifications == 1, "only one question reached the patient"
        assert outcome.metrics.duplicates_blocked == 1
        rejected = [
            record
            for record in outcome.trace.records
            if (record.result_summary or "").startswith("That action was rejected")
        ]
        assert len(rejected) == 1, "the refusal is visible in the trace"

    def test_a_gap_the_patient_could_not_resolve_is_not_reasked(self) -> None:
        from app.domain.common import Impact
        from app.domain.patient import KnowledgeGap

        state = AgentState()
        state.open_gap(
            KnowledgeGap(
                id="gap_00000000000a",
                concept="HER2 status",
                reason="required by two trials",
                impact=Impact.HIGH,
                asked_before=True,
                created_at_step=0,
            )
        )
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                ask_decision("What is your HER2 status?", "gap_00000000000a"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
            state=state,
        )
        run_async(runtime.start(GOLDEN))
        assert "already been asked" in models["orchestrator"].last_input


# --------------------------------------------------------------------------
# H. Budget exhaustion
# --------------------------------------------------------------------------


class TestBudgets:
    def test_step_exhaustion_ends_the_run_gracefully(self) -> None:
        state = AgentState()
        state.resource_budget.steps = state.resource_budget.steps.model_copy(
            update={"limit": 2}
        )
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                inspect_decision(TRIAL_B),
            ],
            registry=registry,
            evaluator_responses=[match(), match()],
            reconciler_responses=[profile_facts()],
            state=state,
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.status is RunStatus.TERMINATED_BUDGET_EXHAUSTED
        assert outcome.metrics.forced_termination
        assert outcome.state.completion.termination_reason

    def test_a_cut_short_run_still_presents_what_it_found(self) -> None:
        """Partial completion. Discarding real work would help nobody."""
        state = AgentState()
        state.resource_budget.steps = state.resource_budget.steps.model_copy(
            update={"limit": 2}
        )
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), inspect_decision(TRIAL_A)],
            registry=registry,
            evaluator_responses=[match()],
            reconciler_responses=[profile_facts()],
            state=state,
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.shortlist == (TRIAL_A,)
        assert outcome.status is RunStatus.TERMINATED_BUDGET_EXHAUSTED

    def test_an_exhausted_search_budget_removes_the_action(self) -> None:
        state = AgentState()
        state.resource_budget.searches = state.resource_budget.searches.model_copy(
            update={"limit": 1}
        )
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                search_decision("breast carcinoma"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
            state=state,
        )
        run_async(runtime.start(GOLDEN))
        assert "SEARCH_TRIALS is not available" in models["orchestrator"].last_input

    def test_an_oversized_inspection_batch_is_refused(self) -> None:
        registry = FixtureRegistry(
            default=tuple(study(f"NCT0400{i:04d}") for i in range(1, 9))
        )
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(*[f"NCT0400{i:04d}" for i in range(1, 8)]),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert registry.details == [], "no trial was fetched"
        assert outcome.metrics.failures >= 1
        assert outcome.status is RunStatus.COMPLETED, "the run recovered and finished"

    def test_finish_is_always_available(self) -> None:
        """An agent out of everything else must still be able to conclude."""
        from app.agent.validator import available_actions
        from app.domain.actions import ActionType

        state = AgentState()
        for name in ("steps", "searches", "inspections", "clarifications"):
            budget = getattr(state.resource_budget, name)
            setattr(
                state.resource_budget,
                name,
                budget.model_copy(update={"consumed": budget.limit}),
            )
        assert available_actions(state) == (ActionType.FINISH,)


# --------------------------------------------------------------------------
# I. Registry failure
# --------------------------------------------------------------------------


class TestRegistryFailure:
    def test_a_search_failure_degrades_into_an_observation(self) -> None:
        registry = FixtureRegistry(search_error=TransientRegistryError("rate limited"))
        runtime, models = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.status is RunStatus.COMPLETED, "the run continued"
        assert "could not be reached" in models["orchestrator"].last_input

    def test_one_unreachable_trial_does_not_lose_the_batch(self) -> None:
        registry = FixtureRegistry(
            default=three_danish_trials(),
            detail_errors={TRIAL_B: TransientRegistryError("rate limited")},
        )
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A, TRIAL_B, TRIAL_C),
                finish_decision(TRIAL_A, TRIAL_C),
            ],
            registry=registry,
            evaluator_responses=[match(), match()],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.shortlist == (TRIAL_A, TRIAL_C)
        assert (
            outcome.state.candidate(TRIAL_B).inspection_status is CandidateLifecycle.REJECTED
        )

    def test_inspection_is_paced_between_fetches(self) -> None:
        """The Phase 2 rate-limit finding, handled as runtime policy."""
        from app.agent.executor import CteActionExecutor, ExecutionPolicy
        from app.eligibility.evaluator import EligibilityEvaluator

        from tests.fixtures.model_support import ScriptedModel

        delays: list[float] = []

        async def record(seconds: float) -> None:
            delays.append(seconds)

        executor = CteActionExecutor(
            registry=FixtureRegistry(default=three_danish_trials()),
            evaluator=EligibilityEvaluator(ScriptedModel(match(), match(), match())),
            policy=ExecutionPolicy(inspection_delay_seconds=0.75),
            sleep=record,
        )
        from app.domain.actions import InspectTrialsAction

        state = AgentState()
        run_async(
            executor.execute(
                InspectTrialsAction(
                    decision_summary="read three",
                    trial_ids=(TRIAL_A, TRIAL_B, TRIAL_C),
                ),
                _state_with_candidates(state),
            )
        )
        assert delays == [0.75, 0.75], "paced between fetches, not before the first"


def _state_with_candidates(state: AgentState) -> AgentState:
    """Discovered and coarsely screened, ready to be inspected."""
    for item in three_danish_trials():
        candidate, _ = state.register_discovery(
            item.summary, search_id="search_000000000001"
        )
        candidate.advance_to(CandidateLifecycle.SCREENED)
    return state


# --------------------------------------------------------------------------
# Invalid decisions and stalling
# --------------------------------------------------------------------------


class TestTerminationGuarantees:
    def test_repeated_fruitless_actions_end_the_run(self) -> None:
        """The agent keeps searching and finding nothing new. It cannot loop."""
        registry = FixtureRegistry(default=())
        runtime, _ = build_runtime(
            decisions=[search_decision(f"term {i}") for i in range(8)],
            registry=registry,
            reconciler_responses=[profile_facts()],
            policy=RuntimePolicy(stall_warning_after=2, stall_termination_after=3),
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.status is RunStatus.TERMINATED_NO_PROGRESS
        assert outcome.metrics.forced_termination

    def test_a_question_pauses_even_when_the_run_has_been_stalling(self) -> None:
        """A question is not a stall, however little the last few steps found.

        Live defect: after two fruitless searches the agent asked a specific,
        decision-relevant question. Asking scores as no progress -- the answer
        is the progress, and it cannot exist yet -- so the stall detector saw
        it first and terminated the run, overwriting the AWAITING_USER state
        the executor had just set. The patient was shown results while the
        trace held a question she was never asked.
        """
        registry = FixtureRegistry(default=())
        runtime, _ = build_runtime(
            decisions=[
                search_decision("term 1"),
                search_decision("term 2"),
                ask_decision("What is your HER2 status?", summary="A gap worth closing."),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
            policy=RuntimePolicy(stall_warning_after=2, stall_termination_after=3),
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.status is RunStatus.AWAITING_USER
        assert outcome.pending_question == "What is your HER2 status?"

    def test_the_agent_is_warned_before_it_is_stopped(self) -> None:
        registry = FixtureRegistry(default=())
        runtime, models = build_runtime(
            decisions=[search_decision(f"term {i}") for i in range(8)],
            registry=registry,
            reconciler_responses=[profile_facts()],
            policy=RuntimePolicy(stall_warning_after=2, stall_termination_after=4),
        )
        run_async(runtime.start(GOLDEN))
        assert "no new patient information" in models["orchestrator"].last_input

    def test_unreadable_decisions_end_the_run_rather_than_loop(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[{"nonsense": True}, {"nonsense": True}, {"nonsense": True}],
            registry=registry,
            reconciler_responses=[profile_facts()],
            policy=RuntimePolicy(max_invalid_decisions=3),
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.status is RunStatus.FAILED

    def test_a_transient_model_failure_ends_the_run_cleanly(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[ModelTransientError("provider unavailable")],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.status is RunStatus.FAILED
        assert outcome.state.completion.termination_reason

    def test_an_unreadable_patient_message_does_not_stop_the_run(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[ModelTransientError("reconciler down")],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.status is RunStatus.COMPLETED


# --------------------------------------------------------------------------
# J, K. Invalidation through the loop
# --------------------------------------------------------------------------


class TestAssessmentInvalidation:
    HER2 = (criterion(1, "HER2-positive breast cancer"),)

    def _paused_runtime(self, correction_patch: dict):  # type: ignore[no-untyped-def]
        registry = FixtureRegistry(default=(study(TRIAL_A, criteria=self.HER2),))
        return build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                ask_decision("Do you know your HER2 status?"),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[
                match(patient_fact_ids=["fact_000000000002"]),
            ],
            reconciler_responses=[profile_facts(), correction_patch],
        )

    def test_a_relevant_correction_invalidates_the_assessment(self) -> None:
        """The assessment cited the condition fact; that fact was corrected."""
        correction = patch_payload(
            supersede_facts=[
                {
                    "fact_id": "fact_000000000002",
                    "replacement": fact_payload(
                        concept="condition",
                        value="ovarian cancer",
                        normalized_value="ovarian cancer",
                        source_type="PATIENT_CORRECTION",
                        evidence_text="Actually it is ovarian cancer",
                    ),
                }
            ],
            summary="corrected the diagnosis",
        )
        runtime, _ = self._paused_runtime(correction)
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("Actually it is ovarian cancer"))

        assert outcome.state.candidate(TRIAL_A).semantic_assessment is None
        assert outcome.metrics.assessments_invalidated == 1

    def test_an_irrelevant_change_preserves_the_assessment(self) -> None:
        """The new fact was never cited, so the conclusion still stands."""
        unrelated = patch_payload(
            add_facts=[
                fact_payload(
                    concept="allergy:penicillin",
                    value="yes",
                    normalized_value="yes",
                    source_type="PATIENT_EXPLICIT",
                    evidence_text="I am allergic to penicillin",
                )
            ],
            summary="recorded an allergy",
        )
        runtime, _ = self._paused_runtime(unrelated)
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("I am allergic to penicillin"))

        assert outcome.state.candidate(TRIAL_A).semantic_assessment is not None
        assert outcome.metrics.assessments_invalidated == 0


# --------------------------------------------------------------------------
# Data minimisation at the orchestrator boundary
# --------------------------------------------------------------------------


class TestProjectionBoundary:
    def test_the_orchestrator_never_sees_raw_criteria(self) -> None:
        long_criterion = criterion(
            1, "Histologically confirmed disease with a very distinctive marker phrase XYZZY"
        )
        registry = FixtureRegistry(default=(study(TRIAL_A, criteria=(long_criterion,)),))
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                finish_decision(TRIAL_A),
            ],
            registry=registry,
            evaluator_responses=[match()],
            reconciler_responses=[profile_facts()],
        )
        run_async(runtime.start(GOLDEN))

        for call in models["orchestrator"].calls:
            assert "XYZZY" not in str(call["input_text"])

    def test_the_orchestrator_sees_budgets_and_progress(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        run_async(runtime.start(GOLDEN))

        rendered = models["orchestrator"].last_input
        assert "REMAINING BUDGET" in rendered
        assert "AVAILABLE ACTIONS" in rendered
        assert "discovered" in rendered

    def test_no_hidden_reasoning_is_stored_anywhere(self) -> None:
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        serialised = outcome.trace.model_dump_json().lower()
        for banned in ("chain_of_thought", "reasoning_content", "thinking"):
            assert banned not in serialised
