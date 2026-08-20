"""Suppressing a question must not quietly answer the criterion.

The Phase 10 rule stops the agent asking a postmenopausal patient to confirm
she is not pregnant. The risk in any such rule is that it drifts from "do not
ask this" into "treat this as satisfied" -- turning an inference about the
patient into positive evidence for a trial. These tests hold the boundary at
the two places it could be crossed: where a gap becomes a question, and where
a criterion reaches the patient's screen.
"""

from __future__ import annotations

import pytest
from app.agent.executor import _register_gaps
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    CriterionOutcome,
    CriterionType,
    EligibilityAssessment,
    EligibilityClassification,
    EligibilityEvidence,
    Materiality,
    ReasoningType,
)
from app.domain.patient import FactSource, PatientFact
from app.domain.state import AgentState
from app.domain.trial import CandidateTrial, DiscoveryMetadata
from app.eligibility.evaluator import KnowledgeGapCandidate
from app.rendering.result_renderer import render_candidate

from tests.fixtures.builders import (
    criterion_id,
    fact_id,
    make_summary,
    nct_id,
    search_id,
    turn_id,
)

pytestmark = pytest.mark.integration

PREGNANCY_QUESTION = "Are you currently pregnant or breastfeeding?"


def state_for(*facts: tuple[str, str]) -> AgentState:
    state = AgentState()
    for index, (concept, value) in enumerate(facts):
        state.add_patient_fact(
            PatientFact(
                id=fact_id(index + 1),
                concept=concept,
                value=value,
                source_type=FactSource.PATIENT_EXPLICIT,
                certainty=ConfidenceLevel.HIGH,
                evidence_text=value,
                source_message_id=turn_id(1),
                created_at_step=0,
            )
        )
    return state


def pregnancy_gap() -> KnowledgeGapCandidate:
    return KnowledgeGapCandidate(
        concept="pregnancy status",
        reason="Needed to decide an eligibility criterion for NCT09000001.",
        related_trial_id="NCT09000001",
        related_criterion_id=criterion_id(3),
        candidate_question=PREGNANCY_QUESTION,
    )


def her2_gap() -> KnowledgeGapCandidate:
    return KnowledgeGapCandidate(
        concept="her2 status",
        reason="Needed to decide an eligibility criterion for NCT09000002.",
        related_trial_id="NCT09000002",
        related_criterion_id=criterion_id(4),
        candidate_question="Do you know your HER2 receptor status?",
    )


class TestTheQuestionIsWithheld:
    def test_a_postmenopausal_patient_is_not_asked(self) -> None:
        state = state_for(("menopausal status", "postmenopausal"))
        opened, withheld = _register_gaps(state, [pregnancy_gap()])

        assert opened == 0
        assert state.open_gaps() == ()
        assert len(withheld) == 1

    def test_a_male_patient_is_not_asked(self) -> None:
        """The other applicability boundary the fixtures support."""
        state = state_for(("sex", "male"))
        opened, _ = _register_gaps(state, [pregnancy_gap()])
        assert opened == 0

    def test_withholding_is_auditable_and_says_why(self) -> None:
        state = state_for(("menopausal status", "postmenopausal"))
        _, withheld = _register_gaps(state, [pregnancy_gap()])
        assert "pregnancy status" in withheld[0]
        assert "postmenopausal" in withheld[0]

    def test_an_unrelated_question_is_still_asked(self) -> None:
        """The rule is narrow. It must not suppress anything else."""
        state = state_for(("menopausal status", "postmenopausal"))
        opened, withheld = _register_gaps(state, [pregnancy_gap(), her2_gap()])

        assert opened == 1
        assert withheld and "her2" not in withheld[0].lower()
        assert state.open_gaps()[0].concept == "her2 status"

    def test_a_premenopausal_patient_is_still_asked(self) -> None:
        state = state_for(("menopausal status", "premenopausal"))
        opened, withheld = _register_gaps(state, [pregnancy_gap()])
        assert opened == 1
        assert withheld == []


