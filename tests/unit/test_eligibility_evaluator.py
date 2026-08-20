"""Semantic evaluation: subordinate to arithmetic, honest about what it does not know."""

from __future__ import annotations

import pytest
from app.agent.model import ModelOutputError
from app.domain import concepts
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintType,
    CriterionOutcome,
    CriterionType,
    EligibilityClassification,
    EligibilityCriterion,
    ExtractionMethod,
    Materiality,
    NormalizedEligibility,
    ScreeningOutcome,
)
from app.domain.patient import FactSource, PatientProfile
from app.eligibility.evaluator import (
    EligibilityEvaluator,
    EligibilityProjection,
    classify,
)

from tests.fixtures.builders import criterion_id, make_constraint, make_fact, make_screening
from tests.fixtures.model_support import (
    ScriptedModel,
    assessment_payload,
    criterion_payload,
)
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.unit

HER2_CRITERION = EligibilityCriterion(
    id=criterion_id(1),
    original_text="Histologically confirmed HER2-positive breast cancer",
    criterion_type=CriterionType.INCLUSION,
    extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
    confidence=ConfidenceLevel.HIGH,
)
CHEMO_CRITERION = EligibilityCriterion(
    id=criterion_id(2),
    original_text="Completed at least one prior line of chemotherapy",
    criterion_type=CriterionType.INCLUSION,
    extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
    confidence=ConfidenceLevel.HIGH,
)
CONSENT_CRITERION = EligibilityCriterion(
    id=criterion_id(3),
    original_text="Willing and able to attend scheduled follow-up visits",
    criterion_type=CriterionType.INCLUSION,
    extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
    confidence=ConfidenceLevel.HIGH,
)


def eligibility(*criteria: EligibilityCriterion) -> NormalizedEligibility:
    return NormalizedEligibility(
        minimum_age_years=18.0,
        maximum_age_years=75.0,
        criteria=criteria or (HER2_CRITERION,),
        original_text="Inclusion Criteria: ...",
    )


def passing_screening():  # type: ignore[no-untyped-def]
    return make_screening(
        make_constraint(result=ConstraintOutcome.PASS),
        make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.PASS),
    )


def failing_screening():  # type: ignore[no-untyped-def]
    return make_screening(
        make_constraint(result=ConstraintOutcome.FAIL, explanation="Age 80 exceeds the maximum")
    )


def profile_with(*facts):  # type: ignore[no-untyped-def]
    profile = PatientProfile()
    for fact in facts:
        profile.add_fact(fact)
    return profile


def her2_positive_profile():  # type: ignore[no-untyped-def]
    return profile_with(
        make_fact(
            n=1,
            concept="biomarker:her2",
            value="positive",
            normalized_value="positive",
            source_type=FactSource.PATIENT_EXPLICIT,
            evidence_text="My HER2 test was positive",
        )
    )


def evaluate(  # type: ignore[no-untyped-def]
    model: ScriptedModel, *, screening=None, profile=None, elig=None
):
    return run_async(
        EligibilityEvaluator(model).evaluate(
            nct_id="NCT04512345",
            eligibility=elig or eligibility(),
            screening=screening or passing_screening(),
            profile=profile or her2_positive_profile(),
        )
    )


# --------------------------------------------------------------------------
# 11. Hard-failure bypass
# --------------------------------------------------------------------------


class TestHardFailureBypass:
    def test_a_hard_failure_makes_zero_model_calls(self) -> None:
        """The single most important test in this module."""
        model = ScriptedModel()  # nothing scripted: any call is an assertion failure
        result = evaluate(model, screening=failing_screening())

        assert model.call_count == 0
        assert result.model_calls == 0
        assert result.avoided_model_calls == 1
        assert result.bypassed_model

    def test_a_bypassed_candidate_is_likely_not_eligible(self) -> None:
        result = evaluate(ScriptedModel(), screening=failing_screening())
        assert (
            result.assessment.classification is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )

    def test_the_deterministic_reason_is_carried_through(self) -> None:
        result = evaluate(ScriptedModel(), screening=failing_screening())
        assert "Age 80 exceeds the maximum" in result.assessment.rationale
        assert result.assessment.hard_failures

    def test_semantic_reasoning_cannot_override_a_hard_failure(self) -> None:
        """Even a perfect criterion match cannot rescue a failed candidate."""
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        result = evaluate(model, screening=failing_screening())

        assert model.call_count == 0
        assert (
            result.assessment.classification is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )

    def test_a_trial_with_no_criteria_also_skips_the_model(self) -> None:
        model = ScriptedModel()
        result = evaluate(model, elig=NormalizedEligibility(criteria=()))
        assert model.call_count == 0
        assert result.avoided_model_calls == 1


