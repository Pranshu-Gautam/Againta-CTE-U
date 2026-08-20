"""Eligibility: cleaned criteria, deterministic checks, and semantic evidence.

This module holds the load-bearing safety types of the whole system. Two ideas
are encoded structurally rather than left to convention:

1. **Unknown is not pass.** ``UNKNOWN`` is an explicit enum member, distinct
   from ``PASS``, from ``FAIL``, from ``NOT_APPLICABLE``, and from ``None``
   (never evaluated). No code path can turn an absence into a pass by
   accident, because there is no falsy value to slip through.

2. **A hard failure cannot be overridden.** ``DeterministicScreeningResult``
   computes its overall verdict from its checks rather than storing it, and an
   ``EligibilityAssessment`` carrying hard failures is rejected at validation
   unless it is classified ``LIKELY_NOT_ELIGIBLE``.

This module imports nothing from ``trial`` -- the dependency runs the other
way, so screening findings snapshot what they found rather than holding
references into a mutable candidate.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, computed_field, model_validator

from app.domain.common import (
    ConfidenceLevel,
    CriterionId,
    FactId,
    FrozenDomainModel,
    NonEmptyStr,
    strip_computed_fields,
)

# --------------------------------------------------------------------------
# Cleaned registry eligibility
# --------------------------------------------------------------------------


class CriterionType(StrEnum):
    INCLUSION = "INCLUSION"
    EXCLUSION = "EXCLUSION"
    UNCLASSIFIED = "UNCLASSIFIED"
    """Ambiguous structure. Left whole and honest rather than split wrongly."""


class ExtractionMethod(StrEnum):
    """How a criterion's type was determined -- part of the data-cleaning audit."""

    STRUCTURED = "STRUCTURED"
    DETERMINISTIC_PARSE = "DETERMINISTIC_PARSE"
    MODEL_CLASSIFIED = "MODEL_CLASSIFIED"


class TrialSex(StrEnum):
    """Registry ``eligibilityModule.sex``."""

    ALL = "ALL"
    FEMALE = "FEMALE"
    MALE = "MALE"


class EligibilityField(StrEnum):
    """A structured eligibility field, named in domain terms.

    Used to report which values the registry supplied but we could not read.
    Deliberately not registry field paths: screening must be able to ask "was
    the maximum age unreadable?" without importing the adapter's vocabulary.
    """

    MINIMUM_AGE = "MINIMUM_AGE"
    MAXIMUM_AGE = "MAXIMUM_AGE"
    SEX = "SEX"
    HEALTHY_VOLUNTEERS = "HEALTHY_VOLUNTEERS"


class EligibilityCriterion(FrozenDomainModel):
    """One criterion carved out of the free-text blob.

    ``original_text`` is preserved regardless of how the type was decided, so a
    misclassification never destroys the source.
    """

    id: CriterionId
    original_text: NonEmptyStr
    criterion_type: CriterionType
    extraction_method: ExtractionMethod
    confidence: ConfidenceLevel


class NormalizedEligibility(FrozenDomainModel):
    """A trial's eligibility section after cleaning.

    ``None`` on the structured fields means the registry did not state a bound.
    That is unknown, and it is deliberately not represented as ``0`` or ``999``
    -- a sentinel age would silently pass every screening check.
    """

    minimum_age_years: float | None = Field(default=None, ge=0)
    maximum_age_years: float | None = Field(default=None, ge=0)
    sex: TrialSex | None = None
    """``None`` means the registry did not state a sex restriction.

    Deliberately not defaulted to ``ALL``. ``ALL`` means "no restriction", which
    passes every patient -- so defaulting an absent value to it would convert an
    unknown into a pass at the exact point this system is supposed to refuse to.
    """

    healthy_volunteers: bool | None = None
    criteria: tuple[EligibilityCriterion, ...] = ()
    original_text: str = ""
    """The raw ``eligibilityCriteria`` blob, kept verbatim."""

    unreadable_fields: tuple[EligibilityField, ...] = ()
    """Fields the registry supplied but we could not parse.

    The difference between "the trial states no maximum age" and "the trial
    states a maximum age we could not read" is invisible in the values -- both
    are ``None`` -- and it changes the screening verdict from NOT_APPLICABLE to
    UNKNOWN. Without this, an unreadable bound would silently pass.
    """

    def is_unreadable(self, field: EligibilityField) -> bool:
        return field in self.unreadable_fields

    @model_validator(mode="after")
    def _age_bounds_ordered(self) -> NormalizedEligibility:
        if (
            self.minimum_age_years is not None
            and self.maximum_age_years is not None
            and self.minimum_age_years > self.maximum_age_years
        ):
            raise ValueError("minimum_age_years cannot exceed maximum_age_years")
        return self

    @property
    def inclusion_criteria(self) -> tuple[EligibilityCriterion, ...]:
        return tuple(c for c in self.criteria if c.criterion_type is CriterionType.INCLUSION)

    @property
    def exclusion_criteria(self) -> tuple[EligibilityCriterion, ...]:
        return tuple(c for c in self.criteria if c.criterion_type is CriterionType.EXCLUSION)

    @property
    def unclassified_criteria(self) -> tuple[EligibilityCriterion, ...]:
        return tuple(c for c in self.criteria if c.criterion_type is CriterionType.UNCLASSIFIED)