class TestTheCriterionIsNotAnswered:
    """The half that matters. Not asking is not the same as knowing."""

    def assessment_with_unresolved_pregnancy(self) -> EligibilityAssessment:
        return EligibilityAssessment(
            classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
            supporting_evidence=(
                EligibilityEvidence(
                    criterion_id=criterion_id(1),
                    criterion_type=CriterionType.INCLUSION,
                    trial_evidence="Hormone-receptor-positive breast cancer",
                    patient_fact_ids=(fact_id(1),),
                    outcome=CriterionOutcome.MATCH,
                    reasoning_type=ReasoningType.SEMANTIC,
                    confidence=ConfidenceLevel.HIGH,
                    materiality=Materiality.MATERIAL,
                    explanation="receptor status on file matches",
                ),
            ),
            unknowns=(
                EligibilityEvidence(
                    criterion_id=criterion_id(3),
                    criterion_type=CriterionType.EXCLUSION,
                    trial_evidence="Pregnant or breastfeeding women are excluded",
                    patient_fact_ids=(),
                    outcome=CriterionOutcome.UNKNOWN,
                    reasoning_type=ReasoningType.SEMANTIC,
                    confidence=ConfidenceLevel.LOW,
                    materiality=Materiality.MATERIAL,
                    explanation="nothing on file establishes pregnancy status",
                    missing_information="Current pregnancy and breastfeeding status.",
                ),
            ),
            rationale="one criterion is unresolved",
            confidence=ConfidenceLevel.MEDIUM,
            nct_id="NCT09000001",
            evaluated_against_profile_version=1,
            evaluator_model_config_version="test-model/high",
        )

    def test_the_suppressed_criterion_stays_unknown(self) -> None:
        assessment = self.assessment_with_unresolved_pregnancy()
        assert assessment.material_unknowns
        assert assessment.unknowns[0].outcome is CriterionOutcome.UNKNOWN

    def test_it_is_never_promoted_to_supporting_evidence(self) -> None:
        """The failure this guards against: an inference becoming a match."""
        assessment = self.assessment_with_unresolved_pregnancy()
        outcomes = {item.outcome for item in assessment.supporting_evidence}
        assert CriterionOutcome.UNKNOWN not in outcomes
        assert all(
            "pregnan" not in item.trial_evidence.lower()
            for item in assessment.supporting_evidence
        )

    def test_the_patient_still_sees_it_needs_confirming(self) -> None:
        candidate = _candidate_with(self.assessment_with_unresolved_pregnancy())
        rendered = render_candidate(candidate)

        assert rendered is not None
        assert any("pregnan" in item.lower() for item in rendered.needs_confirmation)
        assert rendered.requires_clinical_confirmation

    def test_an_unresolved_material_unknown_blocks_likely_eligible(self) -> None:
        """The last line of defence, enforced on construction by the domain.

        Even if every guard above were bypassed and the evaluator returned
        LIKELY_ELIGIBLE for a trial with an unresolved material criterion, the
        assessment could not be built. Nothing the model says can produce that
        object.
        """
        base = self.assessment_with_unresolved_pregnancy()
        with pytest.raises(ValueError, match="material unknown"):
            EligibilityAssessment(
                classification=EligibilityClassification.LIKELY_ELIGIBLE,
                supporting_evidence=base.supporting_evidence,
                unknowns=base.unknowns,
                rationale=base.rationale,
                confidence=base.confidence,
                nct_id=base.nct_id,
                evaluated_against_profile_version=1,
                evaluator_model_config_version="test-model/high",
            )


def _candidate_with(assessment: EligibilityAssessment) -> CandidateTrial:
    return CandidateTrial(
        nct_id=nct_id(1),
        discovery_metadata=DiscoveryMetadata(
            discovered_by_search_id=search_id(1), discovered_at_step=1
        ),
        summary=make_summary(n=1),
        semantic_assessment=assessment,
        evidence=assessment.all_evidence,
    )
