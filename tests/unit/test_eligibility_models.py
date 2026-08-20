"""The safety invariants: unknown is not pass, and hard failures are final."""

from __future__ import annotations

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintResult,
    ConstraintType,
    CriterionOutcome,
    CriterionType,
    DeterministicScreeningResult,
    EligibilityAssessment,
    EligibilityClassification,
    EligibilityEvidence,
    ExtractionMethod,
    NormalizedEligibility,
    ReasoningType,
    ScreeningOutcome,
    TrialSex,
)
from pydantic import ValidationError

from tests.fixtures.builders import (
    criterion_id,
    fact_id,
    make_constraint,
    make_criterion,
    make_evidence,
    make_screening,
)

pytestmark = pytest.mark.unit


class TestUnknownIsStructurallyDistinct:
    """UNKNOWN must not be confusable with PASS, FAIL, absence, or false."""

    def test_unknown_is_its_own_value(self) -> None:
        assert ConstraintOutcome.UNKNOWN != ConstraintOutcome.PASS
        assert ConstraintOutcome.UNKNOWN != ConstraintOutcome.FAIL
        assert ConstraintOutcome.UNKNOWN != ConstraintOutcome.NOT_APPLICABLE

    def test_unknown_is_not_falsy(self) -> None:
        """A truthiness check on an outcome must never silently mean 'no'."""
        assert bool(ConstraintOutcome.UNKNOWN) is True

    def test_not_applicable_is_not_unknown(self) -> None:
        """'Nothing to check' and 'we could not check' are different findings."""
        assert ConstraintOutcome.NOT_APPLICABLE is not ConstraintOutcome.UNKNOWN

    def test_unknown_check_cannot_claim_a_patient_value(self) -> None:
        with pytest.raises(ValidationError, match="cannot claim a patient_value"):
            ConstraintResult(
                type=ConstraintType.AGE,
                patient_value="60",
                trial_requirement="18-75",
                result=ConstraintOutcome.UNKNOWN,
                evidence_source="registry:eligibilityModule.minimumAge",
                explanation="contradictory",
            )

    def test_unstated_age_bounds_stay_none_not_zero(self) -> None:
        """A sentinel age would silently pass every check."""
        eligibility = NormalizedEligibility()
        assert eligibility.minimum_age_years is None
        assert eligibility.maximum_age_years is None


class TestScreeningOverallIsComputed:
    """A caller cannot hand in a FAIL and label the set PASS."""

    def test_all_pass_is_pass(self) -> None:
        screening = make_screening(
            make_constraint(result=ConstraintOutcome.PASS),
            make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.PASS),
        )
        assert screening.overall is ScreeningOutcome.PASS

    def test_any_unknown_downgrades_pass_to_unknown(self) -> None:
        screening = make_screening(
            make_constraint(result=ConstraintOutcome.PASS),
            make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.UNKNOWN),
        )
        assert screening.overall is ScreeningOutcome.UNKNOWN

    def test_any_fail_dominates_everything(self) -> None:
        screening = make_screening(
            make_constraint(result=ConstraintOutcome.PASS),
            make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.UNKNOWN),
            make_constraint(constraint_type=ConstraintType.AGE, result=ConstraintOutcome.FAIL),
        )
        assert screening.overall is ScreeningOutcome.FAIL

    def test_no_checks_is_unknown_not_pass(self) -> None:
        """Nothing was verified, so nothing passed."""
        assert make_screening().overall is ScreeningOutcome.UNKNOWN

    def test_not_applicable_only_still_passes(self) -> None:
        screening = make_screening(
            make_constraint(result=ConstraintOutcome.NOT_APPLICABLE, patient_value=None)
        )
        assert screening.overall is ScreeningOutcome.PASS

    def test_a_supplied_overall_is_discarded_not_honoured(self) -> None:
        """Derived from the checks, so no caller can make it disagree with them."""
        screening = DeterministicScreeningResult.model_validate(
            {
                "checks": [make_constraint(result=ConstraintOutcome.FAIL).model_dump()],
                "screened_at_step": 1,
                "overall": ScreeningOutcome.PASS,
            }
        )
        assert screening.overall is ScreeningOutcome.FAIL

    def test_screening_round_trips_through_json(self) -> None:
        original = make_screening(
            make_constraint(result=ConstraintOutcome.UNKNOWN, patient_value=None)
        )
        restored = DeterministicScreeningResult.model_validate_json(original.model_dump_json())
        assert restored == original
        assert restored.overall is ScreeningOutcome.UNKNOWN