# --------------------------------------------------------------------------
# Deterministic screening
# --------------------------------------------------------------------------


class ConstraintType(StrEnum):
    AGE = "AGE"
    SEX = "SEX"
    HEALTHY_VOLUNTEERS = "HEALTHY_VOLUNTEERS"
    RECRUITMENT_STATUS = "RECRUITMENT_STATUS"
    GEOGRAPHY = "GEOGRAPHY"


CLINICAL_CONSTRAINTS: frozenset[ConstraintType] = frozenset(
    {ConstraintType.AGE, ConstraintType.SEX, ConstraintType.HEALTHY_VOLUNTEERS}
)
"""Constraints about the patient's medical fit.

``RECRUITMENT_STATUS`` and ``GEOGRAPHY`` are deliberately outside this set:
they can both eliminate a trial, but neither says anything about the patient.
"""


class ConstraintOutcome(StrEnum):
    """Result of one deterministic check.

    ``UNKNOWN`` means we could not decide -- the patient did not say, or the
    registry did not state it. ``NOT_APPLICABLE`` means there was nothing to
    check. Collapsing either into ``PASS`` is the single most dangerous
    shortcut available in this system.
    """

    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ScreeningOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class ConstraintResult(FrozenDomainModel):
    """One verifiable check, with both sides of the comparison recorded.

    Keeping ``patient_value`` and ``trial_requirement`` as displayed strings is
    what lets the UI explain a rejection in one line without re-deriving it.
    """

    type: ConstraintType
    patient_value: str | None = None
    trial_requirement: str | None = None
    result: ConstraintOutcome
    evidence_source: NonEmptyStr
    """Where the trial side came from, e.g. ``registry:eligibilityModule.maximumAge``."""

    patient_fact_ids: tuple[FactId, ...] = ()
    """Which patient facts fed this check. Empty when the patient side is unknown."""

    explanation: NonEmptyStr

    @model_validator(mode="after")
    def _unknown_has_no_patient_evidence_claim(self) -> ConstraintResult:
        if self.result is ConstraintOutcome.UNKNOWN and self.patient_value is not None:
            raise ValueError(
                "an UNKNOWN check cannot claim a patient_value: "
                "if the value were known, the check would resolve"
            )
        return self

    @property
    def is_hard_failure(self) -> bool:
        return self.result is ConstraintOutcome.FAIL


class GeographyMatch(FrozenDomainModel):
    """Travel admissibility finding.

    Snapshots the location it found rather than referencing a trial location
    object, which keeps this module free of any dependency on ``trial``.
    """

    outcome: ConstraintOutcome
    nearest_city: str | None = None
    nearest_country: str | None = None
    distance_km: float | None = Field(default=None, ge=0)
    explanation: NonEmptyStr


