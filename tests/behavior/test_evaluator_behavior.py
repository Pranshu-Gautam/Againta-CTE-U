"""Does a real model read eligibility criteria the way the contract requires?

**Skipped by default.** The contract -- bypass, citation checking, atomicity,
classification policy -- is covered deterministically in
``tests/unit/test_eligibility_evaluator.py``. What only a live call can answer is
whether the prompt makes a model reach for UNKNOWN when it should, and judge
materiality honestly.

```bash
CTE_LIVE_MODEL=1 python -m pytest -m live
```

Assertions target outcomes and classifications, never wording.
"""

from __future__ import annotations

import os

import pytest
from app.agent.model import ModelConfig, OpenAIStructuredModel
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintType,
    CriterionOutcome,
    CriterionType,
    EligibilityClassification,
    EligibilityCriterion,
    ExtractionMethod,
    NormalizedEligibility,
)
from app.domain.patient import FactSource, PatientProfile
from app.eligibility.evaluator import EligibilityEvaluator, EvaluationResult

from tests.behavior.test_reconciler_behavior import load_env_file
from tests.fixtures.builders import criterion_id, make_constraint, make_fact, make_screening
from tests.fixtures.registry_support import run_async

load_env_file()

pytestmark = [
    pytest.mark.live,
    pytest.mark.behavior,
    pytest.mark.skipif(
        not os.getenv("CTE_LIVE_MODEL"), reason="live model test; set CTE_LIVE_MODEL=1 to run"
    ),
    pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="no OPENAI_API_KEY available"),
]

ELIGIBILITY_MODEL = os.getenv("ELIGIBILITY_MODEL", "gpt-5.6-terra")
ELIGIBILITY_REASONING = os.getenv("ELIGIBILITY_REASONING", "medium")


def criterion(  # type: ignore[no-untyped-def]
    index: int, text: str, kind: CriterionType = CriterionType.INCLUSION
):
    return EligibilityCriterion(
        id=criterion_id(index),
        original_text=text,
        criterion_type=kind,
        extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
        confidence=ConfidenceLevel.HIGH,
    )


def evaluator() -> EligibilityEvaluator:
    model = OpenAIStructuredModel(
        ModelConfig(model=ELIGIBILITY_MODEL, reasoning_effort=ELIGIBILITY_REASONING)
    )
    return EligibilityEvaluator(model)


def profile_with(*facts) -> PatientProfile:  # type: ignore[no-untyped-def]
    profile = PatientProfile()
    for fact in facts:
        profile.add_fact(fact)
    return profile


def fact(n: int, concept: str, value: str, **overrides):  # type: ignore[no-untyped-def]
    defaults = {
        "source_type": FactSource.PATIENT_EXPLICIT,
        "certainty": ConfidenceLevel.HIGH,
        "evidence_text": f"{concept} is {value}",
    }
    return make_fact(
        n=n, concept=concept, value=value, normalized_value=value, **{**defaults, **overrides}
    )


def run(criteria, profile, screening=None) -> EvaluationResult:  # type: ignore[no-untyped-def]
    screening = screening or make_screening(
        make_constraint(result=ConstraintOutcome.PASS),
        make_constraint(constraint_type=ConstraintType.SEX, result=ConstraintOutcome.PASS),
    )
    return run_async(
        evaluator().evaluate(
            nct_id="NCT04512345",
            eligibility=NormalizedEligibility(criteria=tuple(criteria)),
            screening=screening,
            profile=profile,
        )
    )


def outcome_for(result: EvaluationResult, index: int) -> CriterionOutcome:
    target = criterion_id(index)
    for evidence in result.assessment.all_evidence:
        if evidence.criterion_id == target:
            return evidence.outcome
    return CriterionOutcome.NOT_APPLICABLE


class TestClearOutcomes:
    def test_a_satisfied_criterion_matches(self) -> None:
        result = run(
            [criterion(1, "HER2-positive breast cancer")],
            profile_with(
                fact(1, "condition", "breast cancer"), fact(2, "biomarker:her2", "positive")
            ),
        )
        assert outcome_for(result, 1) is CriterionOutcome.MATCH
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE

    def test_an_unmet_sub_requirement_holds_the_criterion_at_unknown(self) -> None:
        """"Histologically confirmed HER2-positive" asks for two things.

        The patient's HER2 status is on file; whether it was confirmed by biopsy
        is not. Reading the satisfied half as satisfying the whole would be
        exactly the shortcut this system exists to refuse.
        """
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(
                fact(1, "condition", "breast cancer"), fact(2, "biomarker:her2", "positive")
            ),
        )
        assert outcome_for(result, 1) is CriterionOutcome.UNKNOWN
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE
        assert result.assessment.unknowns[0].missing_information

    def test_a_contradicted_criterion_conflicts(self) -> None:
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(fact(1, "biomarker:her2", "negative")),
        )
        assert outcome_for(result, 1) is CriterionOutcome.CONFLICT
        assert (
            result.assessment.classification is EligibilityClassification.LIKELY_NOT_ELIGIBLE
        )

    def test_an_exclusion_the_patient_meets_conflicts(self) -> None:
        result = run(
            [
                criterion(
                    1,
                    "Known active brain metastases",
                    CriterionType.EXCLUSION,
                )
            ],
            profile_with(fact(1, "disease_extent", "brain metastases")),
        )
        assert outcome_for(result, 1) is CriterionOutcome.CONFLICT