# --------------------------------------------------------------------------
# 1, 2. Match and conflict
# --------------------------------------------------------------------------


class TestCriterionOutcomes:
    def test_a_clear_match_is_likely_eligible(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="MATCH",
                    patient_fact_ids=["fact_000000000001"],
                )
            )
        )
        result = evaluate(model)

        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE
        assert len(result.assessment.supporting_evidence) == 1
        assert result.model_calls == 1

    def test_a_material_conflict_is_likely_not_eligible(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="CONFLICT",
                    patient_fact_ids=["fact_000000000001"],
                    explanation="Patient is HER2-negative; this trial requires HER2-positive",
                )
            )
        )
        result = evaluate(model)

        assert (
            result.assessment.classification is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )
        assert len(result.assessment.conflicting_evidence) == 1

    def test_the_conflict_explanation_reaches_the_rationale(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="CONFLICT",
                    explanation="Patient is HER2-negative",
                )
            )
        )
        assert "HER2-negative" in evaluate(model).assessment.rationale

    def test_evidence_preserves_the_original_criterion_text(self) -> None:
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        evidence = evaluate(model).assessment.supporting_evidence[0]
        assert evidence.trial_evidence == HER2_CRITERION.original_text
        assert evidence.criterion_id == criterion_id(1)


# --------------------------------------------------------------------------
# 3, 4, 8. Unknowns
# --------------------------------------------------------------------------


class TestUnknowns:
    def test_a_material_unknown_caps_at_possibly_eligible(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MATERIAL",
                    missing_information="HER2 receptor status",
                )
            )
        )
        result = evaluate(model, profile=PatientProfile())

        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE
        assert len(result.assessment.unknowns) == 1

    def test_an_unknown_never_becomes_a_match(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    missing_information="HER2 receptor status",
                )
            )
        )
        result = evaluate(model, profile=PatientProfile())
        assert result.assessment.supporting_evidence == ()

    def test_an_unknown_must_say_what_is_missing(self) -> None:
        bad = assessment_payload(
            criterion_payload(
                criterion_id=criterion_id(1), outcome="UNKNOWN", missing_information=None
            )
        )
        with pytest.raises(ModelOutputError, match="what is missing"):
            evaluate(ScriptedModel(bad, bad, bad))

    def test_an_uncertain_fact_supports_unknown_not_match(self) -> None:
        """The patient thinks they are HER2 positive. That is not established."""
        profile = profile_with(
            make_fact(
                n=1,
                concept="biomarker:her2",
                value="positive",
                normalized_value="positive",
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
                evidence_text="I think I'm HER2 positive but I'm not sure",
            )
        )
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    patient_fact_ids=["fact_000000000001"],
                    missing_information="confirmed HER2 receptor status",
                )
            )
        )
        result = evaluate(model, profile=profile)

        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE
        assert result.assessment.unknowns[0].patient_fact_ids == ("fact_000000000001",)

    def test_the_projection_flags_a_fact_as_unconfirmed(self) -> None:
        """The model can only treat uncertainty correctly if it is told."""
        profile = profile_with(
            make_fact(
                n=1,
                concept="biomarker:her2",
                value="positive",
                normalized_value="positive",
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
            )
        )
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    missing_information="confirmed HER2 status",
                )
            )
        )
        evaluate(model, profile=profile)
        assert "unconfirmed" in model.last_input


# --------------------------------------------------------------------------
# 7. Materiality
# --------------------------------------------------------------------------