class DeterministicScreeningResult(FrozenDomainModel):
    """The verifiable checks for one candidate.

    ``overall`` is computed, not supplied. A caller cannot hand in a set of
    checks containing a FAIL and label the whole thing PASS.
    """

    checks: tuple[ConstraintResult, ...] = ()
    geography: GeographyMatch | None = None
    screened_at_step: int = Field(ge=0)

    @model_validator(mode="before")
    @classmethod
    def _ignore_derived_input(cls, data: Any) -> Any:
        return strip_computed_fields(data, "overall", "requires_semantic_evaluation")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def overall(self) -> ScreeningOutcome:
        """FAIL if anything failed, else UNKNOWN if anything is unresolved, else PASS.

        Empty checks resolve to UNKNOWN: nothing was verified, so nothing passed.
        """
        if not self.checks:
            return ScreeningOutcome.UNKNOWN
        if any(check.result is ConstraintOutcome.FAIL for check in self.checks):
            return ScreeningOutcome.FAIL
        if any(check.result is ConstraintOutcome.UNKNOWN for check in self.checks):
            return ScreeningOutcome.UNKNOWN
        return ScreeningOutcome.PASS

    @computed_field  # type: ignore[prop-decorator]
    @property
    def requires_semantic_evaluation(self) -> bool:
        """False when a hard failure has already settled it.

        This is the bypass invariant from the specification: a conclusively
        failed candidate never reaches the eligibility evaluator, and the
        avoided call is counted as saved work.
        """
        return self.overall is not ScreeningOutcome.FAIL

    @property
    def hard_failures(self) -> tuple[ConstraintResult, ...]:
        return tuple(check for check in self.checks if check.is_hard_failure)

    @property
    def clinical_failures(self) -> tuple[ConstraintResult, ...]:
        """Failures about the patient's medical fit for the trial."""
        return tuple(
            check for check in self.hard_failures if check.type in CLINICAL_CONSTRAINTS
        )

    @property
    def non_clinical_failures(self) -> tuple[ConstraintResult, ...]:
        """Failures about logistics or trial state, not about the patient.

        Kept separable because the two mean very different things to a patient.
        "This trial is recruiting in countries you cannot reach" is not a
        statement about their illness, and the interface must not phrase it as
        though it were.
        """
        return tuple(
            check for check in self.hard_failures if check.type not in CLINICAL_CONSTRAINTS
        )

    @property
    def unknown_checks(self) -> tuple[ConstraintResult, ...]:
        return tuple(
            check for check in self.checks if check.result is ConstraintOutcome.UNKNOWN
        )

    @property
    def screened_constraint_types(self) -> tuple[ConstraintType, ...]:
        """Which constraints were actually evaluated.

        A PASS over two checks is not a PASS over five. Callers can see the
        coverage rather than assuming it.
        """
        seen: list[ConstraintType] = []
        for check in self.checks:
            if check.type not in seen:
                seen.append(check.type)
        return tuple(seen)


# --------------------------------------------------------------------------
# Semantic assessment
# --------------------------------------------------------------------------


