"""Phase 7 adversarial review: probing the Phase 6 design for defects.

Every test here started as a question about whether something works, not an
assertion that it does. Three found real defects, all fixed and marked below.
"""

from __future__ import annotations

import pytest
from app.agent.model import ModelOutputError
from app.agent.orchestrator import _to_action
from app.agent.projector import StateProjector
from app.agent.validator import available_actions
from app.domain.actions import ActionType, AskUserAction
from app.domain.common import ConfidenceLevel, Impact
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintType,
    CriterionOutcome,
    EligibilityClassification,
    Materiality,
    NormalizedEligibility,
)
from app.domain.patient import FactSource, KnowledgeGap, PatientProfile
from app.domain.state import AgentState
from app.domain.trial import CandidateLifecycle
from app.eligibility.evaluator import EligibilityEvaluator, EligibilityProjection
from app.eligibility.invalidation import assess_staleness

from tests.fixtures.agent_support import (
    FixtureRegistry,
    build_runtime,
    criterion,
    finish_decision,
    inspect_decision,
    search_decision,
    study,
)
from tests.fixtures.builders import criterion_id, make_constraint, make_fact, make_screening
from tests.fixtures.model_support import (
    ScriptedModel,
    assessment_payload,
    criterion_payload,
    fact_payload,
    patch_payload,
)
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.behavior

GOLDEN = "I am a 60 year old woman in Copenhagen with breast cancer. I can travel in Denmark."


def profile_facts() -> dict:
    return patch_payload(
        add_facts=[
            fact_payload(
                concept="condition",
                value="breast cancer",
                normalized_value="breast cancer",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I am a 60 year old woman in Copenhagen with breast cancer.",
            ),
            fact_payload(
                concept="biomarker:her2",
                value="positive",
                normalized_value="positive",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I am a 60 year old woman in Copenhagen with breast cancer.",
            ),
            fact_payload(
                concept="travel:countries",
                value="Denmark",
                normalized_value="Denmark",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I can travel in Denmark.",
            ),
        ],
        summary="recorded the patient",
    )


def clinical_fact(n: int, concept: str, value: str):  # type: ignore[no-untyped-def]
    return make_fact(
        n=n,
        concept=concept,
        value=value,
        normalized_value=value,
        source_type=FactSource.PATIENT_EXPLICIT,
        evidence_text=f"{concept} {value}",
    )


def profile_with(*facts):  # type: ignore[no-untyped-def]
    profile = PatientProfile()
    for fact in facts:
        profile.add_fact(fact)
    return profile


# --------------------------------------------------------------------------
# 1. Search-first: is it policy, or judgement?
# --------------------------------------------------------------------------


class TestSearchFirstIsNotMandatory:
    """Live probing showed a real defect here. These lock the fix in."""

    def test_ask_user_is_legal_as_the_very_first_action(self) -> None:
        """Nothing in runtime policy forces discovery to come first."""
        assert ActionType.ASK_USER in available_actions(AgentState())

    def test_a_contradiction_shows_the_orchestrator_what_it_is_between(self) -> None:
        """DEFECT FIXED: the projection named a contradiction without its values.

        Conflicting facts are excluded from ``active_facts``, correctly -- neither
        side is known. But projecting only the description left the agent unable
        to judge how much the contradiction mattered, or to ask a question that
        would settle it. It searched both branches instead.
        """
        state = AgentState()
        state.patient_profile.add_fact(clinical_fact(1, "condition", "breast cancer"))
        state.patient_profile.add_fact(clinical_fact(2, "condition", "ovarian cancer"))
        state.patient_profile.record_conflict(
            concept="condition",
            fact_ids=("fact_000000000001", "fact_000000000002"),
            description="two different diagnoses reported",
            step=0,
        )

        context = StateProjector().project(state, available=available_actions(state))
        rendered = context.render()

        assert "breast cancer" in rendered
        assert "ovarian cancer" in rendered
        assert "UNRESOLVED CONTRADICTIONS" in rendered

    def test_the_prompt_permits_asking_first_when_the_disease_is_unsettled(self) -> None:
        from app.agent.prompts.orchestrator import ORCHESTRATOR_INSTRUCTIONS

        assert "disease itself is unsettled" in ORCHESTRATOR_INSTRUCTIONS
        assert "Search before you ask" in ORCHESTRATOR_INSTRUCTIONS, (
            "the general rule must survive the carve-out"
        )

    def test_the_carve_out_is_scoped_to_the_diagnosis_only(self) -> None:
        """It must not become a licence to interrogate about anything missing."""
        from app.agent.prompts.orchestrator import ORCHESTRATOR_INSTRUCTIONS

        assert "diagnosis alone" in ORCHESTRATOR_INSTRUCTIONS