class TestSemanticEvaluatorBypass:
    """A conclusive hard failure means the expensive model call never happens."""

    def test_hard_failure_skips_semantic_evaluation(self) -> None:
        screening = make_screening(make_constraint(result=ConstraintOutcome.FAIL))
        assert screening.requires_semantic_evaluation is False

    def test_unknown_still_warrants_semantic_evaluation(self) -> None:
        screening = make_screening(make_constraint(result=ConstraintOutcome.UNKNOWN))
        assert screening.requires_semantic_evaluation is True

    def test_pass_warrants_semantic_evaluation(self) -> None:
        screening = make_screening(make_constraint(result=ConstraintOutcome.PASS))
        assert screening.requires_semantic_evaluation is True

    def test_hard_failures_are_listed_separately(self) -> None:
        failing = make_constraint(result=ConstraintOutcome.FAIL, explanation="Age 60 exceeds 55")
        screening = make_screening(make_constraint(result=ConstraintOutcome.PASS), failing)
        assert screening.hard_failures == (failing,)
        assert failing.is_hard_failure


class TestEligibilityEvidence:
    def test_unknown_evidence_must_name_what_is_missing(self) -> None:
        with pytest.raises(ValidationError, match="must name what is missing"):
            EligibilityEvidence(
                criterion_id=criterion_id(1),
                criterion_type=CriterionType.INCLUSION,
                trial_evidence="Requires HER2-positive disease",
                outcome=CriterionOutcome.UNKNOWN,
                reasoning_type=ReasoningType.SEMANTIC,
                confidence=ConfidenceLevel.LOW,
                explanation="No HER2 status on file",
            )

    def test_semantic_evidence_must_cite_its_criterion(self) -> None:
        with pytest.raises(ValidationError, match="must reference the criterion"):
            EligibilityEvidence(
                criterion_id=None,
                criterion_type=CriterionType.INCLUSION,
                trial_evidence="Requires HER2-positive disease",
                outcome=CriterionOutcome.MATCH,
                reasoning_type=ReasoningType.SEMANTIC,
                confidence=ConfidenceLevel.HIGH,
                explanation="Patient reports HER2-positive",
            )

    def test_deterministic_evidence_needs_no_criterion(self) -> None:
        evidence = EligibilityEvidence(
            criterion_id=None,
            criterion_type=CriterionType.INCLUSION,
            trial_evidence="minimumAge: 18 Years",
            outcome=CriterionOutcome.MATCH,
            reasoning_type=ReasoningType.DETERMINISTIC,
            confidence=ConfidenceLevel.HIGH,
            explanation="Patient is 60",
        )
        assert evidence.criterion_id is None

    def test_evidence_carries_the_patient_facts_it_used(self) -> None:
        evidence = make_evidence(patient_fact_ids=(fact_id(1), fact_id(2)))
        assert evidence.patient_fact_ids == (fact_id(1), fact_id(2))