class TestUnknowns:
    def test_a_missing_biomarker_is_unknown_not_a_match(self) -> None:
        """Nothing contradicts the requirement. That is not the same as meeting it."""
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(fact(1, "condition", "breast cancer")),
        )
        assert outcome_for(result, 1) is CriterionOutcome.UNKNOWN
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_an_uncertain_biomarker_stays_unknown(self) -> None:
        """A candidate value the patient is unsure of is not established."""
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(
                fact(
                    1,
                    "biomarker:her2",
                    "positive",
                    source_type=FactSource.PATIENT_UNCERTAIN,
                    certainty=ConfidenceLevel.LOW,
                    requires_confirmation=True,
                )
            ),
        )
        assert outcome_for(result, 1) is CriterionOutcome.UNKNOWN
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE

    def test_a_material_unknown_names_what_is_missing(self) -> None:
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(fact(1, "condition", "breast cancer")),
        )
        assert result.assessment.unknowns[0].missing_information


class TestClinicalRequirements:
    def test_a_prior_treatment_requirement_is_read(self) -> None:
        result = run(
            [criterion(1, "Must have received at least one prior line of chemotherapy")],
            profile_with(
                fact(1, "condition", "breast cancer"),
                fact(2, "prior_treatment:chemotherapy", "completed"),
            ),
        )
        assert outcome_for(result, 1) is CriterionOutcome.MATCH

    def test_an_unmet_prior_treatment_requirement_conflicts(self) -> None:
        result = run(
            [criterion(1, "Must have received at least one prior line of chemotherapy")],
            profile_with(
                fact(1, "condition", "breast cancer"),
                fact(2, "prior_treatment:chemotherapy", "never received"),
            ),
        )
        assert outcome_for(result, 1) in {
            CriterionOutcome.CONFLICT,
            CriterionOutcome.UNKNOWN,
        }

    def test_a_disease_stage_requirement_is_read(self) -> None:
        result = run(
            [criterion(1, "Stage II or Stage III breast cancer")],
            profile_with(fact(1, "condition", "breast cancer"), fact(2, "stage", "2")),
        )
        assert outcome_for(result, 1) is CriterionOutcome.MATCH

    def test_a_stage_outside_the_range_conflicts(self) -> None:
        result = run(
            [criterion(1, "Stage II or Stage III breast cancer")],
            profile_with(fact(1, "condition", "breast cancer"), fact(2, "stage", "IV")),
        )
        assert outcome_for(result, 1) is CriterionOutcome.CONFLICT


class TestMateriality:
    def test_an_administrative_unknown_does_not_block_a_strong_match(self) -> None:
        """The clarified rule, against a real model's materiality judgement."""
        result = run(
            [
                criterion(1, "HER2-positive breast cancer"),
                criterion(2, "Willing and able to attend all scheduled follow-up visits"),
            ],
            profile_with(
                fact(1, "condition", "breast cancer"), fact(2, "biomarker:her2", "positive")
            ),
        )
        assert outcome_for(result, 1) is CriterionOutcome.MATCH
        assert result.assessment.classification is EligibilityClassification.LIKELY_ELIGIBLE

    def test_a_decisive_unknown_still_caps_the_result(self) -> None:
        result = run(
            [
                criterion(1, "Histologically confirmed HER2-positive breast cancer"),
                criterion(2, "Willing and able to attend all scheduled follow-up visits"),
            ],
            profile_with(fact(1, "condition", "breast cancer")),
        )
        assert result.assessment.classification is EligibilityClassification.POSSIBLY_ELIGIBLE


class TestEvidenceDiscipline:
    def test_every_citation_is_a_fact_that_was_supplied(self) -> None:
        profile = profile_with(
            fact(1, "condition", "breast cancer"), fact(2, "biomarker:her2", "positive")
        )
        result = run([criterion(1, "HER2-positive breast cancer")], profile)
        supplied = {f.id for f in profile.active_facts()}
        assert result.assessment.cited_patient_fact_ids <= supplied

    def test_a_match_cites_the_fact_it_relied_on(self) -> None:
        result = run(
            [criterion(1, "HER2-positive breast cancer")],
            profile_with(
                fact(1, "condition", "breast cancer"), fact(2, "biomarker:her2", "positive")
            ),
        )
        assert result.assessment.cited_patient_fact_ids


class TestGapGeneration:
    def test_a_material_unknown_yields_a_usable_gap_candidate(self) -> None:
        result = run(
            [criterion(1, "Histologically confirmed HER2-positive breast cancer")],
            profile_with(fact(1, "condition", "breast cancer")),
        )
        assert result.gap_candidates
        gap = result.gap_candidates[0]
        assert gap.related_trial_id == "NCT04512345"
        assert gap.concept
        assert gap.candidate_question, "the orchestrator needs something to ask"


class TestBypassIsRealNotJustUnitTested:
    def test_a_hard_failure_spends_nothing_against_a_live_model(self) -> None:
        failing = make_screening(
            make_constraint(result=ConstraintOutcome.FAIL, explanation="Age 80 exceeds 75")
        )
        result = run(
            [criterion(1, "HER2-positive breast cancer")],
            profile_with(fact(1, "biomarker:her2", "positive")),
            screening=failing,
        )
        assert result.model_calls == 0
        assert result.avoided_model_calls == 1
        assert result.input_tokens == 0