class TestMateriality:
    def test_a_minor_unknown_does_not_cap_a_strong_case(self) -> None:
        """The clarified rule: otherwise no real trial would ever be likely eligible."""
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="MATCH",
                    patient_fact_ids=["fact_000000000001"],
                ),
                criterion_payload(
                    criterion_id=criterion_id(3),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="ADMINISTRATIVE",
                    missing_information="willingness to attend follow-up visits",
                ),
            )
        )
        result = evaluate(model, elig=eligibility(HER2_CRITERION, CONSENT_CRITERION))

        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE
        assert len(result.assessment.unknowns) == 1, "the unknown is still recorded"

    def test_one_material_unknown_among_minor_ones_still_caps(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MATERIAL",
                    missing_information="HER2 status",
                ),
                criterion_payload(
                    criterion_id=criterion_id(3),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="ADMINISTRATIVE",
                    missing_information="visit availability",
                ),
            )
        )
        result = evaluate(model, elig=eligibility(HER2_CRITERION, CONSENT_CRITERION))
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_materiality_defaults_to_material_when_unstated(self) -> None:
        """The dangerous error is treating a decisive unknown as incidental."""
        from app.domain.eligibility import EligibilityEvidence, ReasoningType

        evidence = EligibilityEvidence(
            criterion_id=criterion_id(1),
            criterion_type=CriterionType.INCLUSION,
            trial_evidence="x",
            outcome=CriterionOutcome.UNKNOWN,
            reasoning_type=ReasoningType.SEMANTIC,
            confidence=ConfidenceLevel.LOW,
            explanation="unclear",
            missing_information="something",
        )
        assert evidence.materiality is Materiality.MATERIAL


class TestClassificationPolicy:
    """The policy is a pure function, so each rule is directly testable."""

    def test_a_deterministic_failure_dominates_everything(self) -> None:
        assert (
            classify(failing_screening(), ())
            is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )

    def test_an_unverified_hard_constraint_caps_at_possibly(self) -> None:
        """Unstated trial sex means we could not check it. That is not a pass."""
        unknown_screening = make_screening(
            make_constraint(result=ConstraintOutcome.UNKNOWN, patient_value=None)
        )
        assert unknown_screening.overall is ScreeningOutcome.UNKNOWN
        assert classify(unknown_screening, ()) is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_all_clear_is_likely_eligible(self) -> None:
        assert classify(passing_screening(), ()) is EligibilityClassification.LIKELY_ELIGIBLE


# --------------------------------------------------------------------------
# 9, 10. Evidence provenance
# --------------------------------------------------------------------------


class TestEvidenceProvenance:
    def test_citing_an_unsupplied_fact_is_rejected(self) -> None:
        bad = assessment_payload(
            criterion_payload(
                criterion_id=criterion_id(1), patient_fact_ids=["fact_0000000000ff"]
            )
        )
        with pytest.raises(ModelOutputError, match="not supplied"):
            evaluate(ScriptedModel(bad, bad, bad))

    def test_a_fabricated_citation_rejects_the_whole_response(self) -> None:
        """Atomicity: no partial assessment is built from a partly-invented answer."""
        bad = assessment_payload(
            criterion_payload(
                criterion_id=criterion_id(1),
                patient_fact_ids=["fact_000000000001"],
            ),
            criterion_payload(
                criterion_id=criterion_id(2),
                patient_fact_ids=["fact_deadbeefdead"],
            ),
        )
        with pytest.raises(ModelOutputError, match="not supplied"):
            evaluate(
                ScriptedModel(bad, bad, bad),
                elig=eligibility(HER2_CRITERION, CHEMO_CRITERION),
            )

    def test_assessing_an_unsupplied_criterion_is_rejected(self) -> None:
        bad = assessment_payload(criterion_payload(criterion_id=criterion_id(99)))
        with pytest.raises(ModelOutputError, match="was not supplied"):
            evaluate(ScriptedModel(bad, bad, bad))

    def test_leaving_a_criterion_unassessed_is_rejected(self) -> None:
        bad = assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        with pytest.raises(ModelOutputError, match="unassessed"):
            evaluate(
                ScriptedModel(bad, bad, bad), elig=eligibility(HER2_CRITERION, CHEMO_CRITERION)
            )

    def test_assessing_the_same_criterion_twice_is_rejected(self) -> None:
        bad = assessment_payload(
            criterion_payload(criterion_id=criterion_id(1)),
            criterion_payload(criterion_id=criterion_id(1)),
        )
        with pytest.raises(ModelOutputError, match="same criterion twice"):
            evaluate(ScriptedModel(bad, bad, bad))