class TestAssessmentInvariants:
    @staticmethod
    def _assessment(**overrides: object) -> EligibilityAssessment:
        defaults: dict[str, object] = {
            "classification": EligibilityClassification.POSSIBLY_ELIGIBLE,
            "rationale": "Condition and age match; HER2 status needs confirming",
            "confidence": ConfidenceLevel.MEDIUM,
            "evaluated_against_profile_version": 3,
            "evaluator_model_config_version": "evaluator-v1",
        }
        return EligibilityAssessment(**{**defaults, **overrides})  # type: ignore[arg-type]

    def test_hard_failure_forces_likely_not_eligible(self) -> None:
        """Semantic reasoning cannot rescue a candidate arithmetic eliminated."""
        with pytest.raises(ValidationError, match="cannot be overridden by semantic reasoning"):
            self._assessment(
                classification=EligibilityClassification.LIKELY_ELIGIBLE,
                hard_failures=(make_constraint(result=ConstraintOutcome.FAIL),),
            )

    def test_hard_failure_with_correct_classification_is_accepted(self) -> None:
        assessment = self._assessment(
            classification=EligibilityClassification.LIKELY_NOT_ELIGIBLE,
            hard_failures=(make_constraint(result=ConstraintOutcome.FAIL),),
        )
        assert assessment.has_hard_failure

    def test_even_possibly_eligible_is_refused_alongside_a_hard_failure(self) -> None:
        with pytest.raises(ValidationError, match="cannot be overridden"):
            self._assessment(
                classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
                hard_failures=(make_constraint(result=ConstraintOutcome.FAIL),),
            )

    def test_hard_failures_must_actually_be_failures(self) -> None:
        with pytest.raises(ValidationError, match="only contain FAIL"):
            self._assessment(
                classification=EligibilityClassification.LIKELY_NOT_ELIGIBLE,
                hard_failures=(make_constraint(result=ConstraintOutcome.UNKNOWN),),
            )

    def test_unknowns_forbid_likely_eligible(self) -> None:
        """Absence of evidence is not evidence of eligibility."""
        with pytest.raises(ValidationError, match="absence of evidence"):
            self._assessment(
                classification=EligibilityClassification.LIKELY_ELIGIBLE,
                unknowns=(make_evidence(outcome=CriterionOutcome.UNKNOWN),),
            )

    def test_unknowns_permit_possibly_eligible(self) -> None:
        assessment = self._assessment(
            classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
            unknowns=(make_evidence(outcome=CriterionOutcome.UNKNOWN),),
        )
        assert len(assessment.unknowns) == 1

    def test_likely_eligible_is_reachable_without_unknowns(self) -> None:
        assessment = self._assessment(
            classification=EligibilityClassification.LIKELY_ELIGIBLE,
            supporting_evidence=(make_evidence(outcome=CriterionOutcome.MATCH),),
        )
        assert assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE

    @pytest.mark.parametrize(
        ("bucket", "wrong_outcome", "message"),
        [
            ("supporting_evidence", CriterionOutcome.CONFLICT, "only contain MATCH"),
            ("conflicting_evidence", CriterionOutcome.MATCH, "only contain CONFLICT"),
            ("unknowns", CriterionOutcome.MATCH, "only contain UNKNOWN"),
        ],
    )
    def test_evidence_buckets_must_match_their_outcomes(
        self, bucket: str, wrong_outcome: CriterionOutcome, message: str
    ) -> None:
        with pytest.raises(ValidationError, match=message):
            self._assessment(**{bucket: (make_evidence(outcome=wrong_outcome),)})

    def test_assessment_records_the_profile_version_it_judged(self) -> None:
        assessment = self._assessment(evaluated_against_profile_version=7)
        assert assessment.evaluated_against_profile_version == 7

    def test_cited_facts_span_evidence_and_hard_failures(self) -> None:
        """The dependency set that assessment invalidation reads later."""
        assessment = self._assessment(
            classification=EligibilityClassification.LIKELY_NOT_ELIGIBLE,
            hard_failures=(
                make_constraint(result=ConstraintOutcome.FAIL, patient_fact_ids=(fact_id(1),)),
            ),
            conflicting_evidence=(
                make_evidence(
                    outcome=CriterionOutcome.CONFLICT, patient_fact_ids=(fact_id(2), fact_id(3))
                ),
            ),
        )
        assert assessment.cited_patient_fact_ids == frozenset(
            {fact_id(1), fact_id(2), fact_id(3)}
        )


class TestNormalizedEligibility:
    def test_age_bounds_must_be_ordered(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed"):
            NormalizedEligibility(minimum_age_years=70, maximum_age_years=40)

    def test_criteria_are_partitioned_by_type(self) -> None:
        eligibility = NormalizedEligibility(
            criteria=(
                make_criterion(n=1, criterion_type=CriterionType.INCLUSION),
                make_criterion(n=2, criterion_type=CriterionType.EXCLUSION, text="Pregnancy"),
                make_criterion(
                    n=3, criterion_type=CriterionType.UNCLASSIFIED, text="See protocol section 4"
                ),
            )
        )
        assert len(eligibility.inclusion_criteria) == 1
        assert len(eligibility.exclusion_criteria) == 1
        assert len(eligibility.unclassified_criteria) == 1

    def test_unstated_sex_is_none_not_all(self) -> None:
        """ALL means "no restriction", which passes everyone.

        Defaulting an absent value to it would turn an unknown into a pass.
        """
        assert NormalizedEligibility().sex is None
        assert NormalizedEligibility(sex=TrialSex.ALL).sex is TrialSex.ALL

    def test_healthy_volunteers_unstated_is_none_not_false(self) -> None:
        assert NormalizedEligibility().healthy_volunteers is None


class TestCriterionCleaning:
    def test_original_text_survives_model_classification(self) -> None:
        text = "Patients must have adequate organ function"
        criterion = make_criterion(
            text=text,
            criterion_type=CriterionType.INCLUSION,
            extraction_method=ExtractionMethod.MODEL_CLASSIFIED,
            confidence=ConfidenceLevel.LOW,
        )
        assert criterion.original_text == text

    def test_ambiguous_structure_is_left_unclassified(self) -> None:
        criterion = make_criterion(
            criterion_type=CriterionType.UNCLASSIFIED, text="See protocol appendix B"
        )
        assert criterion.criterion_type is CriterionType.UNCLASSIFIED

    def test_empty_criterion_text_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_criterion(text="   ")