class CriterionOutcome(StrEnum):
    """Result of reading one free-text criterion against the patient."""

    MATCH = "MATCH"
    CONFLICT = "CONFLICT"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ReasoningType(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    SEMANTIC = "SEMANTIC"


class Materiality(StrEnum):
    """Whether an unresolved criterion actually changes the answer.

    The distinction that keeps "unknown is not pass" from collapsing into
    "nothing is ever likely eligible". A trial requiring HER2-positive disease
    from a patient whose HER2 status is unrecorded is MATERIAL -- it decides
    eligibility. A criterion about willingness to attend follow-up visits is
    MINOR: unresolved, but not what stands between this patient and the trial.

    MATERIAL is the default everywhere, because treating a decisive unknown as
    incidental is the more dangerous error.
    """

    MATERIAL = "MATERIAL"
    MINOR = "MINOR"


class EligibilityClassification(StrEnum):
    """Candidate-match labels. Not eligibility rulings.

    The study team decides eligibility. These three say how promising a
    candidate looks given what we know and what we do not.
    """

    LIKELY_ELIGIBLE = "LIKELY_ELIGIBLE"
    POSSIBLY_ELIGIBLE = "POSSIBLY_ELIGIBLE"
    LIKELY_NOT_ELIGIBLE = "LIKELY_NOT_ELIGIBLE"


class CriterionAssessment(FrozenDomainModel):
    """The evaluator's reading of one criterion."""

    criterion_id: CriterionId
    outcome: CriterionOutcome
    patient_fact_ids: tuple[FactId, ...] = ()
    explanation: NonEmptyStr
    confidence: ConfidenceLevel


class EligibilityEvidence(FrozenDomainModel):
    """One traceable reason a candidate looks the way it does.

    Carries the patient fact IDs it used, which is what makes selective
    invalidation possible when one of those facts is later corrected.
    """

    criterion_id: CriterionId | None = None
    criterion_type: CriterionType
    trial_evidence: NonEmptyStr
    patient_fact_ids: tuple[FactId, ...] = ()
    outcome: CriterionOutcome
    reasoning_type: ReasoningType
    confidence: ConfidenceLevel
    materiality: Materiality = Materiality.MATERIAL
    """Defaults to MATERIAL: an unassessed importance is treated as decisive."""

    explanation: NonEmptyStr
    missing_information: str | None = None
    suggested_question: str | None = None
    """A question that would resolve this, if one is worth asking.

    A suggestion only. Whether to actually ask the patient is the
    orchestrator's decision, made across all candidates at once."""

    @model_validator(mode="after")
    def _evidence_invariants(self) -> EligibilityEvidence:
        if self.reasoning_type is ReasoningType.SEMANTIC and self.criterion_id is None:
            raise ValueError("semantic evidence must reference the criterion it read")

        if self.outcome is CriterionOutcome.UNKNOWN and not self.missing_information:
            raise ValueError(
                "UNKNOWN evidence must name what is missing: "
                "an unexplained unknown is indistinguishable from an oversight"
            )
        return self

    @property
    def is_unknown(self) -> bool:
        return self.outcome is CriterionOutcome.UNKNOWN

    @property
    def is_material(self) -> bool:
        return self.materiality is Materiality.MATERIAL

    @property
    def blocks_likely_eligible(self) -> bool:
        """A material unknown or conflict is what keeps a candidate off the top tier."""
        return self.is_material and self.outcome in {
            CriterionOutcome.UNKNOWN,
            CriterionOutcome.CONFLICT,
        }


class EligibilityAssessment(FrozenDomainModel):
    """What we concluded about one candidate, and against which patient state.

    ``evaluated_against_profile_version`` is the hook for staleness: when the
    profile moves past this version, this assessment may no longer hold.
    """

    classification: EligibilityClassification
    hard_failures: tuple[ConstraintResult, ...] = ()
    supporting_evidence: tuple[EligibilityEvidence, ...] = ()
    conflicting_evidence: tuple[EligibilityEvidence, ...] = ()
    unknowns: tuple[EligibilityEvidence, ...] = ()
    rationale: NonEmptyStr
    confidence: ConfidenceLevel
    nct_id: str = ""
    """Which trial this concerns, so the assessment is self-describing."""

    evaluated_against_profile_version: int = Field(ge=0)
    evaluator_model_config_version: NonEmptyStr
    """Which evaluator configuration produced this, so results stay comparable
    across model changes."""

    @model_validator(mode="after")
    def _classification_invariants(self) -> EligibilityAssessment:
        for failure in self.hard_failures:
            if not failure.is_hard_failure:
                raise ValueError("hard_failures may only contain FAIL constraint results")

        if self.hard_failures and self.classification is not (
            EligibilityClassification.LIKELY_NOT_ELIGIBLE
        ):
            raise ValueError(
                "a deterministic hard failure cannot be overridden by semantic reasoning: "
                "classification must be LIKELY_NOT_ELIGIBLE"
            )

        for evidence in self.supporting_evidence:
            if evidence.outcome is not CriterionOutcome.MATCH:
                raise ValueError("supporting_evidence may only contain MATCH evidence")
        for evidence in self.conflicting_evidence:
            if evidence.outcome is not CriterionOutcome.CONFLICT:
                raise ValueError("conflicting_evidence may only contain CONFLICT evidence")
        for evidence in self.unknowns:
            if evidence.outcome is not CriterionOutcome.UNKNOWN:
                raise ValueError("unknowns may only contain UNKNOWN evidence")

        blocking = [
            evidence
            for evidence in (*self.unknowns, *self.conflicting_evidence)
            if evidence.blocks_likely_eligible
        ]
        if blocking and self.classification is EligibilityClassification.LIKELY_ELIGIBLE:
            raise ValueError(
                "a material unknown or conflict cannot support LIKELY_ELIGIBLE: "
                "absence of evidence is not evidence of eligibility"
            )
        return self

    @property
    def has_hard_failure(self) -> bool:
        return bool(self.hard_failures)

    @property
    def material_unknowns(self) -> tuple[EligibilityEvidence, ...]:
        return tuple(evidence for evidence in self.unknowns if evidence.is_material)

    @property
    def material_conflicts(self) -> tuple[EligibilityEvidence, ...]:
        return tuple(evidence for evidence in self.conflicting_evidence if evidence.is_material)

    def depends_on(self, fact_ids: frozenset[str] | set[str]) -> bool:
        """Whether any of these facts is one this conclusion rests on.

        The finer half of invalidation: a profile version bump says *something*
        changed, this says whether it was something that mattered here.
        """
        return bool(self.cited_patient_fact_ids & frozenset(fact_ids))

    @property
    def all_evidence(self) -> tuple[EligibilityEvidence, ...]:
        return (*self.supporting_evidence, *self.conflicting_evidence, *self.unknowns)

    @property
    def cited_patient_fact_ids(self) -> frozenset[str]:
        """Every patient fact this conclusion depends on.

        The dependency set that assessment invalidation reads in Phase 5.
        """
        cited: set[str] = set()
        for evidence in self.all_evidence:
            cited.update(evidence.patient_fact_ids)
        for failure in self.hard_failures:
            cited.update(failure.patient_fact_ids)
        return frozenset(cited)