# --------------------------------------------------------------------------
# 12. Dependencies
# --------------------------------------------------------------------------


class TestDependencyRecording:
    def test_the_assessment_records_the_facts_it_used(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1), patient_fact_ids=["fact_000000000001"]
                )
            )
        )
        assessment = evaluate(model).assessment
        assert assessment.cited_patient_fact_ids == frozenset({"fact_000000000001"})

    def test_the_assessment_records_the_profile_version(self) -> None:
        profile = her2_positive_profile()
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        assessment = evaluate(model, profile=profile).assessment
        assert assessment.evaluated_against_profile_version == profile.profile_version

    def test_the_assessment_records_the_evaluator_and_trial(self) -> None:
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        assessment = evaluate(model).assessment
        assert assessment.evaluator_model_config_version == "test-model/medium"
        assert assessment.nct_id == "NCT04512345"

    def test_depends_on_answers_the_dependency_question(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1), patient_fact_ids=["fact_000000000001"]
                )
            )
        )
        assessment = evaluate(model).assessment
        assert assessment.depends_on({"fact_000000000001"})
        assert not assessment.depends_on({"fact_000000000009"})


# --------------------------------------------------------------------------
# 16. Gap candidates
# --------------------------------------------------------------------------


class TestGapCandidates:
    def test_a_material_unknown_produces_a_gap_candidate(self) -> None:
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    missing_information="HER2 receptor status",
                    suggested_question="Do you know whether your cancer is HER2-positive?",
                )
            )
        )
        result = evaluate(model, profile=PatientProfile())

        assert len(result.gap_candidates) == 1
        gap = result.gap_candidates[0]
        assert gap.concept == "HER2 receptor status"
        assert gap.related_trial_id == "NCT04512345"
        assert gap.related_criterion_id == criterion_id(1)
        assert gap.candidate_question is not None

    def test_a_minor_administrative_unknown_produces_no_gap(self) -> None:
        """Not everything unresolved is worth a patient's attention."""
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="ADMINISTRATIVE",
                    missing_information="visit availability",
                )
            )
        )
        assert evaluate(model, profile=PatientProfile()).gap_candidates == ()

    def test_a_clinical_unknown_raises_a_gap_even_if_called_minor(self) -> None:
        """Escalation feeds the gap machinery, not just the classification."""
        model = ScriptedModel(
            assessment_payload(
                criterion_payload(
                    criterion_id=criterion_id(1),
                    outcome="UNKNOWN",
                    materiality="MINOR",
                    criterion_kind="CLINICAL",
                    missing_information="HER2 receptor status",
                )
            )
        )
        assert evaluate(model, profile=PatientProfile()).gap_candidates

    def test_a_match_produces_no_gap(self) -> None:
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        assert evaluate(model).gap_candidates == ()

    def test_the_evaluator_does_not_decide_whether_to_ask(self) -> None:
        """It produces candidates. The orchestrator weighs them across trials."""
        from app.eligibility.evaluator import KnowledgeGapCandidate

        assert not hasattr(KnowledgeGapCandidate, "should_ask")
        assert "status" not in KnowledgeGapCandidate.model_fields


# --------------------------------------------------------------------------
# 15. Malformed output
# --------------------------------------------------------------------------


class TestMalformedOutput:
    def test_a_missing_assessments_key_fails_safely(self) -> None:
        with pytest.raises(ModelOutputError, match="did not contain"):
            evaluate(ScriptedModel({"summary": "x"}, {"summary": "x"}, {"summary": "x"}))

    def test_a_malformed_entry_fails_safely(self) -> None:
        bad = {"criterion_assessments": [{"criterion_id": criterion_id(1)}], "summary": "x"}
        with pytest.raises(ModelOutputError, match="wrong shape"):
            evaluate(ScriptedModel(bad, bad, bad))

    def test_an_invalid_response_is_retried_then_accepted(self) -> None:
        bad = assessment_payload(
            criterion_payload(criterion_id=criterion_id(1), patient_fact_ids=["fact_00000000dead"])
        )
        good = assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        model = ScriptedModel(bad, good)

        result = evaluate(model)
        assert result.attempts == 2
        assert "CORRECTION REQUIRED" in model.last_input

    def test_retries_are_bounded(self) -> None:
        bad = assessment_payload(criterion_payload(criterion_id=criterion_id(99)))
        model = ScriptedModel(bad, bad, bad)
        with pytest.raises(ModelOutputError):
            evaluate(model)
        assert model.call_count == 3

    def test_an_invalid_attempt_budget_is_refused(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            EligibilityEvaluator(ScriptedModel(), max_attempts=0)


# --------------------------------------------------------------------------
# 8. Patient projection / data minimisation
# --------------------------------------------------------------------------


class TestPatientProjection:
    def test_a_relevant_fact_is_included(self) -> None:
        projection = EligibilityProjection.for_trial(
            her2_positive_profile(), eligibility(HER2_CRITERION)
        )
        assert projection.fact_ids == {"fact_000000000001"}

    def test_an_irrelevant_non_clinical_fact_is_withheld(self) -> None:
        profile = profile_with(
            make_fact(
                n=1,
                concept="occupation",
                value="teacher",
                normalized_value="teacher",
                source_type=FactSource.PATIENT_EXPLICIT,
            )
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(HER2_CRITERION))
        assert projection.facts == ()
        assert projection.withheld_count == 1

    def test_a_clinical_fact_is_included_even_without_word_overlap(self) -> None:
        """A different biomarker may still be what an exclusion criterion turns on."""
        profile = profile_with(
            make_fact(
                n=1,
                concept="biomarker:brca",
                value="negative",
                normalized_value="negative",
                source_type=FactSource.PATIENT_EXPLICIT,
            )
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(HER2_CRITERION))
        assert projection.fact_ids == {"fact_000000000001"}

    def test_the_diagnosis_is_always_included_as_context(self) -> None:
        profile = profile_with(
            make_fact(
                n=1,
                concept=concepts.CONDITION,
                value="breast cancer",
                normalized_value="breast cancer",
                source_type=FactSource.PATIENT_EXPLICIT,
            )
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(CONSENT_CRITERION))
        assert projection.fact_ids == {"fact_000000000001"}

    def test_travel_and_address_never_reach_the_evaluator(self) -> None:
        """Deterministic screening owns geography; sending it would leak for nothing."""
        profile = profile_with(
            make_fact(
                n=1,
                concept=concepts.TRAVEL_COUNTRIES,
                value="Denmark",
                normalized_value="Denmark",
                source_type=FactSource.PATIENT_EXPLICIT,
            ),
            make_fact(
                n=2,
                concept=concepts.HOME_CITY,
                value="Copenhagen",
                normalized_value="Copenhagen",
                source_type=FactSource.PATIENT_EXPLICIT,
            ),
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(HER2_CRITERION))
        assert projection.facts == ()

    def test_relevance_matches_on_the_specific_end_of_a_concept(self) -> None:
        """`prior_treatment:chemotherapy` matches "chemotherapy", not "prior"."""
        profile = profile_with(
            make_fact(
                n=1,
                concept="prior_treatment:chemotherapy",
                value="completed",
                normalized_value="completed",
                source_type=FactSource.PATIENT_EXPLICIT,
            )
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(CHEMO_CRITERION))
        assert projection.fact_ids == {"fact_000000000001"}

    def test_superseded_facts_are_never_projected(self) -> None:
        profile = her2_positive_profile()
        profile.supersede_fact(
            "fact_000000000001",
            make_fact(
                n=2,
                concept="biomarker:her2",
                value="negative",
                normalized_value="negative",
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id="fact_000000000001",
                evidence_text="Actually it was negative",
            ),
        )
        projection = EligibilityProjection.for_trial(profile, eligibility(HER2_CRITERION))
        assert projection.fact_ids == {"fact_000000000002"}

    def test_the_model_input_carries_no_trial_metadata_beyond_criteria(self) -> None:
        model = ScriptedModel(
            assessment_payload(criterion_payload(criterion_id=criterion_id(1)))
        )
        evaluate(model)
        rendered = model.last_input.lower()
        for leaked in ("budget", "search", "nct0", "orchestrat"):
            assert leaked not in rendered