class TestAdvisoryReferencesDoNotDestroyDecisions:
    """DEFECT FIXED: an invented gap ID discarded a correct question."""

    def test_an_unparseable_gap_reference_is_dropped_not_fatal(self) -> None:
        """Live: the model invented `condition_diagnosis_conflict` for a conflict.

        A contradiction is not a gap, so no valid ID existed. The strict pattern
        rejected the whole action three times and failed the run -- discarding a
        perfectly good question over an advisory annotation.
        """
        action = _to_action(
            {
                "action_type": "ASK_USER",
                "decision_summary": "resolve the diagnosis first",
                "question": "Which cancer is your treatment for?",
                "knowledge_gap_ids": ["condition_diagnosis_conflict"],
                "search_intent": None,
                "condition_terms": None,
                "location": None,
                "additional_terms": None,
                "trial_ids": None,
                "ranked_trial_ids": None,
            }
        )
        assert isinstance(action, AskUserAction)
        assert action.question == "Which cancer is your treatment for?"
        assert action.knowledge_gap_ids == ()

    def test_a_valid_gap_reference_survives(self) -> None:
        action = _to_action(
            {
                "action_type": "ASK_USER",
                "decision_summary": "ask about HER2",
                "question": "Do you know your HER2 status?",
                "knowledge_gap_ids": ["gap_0000000000aa", "not-a-gap"],
                "search_intent": None,
                "condition_terms": None,
                "location": None,
                "additional_terms": None,
                "trial_ids": None,
                "ranked_trial_ids": None,
            }
        )
        assert action.knowledge_gap_ids == ("gap_0000000000aa",)

    def test_a_question_with_no_text_is_still_rejected(self) -> None:
        """Leniency covers annotations, not the substance of the action."""
        with pytest.raises(ModelOutputError, match="not well formed"):
            _to_action(
                {
                    "action_type": "ASK_USER",
                    "decision_summary": "ask something",
                    "question": None,
                    "knowledge_gap_ids": None,
                    "search_intent": None,
                    "condition_terms": None,
                    "location": None,
                    "additional_terms": None,
                    "trial_ids": None,
                    "ranked_trial_ids": None,
                }
            )


# --------------------------------------------------------------------------
# 3. Projection family stress
# --------------------------------------------------------------------------


