"""Probes for the two risks carried forward from Phase 5.

Neither was redesigned pre-emptively. These tests exist to find out whether they
produce a concrete defect, and they did -- both fixes are the narrowest boundary
that closes the hole, and both are asserted here.

**Risk A -- projection vocabulary.** Facts reach the evaluator by token overlap
with the criteria text. Clinical writing is full of synonyms: a patient's
`prior_treatment:tamoxifen` shares no word with "prior endocrine therapy". A
withheld fact becomes a false UNKNOWN, which caps a trial the patient actually
qualifies for.

**Risk B -- model-assigned materiality.** Materiality decides whether an
unresolved criterion caps the result. A model that marks a decisive clinical
requirement MINOR produces LIKELY_ELIGIBLE on a trial whose central question is
unanswered -- the exact overclaim this system exists to prevent.
"""

from __future__ import annotations

import pytest
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintType,
    EligibilityClassification,
    Materiality,
    NormalizedEligibility,
)
from app.domain.patient import FactSource, PatientProfile
from app.eligibility.evaluator import EligibilityEvaluator, EligibilityProjection

from tests.fixtures.agent_support import criterion
from tests.fixtures.builders import criterion_id, make_constraint, make_fact, make_screening
from tests.fixtures.model_support import (
    ScriptedModel,
    assessment_payload,
    criterion_payload,
)
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.behavior


def profile_with(*facts):  # type: ignore[no-untyped-def]
    profile = PatientProfile()
    for fact in facts:
        profile.add_fact(fact)
    return profile


def clinical_fact(n: int, concept: str, value: str):  # type: ignore[no-untyped-def]
    return make_fact(
        n=n,
        concept=concept,
        value=value,
        normalized_value=value,
        source_type=FactSource.PATIENT_EXPLICIT,
        evidence_text=f"{concept} {value}",
    )


# --------------------------------------------------------------------------
# Risk A: projection vocabulary
# --------------------------------------------------------------------------


class TestProjectionVocabulary:
    """A relevant fact must reach the evaluator even when the words differ."""

    def test_a_synonym_criterion_still_receives_the_treatment_fact(self) -> None:
        """"tamoxifen" and "endocrine therapy" share no token.

        Before the fix the fact was withheld and the criterion came back UNKNOWN,
        capping a trial the patient plainly qualified for.
        """
        eligibility = NormalizedEligibility(
            criteria=(criterion(1, "Prior endocrine therapy for breast cancer"),)
        )
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, "prior_treatment:tamoxifen", "completed")),
            eligibility,
        )
        assert projection.fact_ids == {"fact_000000000001"}

    def test_a_biomarker_reaches_a_criterion_phrased_differently(self) -> None:
        eligibility = NormalizedEligibility(
            criteria=(criterion(1, "Tumour must overexpress the receptor of interest"),)
        )
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, "biomarker:her2", "positive")), eligibility
        )
        assert projection.fact_ids == {"fact_000000000001"}

    def test_stage_reaches_a_criterion_that_never_says_stage(self) -> None:
        eligibility = NormalizedEligibility(
            criteria=(criterion(1, "Locally advanced disease, not metastatic"),)
        )
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, "stage", "2")), eligibility
        )
        assert projection.fact_ids == {"fact_000000000001"}

    def test_logistics_are_still_withheld(self) -> None:
        """Widening clinical relevance must not weaken data minimisation."""
        from app.domain import concepts

        eligibility = NormalizedEligibility(criteria=(criterion(1, "Any criterion"),))
        projection = EligibilityProjection.for_trial(
            profile_with(
                clinical_fact(1, concepts.TRAVEL_COUNTRIES, "Denmark"),
                clinical_fact(2, concepts.HOME_CITY, "Copenhagen"),
            ),
            eligibility,
        )
        assert projection.facts == ()

    def test_an_unrelated_non_clinical_fact_is_still_withheld(self) -> None:
        eligibility = NormalizedEligibility(criteria=(criterion(1, "HER2-positive disease"),))
        projection = EligibilityProjection.for_trial(
            profile_with(clinical_fact(1, "occupation", "teacher")), eligibility
        )
        assert projection.facts == ()
        assert projection.withheld_count == 1


# --------------------------------------------------------------------------
# Risk B: model-assigned materiality
# --------------------------------------------------------------------------


def evaluate(payload, eligibility):  # type: ignore[no-untyped-def]
    screening = make_screening(
        make_constraint(result=ConstraintOutcome.PASS),
        make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.PASS),
    )
    return run_async(
        EligibilityEvaluator(ScriptedModel(payload)).evaluate(
            nct_id="NCT04512345",
            eligibility=eligibility,
            screening=screening,
            profile=profile_with(clinical_fact(1, "condition", "breast cancer")),
        )
    )


class TestMaterialityCannotBeCasuallyWaived:
    """An unestablished clinical requirement is material whatever the model says."""

    CLINICAL = NormalizedEligibility(
        criteria=(criterion(1, "HER2-positive breast cancer confirmed by IHC"),)
    )

    def test_a_clinical_unknown_marked_minor_is_escalated(self) -> None:
        """The adversarial case: a decisive requirement waved through as harmless."""
        result = evaluate(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="CLINICAL",
                    missing_information="HER2 receptor status",
                )
            ),
            self.CLINICAL,
        )
        assert result.assessment.unknowns[0].materiality is Materiality.MATERIAL
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_an_administrative_unknown_may_stay_minor(self) -> None:
        """The clarified rule survives: not every unknown caps the result."""
        eligibility = NormalizedEligibility(
            criteria=(
                criterion(1, "HER2-positive breast cancer confirmed by IHC"),
                criterion(2, "Willing to attend scheduled follow-up visits"),
            )
        )
        result = evaluate(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="MATCH",
                    criterion_kind="CLINICAL",
                    patient_fact_ids=["fact_000000000001"],
                ),
                criterion_payload(
                    criterion_id=criterion_id(2),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="ADMINISTRATIVE",
                    missing_information="availability for visits",
                ),
            ),
            eligibility,
        )
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE

    def test_a_clinical_conflict_marked_minor_is_escalated(self) -> None:
        result = evaluate(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="CONFLICT",
                    materiality="MINOR",
                    criterion_kind="CLINICAL",
                    explanation="patient is HER2-negative",
                )
            ),
            self.CLINICAL,
        )
        assert (
            result.assessment.classification is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )

    def test_an_escalated_unknown_still_raises_a_gap(self) -> None:
        result = evaluate(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="CLINICAL",
                    missing_information="HER2 receptor status",
                    suggested_question="Do you know your HER2 status?",
                )
            ),
            self.CLINICAL,
        )
        assert result.gap_candidates, "the orchestrator must still be told to consider asking"

    def test_a_match_is_unaffected_by_the_escalation(self) -> None:
        """Escalation touches unresolved criteria only, never a satisfied one."""
        result = evaluate(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="MATCH",
                    materiality="MINOR",
                    criterion_kind="CLINICAL",
                    patient_fact_ids=["fact_000000000001"],
                )
            ),
            self.CLINICAL,
        )
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE
