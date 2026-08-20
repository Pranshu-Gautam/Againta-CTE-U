"""Builders for synthetic domain objects.

Every value here is invented. No real patient data appears in this repository.

IDs are deterministic (``fact_000000000001``) rather than random, so a failing
assertion names something a human can find rather than a fresh UUID.
"""

from __future__ import annotations

from app.domain.common import ConfidenceLevel, Impact
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintResult,
    ConstraintType,
    CriterionOutcome,
    CriterionType,
    DeterministicScreeningResult,
    EligibilityCriterion,
    EligibilityEvidence,
    ExtractionMethod,
    ReasoningType,
)
from app.domain.patient import FactSource, KnowledgeGap, PatientFact
from app.domain.trial import (
    RecruitmentStatus,
    SearchParameters,
    SearchRecord,
    SearchStatus,
    TrialPhase,
    TrialSummary,
)

# --------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------


def fact_id(n: int = 1) -> str:
    return f"fact_{n:012x}"


def conflict_id(n: int = 1) -> str:
    return f"conflict_{n:012x}"


def gap_id(n: int = 1) -> str:
    return f"gap_{n:012x}"


def criterion_id(n: int = 1) -> str:
    return f"criterion_{n:012x}"


def search_id(n: int = 1) -> str:
    return f"search_{n:012x}"


def turn_id(n: int = 1) -> str:
    return f"turn_{n:012x}"


def nct_id(n: int = 1) -> str:
    return f"NCT{n:08d}"


# --------------------------------------------------------------------------
# Patient
# --------------------------------------------------------------------------


def make_fact(
    *,
    n: int = 1,
    concept: str = "age",
    value: str | None = "60",
    normalized_value: str | int | float | bool | None = 60,
    source_type: FactSource = FactSource.MODEL_NORMALIZATION,
    certainty: ConfidenceLevel = ConfidenceLevel.HIGH,
    evidence_text: str = "I am a 60 year old woman",
    requires_confirmation: bool = False,
    supersedes_fact_id: str | None = None,
    inference_reason: str | None = None,
    step: int = 0,
    turn: int = 1,
) -> PatientFact:
    return PatientFact(
        id=fact_id(n),
        concept=concept,
        value=value,
        normalized_value=normalized_value,
        source_type=source_type,
        certainty=certainty,
        evidence_text=evidence_text,
        requires_confirmation=requires_confirmation,
        source_message_id=turn_id(turn),
        supersedes_fact_id=supersedes_fact_id,
        inference_reason=inference_reason,
        created_at_step=step,
    )


def make_uncertain_fact(n: int = 1, **overrides: object) -> PatientFact:
    """"I think I'm HER2 positive, but I'm not sure." """
    defaults: dict[str, object] = {
        "concept": "biomarker:her2",
        "value": "positive",
        "normalized_value": "positive",
        "source_type": FactSource.PATIENT_UNCERTAIN,
        "certainty": ConfidenceLevel.LOW,
        "evidence_text": "I think I'm HER2 positive, but I'm not sure",
        "requires_confirmation": True,
    }
    return make_fact(n=n, **{**defaults, **overrides})  # type: ignore[arg-type]


def make_entailed_fact(n: int = 1, **overrides: object) -> PatientFact:
    """"The cancer spread to my liver." -> metastatic disease, still the patient's claim.

    A restatement in clinical vocabulary, not a new conclusion, so it keeps
    explicit provenance with the patient's own words as evidence.
    """
    defaults: dict[str, object] = {
        "concept": "disease_extent",
        "value": "metastatic",
        "normalized_value": "metastatic",
        "source_type": FactSource.PATIENT_EXPLICIT,
        "certainty": ConfidenceLevel.HIGH,
        "evidence_text": "The cancer spread to my liver",
    }
    return make_fact(n=n, **{**defaults, **overrides})  # type: ignore[arg-type]


def make_inferred_fact(n: int = 1, **overrides: object) -> PatientFact:
    """A formal Stage IV label the patient never gave -- a derived conclusion."""
    defaults: dict[str, object] = {
        "concept": "stage",
        "value": "IV",
        "normalized_value": "IV",
        "source_type": FactSource.MODEL_INFERENCE,
        "certainty": ConfidenceLevel.MEDIUM,
        "evidence_text": "The cancer spread to my liver",
        "requires_confirmation": True,
        "inference_reason": "metastatic spread usually corresponds to stage IV, "
        "but the patient did not state a stage",
    }
    return make_fact(n=n, **{**defaults, **overrides})  # type: ignore[arg-type]


def make_unknown_fact(n: int = 1, **overrides: object) -> PatientFact:
    """"I don't know my cancer stage." -> asked, answered, still unknown."""
    defaults: dict[str, object] = {
        "concept": "stage",
        "value": None,
        "normalized_value": None,
        "source_type": FactSource.PATIENT_UNKNOWN,
        "certainty": ConfidenceLevel.HIGH,
        "evidence_text": "I don't know my cancer stage",
        "requires_confirmation": True,
    }
    return make_fact(n=n, **{**defaults, **overrides})  # type: ignore[arg-type]


def make_gap(
    *,
    n: int = 1,
    concept: str = "biomarker:her2",
    reason: str = "required by three otherwise promising trials",
    impact: Impact = Impact.HIGH,
    related_trial_ids: tuple[str, ...] = (),
    asked_before: bool = False,
    step: int = 0,
) -> KnowledgeGap:
    return KnowledgeGap(
        id=gap_id(n),
        concept=concept,
        reason=reason,
        impact=impact,
        related_trial_ids=related_trial_ids,
        asked_before=asked_before,
        created_at_step=step,
    )


# --------------------------------------------------------------------------
# Trials
# --------------------------------------------------------------------------


def make_summary(
    *,
    n: int = 1,
    title: str = "A Study of Something in Breast Cancer",
    status: RecruitmentStatus = RecruitmentStatus.RECRUITING,
    phase: TrialPhase = TrialPhase.PHASE2,
    conditions: tuple[str, ...] = ("Breast Cancer",),
) -> TrialSummary:
    return TrialSummary(
        nct_id=nct_id(n),
        title=title,
        status=status,
        phase=phase,
        conditions=conditions,
    )


def make_search_params(
    *,
    condition_terms: tuple[str, ...] = ("breast cancer",),
    location: str | None = "denmark",
    additional_terms: tuple[str, ...] = (),
) -> SearchParameters:
    return SearchParameters.normalized(
        condition_terms=condition_terms,
        location=location,
        additional_terms=additional_terms,
    )


def make_search_record(
    *,
    n: int = 1,
    returned: tuple[str, ...] = (),
    novel: tuple[str, ...] | None = None,
    duplicates: tuple[str, ...] = (),
    result_count: int | None = None,
    status: SearchStatus | None = None,
    step: int = 1,
    params: SearchParameters | None = None,
) -> SearchRecord:
    novel_ids = tuple(t for t in returned if t not in duplicates) if novel is None else novel
    resolved_status = status or (SearchStatus.SUCCEEDED if returned else SearchStatus.EMPTY)
    return SearchRecord(
        id=search_id(n),
        search_intent="Find recruiting breast-cancer trials within Denmark",
        normalized_parameters=params or make_search_params(),
        result_count=result_count if result_count is not None else len(returned),
        returned_trial_ids=returned,
        novel_trial_ids=novel_ids,
        duplicate_trial_ids=duplicates,
        executed_at_step=step,
        status=resolved_status,
        result_summary=f"{len(returned)} studies returned",
    )


# --------------------------------------------------------------------------
# Eligibility
# --------------------------------------------------------------------------


def make_criterion(
    *,
    n: int = 1,
    text: str = "Histologically confirmed HER2-positive breast cancer",
    criterion_type: CriterionType = CriterionType.INCLUSION,
    extraction_method: ExtractionMethod = ExtractionMethod.DETERMINISTIC_PARSE,
    confidence: ConfidenceLevel = ConfidenceLevel.HIGH,
) -> EligibilityCriterion:
    return EligibilityCriterion(
        id=criterion_id(n),
        original_text=text,
        criterion_type=criterion_type,
        extraction_method=extraction_method,
        confidence=confidence,
    )


def make_constraint(
    *,
    constraint_type: ConstraintType = ConstraintType.AGE,
    result: ConstraintOutcome = ConstraintOutcome.PASS,
    patient_value: str | None = "60",
    trial_requirement: str | None = "18-75 years",
    patient_fact_ids: tuple[str, ...] = (),
    explanation: str = "Patient age is inside the trial range",
) -> ConstraintResult:
    return ConstraintResult(
        type=constraint_type,
        patient_value=None if result is ConstraintOutcome.UNKNOWN else patient_value,
        trial_requirement=trial_requirement,
        result=result,
        evidence_source="registry:eligibilityModule",
        patient_fact_ids=patient_fact_ids,
        explanation=explanation,
    )


def make_screening(
    *checks: ConstraintResult, step: int = 2
) -> DeterministicScreeningResult:
    return DeterministicScreeningResult(checks=checks, screened_at_step=step)


def make_evidence(
    *,
    n: int = 1,
    outcome: CriterionOutcome = CriterionOutcome.MATCH,
    criterion_type: CriterionType = CriterionType.INCLUSION,
    reasoning_type: ReasoningType = ReasoningType.SEMANTIC,
    patient_fact_ids: tuple[str, ...] = (),
    missing_information: str | None = None,
    trial_evidence: str = "Histologically confirmed HER2-positive breast cancer",
    explanation: str = "Patient reports HER2-positive disease",
) -> EligibilityEvidence:
    if outcome is CriterionOutcome.UNKNOWN and missing_information is None:
        missing_information = "HER2 status not established"
    return EligibilityEvidence(
        criterion_id=criterion_id(n),
        criterion_type=criterion_type,
        trial_evidence=trial_evidence,
        patient_fact_ids=patient_fact_ids,
        outcome=outcome,
        reasoning_type=reasoning_type,
        confidence=ConfidenceLevel.MEDIUM,
        explanation=explanation,
        missing_information=missing_information,
    )