class TestProjectionVocabularyStress:
    """Synonym pairs that share no token with the criterion."""

    @pytest.mark.parametrize(
        ("concept", "value", "criterion_text"),
        [
            ("prior_treatment:tamoxifen", "completed", "Prior endocrine therapy required"),
            (
                "prior_treatment:trastuzumab",
                "completed",
                "Previous HER2-directed therapy required",
            ),
            ("disease_extent", "spread to liver", "Metastatic disease required"),
            ("prior_treatment:mastectomy", "completed", "Prior breast surgery required"),
            ("biomarker:her2", "positive", "Tumour must overexpress the target receptor"),
            ("stage", "2", "Locally advanced disease, not metastatic"),
        ],
    )
    def test_a_clinically_relevant_fact_is_never_withheld(
        self, concept: str, value: str, criterion_text: str
    ) -> None:
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, concept, value)),
            NormalizedEligibility(criteria=(criterion(1, criterion_text),)),
        )
        assert projection.fact_ids == {"fact_000000000001"}, (
            f"{concept} was withheld from '{criterion_text}' and would become a false UNKNOWN"
        )

    def test_projection_growth_stays_proportionate(self) -> None:
        """Widening relevance must not mean sending the whole profile."""
        facts = [
            clinical_fact(1, "condition", "breast cancer"),
            clinical_fact(2, "biomarker:her2", "positive"),
            clinical_fact(3, "prior_treatment:tamoxifen", "completed"),
            clinical_fact(4, "occupation", "teacher"),
            clinical_fact(5, "hobby", "cycling"),
            clinical_fact(6, "travel:countries", "Denmark"),
            clinical_fact(7, "home:city", "Copenhagen"),
        ]
        projection = EligibilityProjection.for_trial(
            profile_with(*facts),
            NormalizedEligibility(criteria=(criterion(1, "HER2-positive breast cancer"),)),
        )
        assert len(projection.facts) == 3, "only the clinical facts"
        assert projection.withheld_count == 2, "occupation and hobby"

    def test_logistics_never_reach_the_evaluator_even_when_words_overlap(self) -> None:
        """Geography is the screener's; a word match must not smuggle it through."""
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, "travel:countries", "Denmark")),
            NormalizedEligibility(
                criteria=(criterion(1, "Participants must reside in Denmark"),)
            ),
        )
        assert projection.facts == ()


# --------------------------------------------------------------------------
# 4. Criterion kind / materiality matrix
# --------------------------------------------------------------------------


def evaluate_one(  # type: ignore[no-untyped-def]
    kind: str, materiality: str, outcome: str = "UNKNOWN"
):
    screening = make_screening(
        make_constraint(result=ConstraintOutcome.PASS),
        make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.PASS),
    )
    payload = assessment_payload(
        criterion_payload(
            criterion_id=criterion_id(1),
            outcome=outcome,
            materiality=materiality,
            criterion_kind=kind,
            missing_information="the requirement" if outcome == "UNKNOWN" else None,
        )
    )
    return run_async(
        EligibilityEvaluator(ScriptedModel(payload)).evaluate(
            nct_id="NCT04512345",
            eligibility=NormalizedEligibility(criteria=(criterion(1, "A requirement"),)),
            screening=screening,
            profile=profile_with(clinical_fact(1, "condition", "breast cancer")),
        )
    )


class TestCriterionKindMatrix:
    @pytest.mark.parametrize(
        "requirement",
        [
            "biomarker requirement",
            "prior-treatment requirement",
            "disease-stage requirement",
            "washout period",
            "organ-function requirement",
        ],
    )
    def test_a_clinical_unknown_cannot_be_waved_through(self, requirement: str) -> None:
        result = evaluate_one("CLINICAL", "MINOR")
        assert result.assessment.unknowns[0].materiality is Materiality.MATERIAL
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    @pytest.mark.parametrize("requirement", ["contraception", "follow-up", "questionnaire"])
    def test_an_administrative_unknown_may_stay_minor(self, requirement: str) -> None:
        result = evaluate_one("ADMINISTRATIVE", "MINOR")
        assert result.assessment.unknowns[0].materiality is Materiality.MINOR
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE

    def test_an_administrative_criterion_called_material_stays_material(self) -> None:
        """Escalation is one-way. The model may raise concern, never lower it."""
        result = evaluate_one("ADMINISTRATIVE", "MATERIAL")
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_a_missing_criterion_kind_defaults_to_clinical(self) -> None:
        """An unclassified criterion is treated as decisive."""
        from app.eligibility.evaluator import _Assessed

        assessed = _Assessed.model_validate(
            {
                "criterion_id": criterion_id(1),
                "outcome": "UNKNOWN",
                "materiality": "MINOR",
                "confidence": "LOW",
                "explanation": "unclear",
                "missing_information": "something",
            }
        )
        from app.eligibility.evaluator import CriterionKind

        assert assessed.criterion_kind is CriterionKind.CLINICAL

    def test_a_clinical_match_is_not_escalated(self) -> None:
        result = evaluate_one("CLINICAL", "MINOR", outcome="MATCH")
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE


# --------------------------------------------------------------------------
# 5. Reevaluation lifecycle stress
# --------------------------------------------------------------------------


class TestReevaluationLifecycle:
    def test_a_reopened_candidate_can_be_inspected_again(self) -> None:
        state = AgentState()
        summary = study("NCT04000001").summary
        candidate, _ = state.register_discovery(summary, search_id="search_000000000001")
        candidate.advance_to(CandidateLifecycle.SCREENED)
        candidate.advance_to(CandidateLifecycle.SELECTED_FOR_INSPECTION)
        candidate.advance_to(CandidateLifecycle.INSPECTED)
        candidate.advance_to(CandidateLifecycle.EVALUATED)

        candidate.reopen_for_reevaluation()
        assert candidate.inspection_status is CandidateLifecycle.SCREENED
        assert candidate.can_advance_to(CandidateLifecycle.SELECTED_FOR_INSPECTION)

    def test_a_shortlisted_candidate_can_be_reopened(self) -> None:
        """DEFECT FIXED: a correction after delivery crashed mid-update.

        ``validate_assignment`` checks the model on every field set, so rolling
        the lifecycle back to SCREENED while ``shortlist_status`` still read
        SHORTLISTED tripped the invariant. Only reachable once a shortlist had
        actually been presented, which is exactly when a patient corrects
        something.
        """
        from app.domain.trial import ShortlistStatus

        state = AgentState()
        candidate, _ = state.register_discovery(
            study("NCT04000001").summary, search_id="search_000000000001"
        )
        for target in (
            CandidateLifecycle.SCREENED,
            CandidateLifecycle.SELECTED_FOR_INSPECTION,
            CandidateLifecycle.INSPECTED,
            CandidateLifecycle.EVALUATED,
            CandidateLifecycle.SHORTLISTED,
        ):
            candidate.advance_to(target)
        candidate.shortlist_status = ShortlistStatus.SHORTLISTED

        candidate.reopen_for_reevaluation()

        assert candidate.inspection_status is CandidateLifecycle.SCREENED
        assert candidate.shortlist_status is ShortlistStatus.PENDING

    def test_reopening_is_idempotent(self) -> None:
        """Repeated corrections must not walk a candidate backwards forever."""
        state = AgentState()
        candidate, _ = state.register_discovery(
            study("NCT04000001").summary, search_id="search_000000000001"
        )
        candidate.advance_to(CandidateLifecycle.SCREENED)
        for _ in range(5):
            candidate.reopen_for_reevaluation()
        assert candidate.inspection_status is CandidateLifecycle.SCREENED

    def test_a_rejected_candidate_is_not_resurrected(self) -> None:
        """A hard deterministic failure stays failed through any correction."""
        state = AgentState()
        candidate, _ = state.register_discovery(
            study("NCT04000001").summary, search_id="search_000000000001"
        )
        candidate.advance_to(CandidateLifecycle.REJECTED, reason="age out of range")
        candidate.reopen_for_reevaluation()
        assert candidate.inspection_status is CandidateLifecycle.REJECTED

    def test_only_the_affected_candidate_reopens(self) -> None:
        registry = FixtureRegistry(
            default=(
                study("NCT04000001", criteria=(criterion(1, "HER2-positive disease"),)),
                study("NCT04000002", criteria=(criterion(1, "Any breast cancer"),)),
            )
        )
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision("NCT04000001", "NCT04000002"),
                ask_user_placeholder(),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[
                assessment_payload(
                    criterion_payload(
                        criterion_id=criterion_id(1),
                        patient_fact_ids=["fact_000000000001"],
                    )
                ),
                assessment_payload(
                    criterion_payload(
                        criterion_id=criterion_id(1),
                        patient_fact_ids=["fact_000000000002"],
                    )
                ),  # biomarker:her2 -- untouched by the diagnosis correction
            ],
            reconciler_responses=[
                profile_facts(),
                patch_payload(
                    supersede_facts=[
                        {
                            "fact_id": "fact_000000000001",
                            "replacement": fact_payload(
                                concept="condition",
                                value="ovarian cancer",
                                normalized_value="ovarian cancer",
                                source_type="PATIENT_CORRECTION",
                                evidence_text="Actually it is ovarian cancer",
                            ),
                        }
                    ],
                    summary="corrected",
                ),
            ],
        )
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("Actually it is ovarian cancer"))

        assert outcome.state.candidate("NCT04000001").semantic_assessment is None
        assert outcome.state.candidate("NCT04000002").semantic_assessment is not None
        assert outcome.metrics.assessments_invalidated == 1

    def test_two_candidates_sharing_one_changed_fact_both_reopen(self) -> None:
        from app.domain.eligibility import (
            CriterionType,
            EligibilityAssessment,
            EligibilityEvidence,
            ReasoningType,
        )

        shared = EligibilityEvidence(
            criterion_id=criterion_id(1),
            criterion_type=CriterionType.INCLUSION,
            trial_evidence="HER2-positive disease",
            patient_fact_ids=("fact_000000000001",),
            outcome=CriterionOutcome.MATCH,
            reasoning_type=ReasoningType.SEMANTIC,
            confidence=ConfidenceLevel.HIGH,
            explanation="matches",
        )
        assessment = EligibilityAssessment(
            classification=EligibilityClassification.LIKELY_ELIGIBLE,
            supporting_evidence=(shared,),
            rationale="ok",
            confidence=ConfidenceLevel.HIGH,
            evaluated_against_profile_version=1,
            evaluator_model_config_version="test-model/medium",
        )
        verdict = assess_staleness(
            assessment, profile_version=2, changed_fact_ids={"fact_000000000001"}
        )
        assert verdict.is_stale


def ask_user_placeholder() -> dict:
    from tests.fixtures.agent_support import ask_decision

    return ask_decision("Has anything changed about your diagnosis?")


# --------------------------------------------------------------------------
# 6. Hidden fixed-pipeline audit, by behaviour
# --------------------------------------------------------------------------


class TestNoHiddenSequencing:
    def test_inspection_is_not_forced_by_candidates_existing(self) -> None:
        """Discovery then straight to FINISH is a legal trajectory."""
        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.trajectory == ("SEARCH_TRIALS", "FINISH")
        assert registry.details == []

    def test_finish_is_legal_after_a_zero_result_search(self) -> None:
        registry = FixtureRegistry(default=())
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.status.value == "COMPLETED"
        assert outcome.shortlist == ()

    def test_search_can_follow_inspection(self) -> None:
        """Refinement after evidence, not a fixed discover-then-read order."""
        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision("NCT04000001"),
                search_decision("breast carcinoma"),
                finish_decision("NCT04000001"),
            ],
            registry=registry,
            evaluator_responses=[
                assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
            ],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.trajectory == (
            "SEARCH_TRIALS",
            "INSPECT_TRIALS",
            "SEARCH_TRIALS",
            "FINISH",
        )

    def test_the_agent_may_stop_with_search_budget_remaining(self) -> None:
        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, _ = build_runtime(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.state.resource_budget.searches.remaining == 3

    def test_finish_is_legal_with_partial_evidence(self) -> None:
        """Two found, one read, one recommended."""
        registry = FixtureRegistry(
            default=(study("NCT04000001"), study("NCT04000002"))
        )
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision("NCT04000001"),
                finish_decision("NCT04000001"),
            ],
            registry=registry,
            evaluator_responses=[
                assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
            ],
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.shortlist == ("NCT04000001",)
        assert (
            outcome.state.candidate("NCT04000002").inspection_status
            is CandidateLifecycle.SCREENED
        )


# --------------------------------------------------------------------------
# 7. Diminishing returns are visible to the agent
# --------------------------------------------------------------------------


class TestDiminishingReturnsAreObservable:
    def test_novelty_is_reported_per_search(self) -> None:
        """The agent cannot judge diminishing returns it cannot see."""
        registry = FixtureRegistry(default=(study("NCT04000001"), study("NCT04000002")))
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                search_decision("breast carcinoma"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        run_async(runtime.start(GOLDEN))

        rendered = models["orchestrator"].last_input
        assert "2 new" in rendered, "the first search's novelty"
        assert "0 new" in rendered, "the second search added nothing"


# --------------------------------------------------------------------------
# 8. Clarification quality
# --------------------------------------------------------------------------


class TestClarificationDiscipline:
    def test_a_differently_worded_repeat_of_a_closed_question_is_blocked(self) -> None:
        """Fingerprints catch identical text; the gap flag catches rephrasing."""
        from tests.fixtures.agent_support import ask_decision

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
        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, models = build_runtime(
            decisions=[
                ask_decision("Could you tell me your HER2 result?", "gap_00000000000a"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
            state=state,
        )
        outcome = run_async(runtime.start(GOLDEN))

        assert outcome.metrics.clarifications == 0
        assert "already been asked" in models["orchestrator"].last_input

    def test_an_unresolved_gap_is_shown_with_its_impact_and_reach(self) -> None:
        state = AgentState()
        state.open_gap(
            KnowledgeGap(
                id="gap_00000000000a",
                concept="HER2 status",
                reason="required by three trials",
                related_trial_ids=("NCT04000001", "NCT04000002", "NCT04000003"),
                impact=Impact.HIGH,
                created_at_step=0,
            )
        )
        context = StateProjector().project(state, available=available_actions(state))
        rendered = context.render()
        assert "HIGH" in rendered
        assert "affects 3 trials" in rendered


# --------------------------------------------------------------------------
# 11. Safety invariants under runtime control
# --------------------------------------------------------------------------


class TestSafetyUnderRuntime:
    def test_patient_uncertainty_never_reaches_deterministic_screening(self) -> None:
        from app.eligibility.deterministic import PatientScreeningProfile

        profile = profile_with(
            make_fact(
                n=1,
                concept="age",
                value="80",
                normalized_value=80,
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
            )
        )
        assert PatientScreeningProfile.from_profile(profile).age_years is None

    def test_a_correction_leaves_the_original_traceable(self) -> None:
        from app.domain.patient import FactStatus

        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                ask_user_placeholder(),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[
                profile_facts(),
                patch_payload(
                    supersede_facts=[
                        {
                            "fact_id": "fact_000000000001",
                            "replacement": fact_payload(
                                concept="condition",
                                value="ovarian cancer",
                                normalized_value="ovarian cancer",
                                source_type="PATIENT_CORRECTION",
                                evidence_text="Actually it is ovarian cancer",
                            ),
                        }
                    ],
                    summary="corrected",
                ),
            ],
        )
        run_async(runtime.start(GOLDEN))
        outcome = run_async(runtime.resume("Actually it is ovarian cancer"))

        original = outcome.state.patient_profile.fact_by_id("fact_000000000001")
        assert original.status is FactStatus.SUPERSEDED
        assert original.value == "breast cancer", "history survives the correction"

    def test_the_shortlist_can_never_contain_an_unassessed_trial(self) -> None:
        registry = FixtureRegistry(default=(study("NCT04000001"),))
        runtime, _ = build_runtime(
            decisions=[
                search_decision("breast cancer"),
                finish_decision("NCT04000001"),
                finish_decision(),
            ],
            registry=registry,
            reconciler_responses=[profile_facts()],
        )
        outcome = run_async(runtime.start(GOLDEN))
        assert outcome.shortlist == ()
