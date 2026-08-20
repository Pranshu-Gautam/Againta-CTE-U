"""Semantic eligibility evaluation for one inspected trial.

The expensive half of the hybrid. Deterministic screening has already settled
whatever arithmetic can settle; this reads the free text that arithmetic cannot
-- disease stage, biomarkers, treatment history -- against the patient evidence
relevant to *this* trial.

Four things keep it subordinate and safe:

**It never runs when the answer is already known.** A deterministic hard failure
short-circuits the whole call. No model is invoked, the avoided call is counted,
and the candidate stays rejected. That is the bypass invariant, enforced at the
top of :meth:`EligibilityEvaluator.evaluate` rather than trusted to a caller.

**The model judges criteria; code decides the verdict.** The model returns one
outcome per criterion. The overall classification comes from
:func:`classify`, a pure function of those outcomes and the deterministic
result. Keeping the label out of the model's hands is what makes the policy
inspectable and stops it drifting between runs.

**Only supplied evidence may be cited.** Fact IDs are checked against the
projection that was sent. A fabricated or unsupplied ID rejects the entire
response -- no partial assessment is ever built.

**Materiality decides what uncertainty costs.** A material unknown caps the
result at possibly-eligible; a minor one does not. Without that distinction,
every real trial would be capped forever, and "unknown is not pass" would
collapse into "nothing is ever a match".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum

from pydantic import Field, ValidationError

from app.agent.model import ModelOutputError, ModelResult, StructuredModel
from app.agent.prompts.evaluator import (
    ASSESSMENT_SCHEMA_NAME,
    EVALUATOR_INSTRUCTIONS,
    build_assessment_schema,
)
from app.domain import concepts
from app.domain.common import ConfidenceLevel, FrozenDomainModel, Impact, NonEmptyStr
from app.domain.eligibility import (
    CriterionOutcome,
    CriterionType,
    DeterministicScreeningResult,
    EligibilityAssessment,
    EligibilityClassification,
    EligibilityCriterion,
    EligibilityEvidence,
    Materiality,
    NormalizedEligibility,
    ReasoningType,
    ScreeningOutcome,
)
from app.domain.patient import FactSource, PatientFact, PatientProfile

MAX_ATTEMPTS = 3

DETERMINISTIC_ONLY_CONCEPTS = frozenset(
    {concepts.TRAVEL_COUNTRIES, concepts.HOME_CITY, concepts.HOME_COUNTRY}
)
"""Concepts the deterministic screener owns outright.

Travel and address say nothing about a free-text clinical criterion, so sending
them would be a data-minimisation leak with no upside.
"""

ALWAYS_RELEVANT_CONCEPTS = frozenset({concepts.CONDITION})
"""The diagnosis is context for reading every other criterion."""

CLINICAL_CONCEPT_FAMILIES = frozenset(
    {
        "biomarker",
        "prior_treatment",
        "treatment",
        "current_treatment",
        "stage",
        "disease_extent",
        "histology",
        "grade",
        "mutation",
        "receptor",
        "performance_status",
        "ecog",
        "comorbidity",
    }
)
"""Concept families that bear on eligibility however a criterion is phrased.

Token overlap alone is not enough. Clinical writing is thick with synonyms --
`prior_treatment:tamoxifen` shares no word with "prior endocrine therapy", and
`stage` shares none with "locally advanced disease". Withholding those facts
produced false UNKNOWNs on trials the patient qualified for, which is a worse
error than sending one fact too many. Measured in Phase 6 risk probing.
"""

_TOKEN = re.compile(r"[a-z0-9]+")
_MIN_TOKEN_LENGTH = 3


# --------------------------------------------------------------------------
# Patient projection
# --------------------------------------------------------------------------


class EvaluationFact(FrozenDomainModel):
    """One patient fact as the evaluator sees it.

    Carries provenance and confirmation status, not just a value: the
    difference between "HER2 positive" and "thinks they might be HER2 positive"
    is the difference between a match and an unknown.
    """

    fact_id: NonEmptyStr
    concept: NonEmptyStr
    value: str | None
    normalized_value: str | int | float | bool | None
    source: FactSource
    certainty: ConfidenceLevel
    requires_confirmation: bool

    @classmethod
    def of(cls, fact: PatientFact) -> EvaluationFact:
        return cls(
            fact_id=fact.id,
            concept=fact.concept,
            value=fact.value,
            normalized_value=fact.normalized_value,
            source=fact.source_type,
            certainty=fact.certainty,
            requires_confirmation=fact.requires_confirmation,
        )

    def render(self) -> str:
        value = "unknown" if self.value is None else self.value
        notes = [self.source.value, self.certainty.value]
        if self.requires_confirmation:
            notes.append("unconfirmed")
        return f"- {self.fact_id} [{self.concept}] {value} <{', '.join(notes)}>"


class EligibilityProjection(FrozenDomainModel):
    """The patient evidence relevant to one trial, and nothing else."""

    facts: tuple[EvaluationFact, ...] = ()
    withheld_count: int = Field(default=0, ge=0)
    """Active facts judged irrelevant to this trial. Reported, not hidden."""

    @property
    def fact_ids(self) -> frozenset[str]:
        return frozenset(fact.fact_id for fact in self.facts)

    @classmethod
    def for_trial(
        cls, profile: PatientProfile, eligibility: NormalizedEligibility
    ) -> EligibilityProjection:
        """Select the facts this trial's criteria could plausibly turn on.

        Relevance is decided by token overlap between a fact and the criteria
        text -- deterministic, cheap, and inspectable. The bias is towards
        including: dropping a fact the model needed would manufacture a false
        unknown, which is a worse error than sending one fact too many.
        """
        vocabulary = _criteria_tokens(eligibility)
        selected: list[EvaluationFact] = []
        withheld = 0

        for fact in profile.active_facts():
            if fact.concept in DETERMINISTIC_ONLY_CONCEPTS:
                continue
            if (
                fact.concept in ALWAYS_RELEVANT_CONCEPTS
                or _is_clinical(fact.concept)
                or _is_relevant(fact, vocabulary)
            ):
                selected.append(EvaluationFact.of(fact))
            else:
                withheld += 1

        return cls(facts=tuple(selected), withheld_count=withheld)


def _criteria_tokens(eligibility: NormalizedEligibility) -> frozenset[str]:
    text = " ".join(criterion.original_text for criterion in eligibility.criteria)
    return frozenset(
        token for token in _TOKEN.findall(text.lower()) if len(token) >= _MIN_TOKEN_LENGTH
    )


def _is_clinical(concept: str) -> bool:
    """Whether a concept belongs to a family that eligibility criteria turn on."""
    family = concept.split(":", 1)[0].strip().lower()
    return family in CLINICAL_CONCEPT_FAMILIES


def _is_relevant(fact: PatientFact, vocabulary: frozenset[str]) -> bool:
    """Match on the specific end of the concept, plus the value's own words.

    ``prior_treatment:chemotherapy`` matches on "chemotherapy", not on "prior"
    or "treatment" -- those appear in almost every criterion and would make
    everything relevant.
    """
    leaf = fact.concept.rsplit(":", 1)[-1]
    candidates = set(_TOKEN.findall(leaf.lower()))
    for raw in (fact.value, fact.normalized_value):
        if isinstance(raw, str):
            candidates.update(_TOKEN.findall(raw.lower()))
    return any(token in vocabulary for token in candidates if len(token) >= _MIN_TOKEN_LENGTH)


# --------------------------------------------------------------------------
# Gap candidates
# --------------------------------------------------------------------------


class KnowledgeGapCandidate(FrozenDomainModel):
    """A material unknown, packaged for the orchestrator to weigh up.

    Deliberately not a :class:`KnowledgeGap`: it has no identifier and no
    status. Whether this becomes a real gap, gets merged with the same question
    raised by three other trials, and is ever put to the patient is the
    orchestrator's call.
    """

    concept: NonEmptyStr
    reason: NonEmptyStr
    related_trial_id: str
    related_criterion_id: str | None = None
    impact: Impact = Impact.HIGH
    candidate_question: str | None = None


# --------------------------------------------------------------------------
# Classification policy
# --------------------------------------------------------------------------


def classify(
    screening: DeterministicScreeningResult | None,
    evidence: Iterable[EligibilityEvidence],
) -> EligibilityClassification:
    """Derive the overall label. Pure, ordered, and testable.

    The model never returns this. Each rule below is a line someone can argue
    with, which is the point.
    """
    items = tuple(evidence)

    # 1. Arithmetic wins. A hard failure is not open to semantic revision.
    if screening is not None and screening.overall is ScreeningOutcome.FAIL:
        return EligibilityClassification.LIKELY_NOT_ELIGIBLE

    # 2. A criterion the patient demonstrably fails settles it.
    if any(item.outcome is CriterionOutcome.CONFLICT and item.is_material for item in items):
        return EligibilityClassification.LIKELY_NOT_ELIGIBLE

    # 3. A decisive open question keeps the answer honest.
    if any(item.outcome is CriterionOutcome.UNKNOWN and item.is_material for item in items):
        return EligibilityClassification.POSSIBLY_ELIGIBLE

    # 4. A hard constraint we could not verify is itself a material unknown.
    if screening is not None and screening.overall is ScreeningOutcome.UNKNOWN:
        return EligibilityClassification.POSSIBLY_ELIGIBLE

    # 5. Even a minor contradiction is a contradiction.
    if any(item.outcome is CriterionOutcome.CONFLICT for item in items):
        return EligibilityClassification.POSSIBLY_ELIGIBLE

    # 6. Everything material is satisfied. Minor unknowns do not cap this --
    #    if they did, no real trial would ever reach the top tier.
    return EligibilityClassification.LIKELY_ELIGIBLE


def _overall_confidence(evidence: tuple[EligibilityEvidence, ...]) -> ConfidenceLevel:
    if any(item.confidence is ConfidenceLevel.LOW for item in evidence):
        return ConfidenceLevel.LOW
    if any(item.confidence is ConfidenceLevel.MEDIUM for item in evidence):
        return ConfidenceLevel.MEDIUM
    return ConfidenceLevel.HIGH


# --------------------------------------------------------------------------
# Result
# --------------------------------------------------------------------------


class EvaluationResult(FrozenDomainModel):
    """An assessment, the gaps it raised, and what producing it cost."""

    assessment: EligibilityAssessment
    gap_candidates: tuple[KnowledgeGapCandidate, ...] = ()
    model_calls: int = Field(default=0, ge=0)
    avoided_model_calls: int = Field(default=0, ge=0)
    attempts: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def bypassed_model(self) -> bool:
        return self.model_calls == 0


# --------------------------------------------------------------------------
# Evaluator
# --------------------------------------------------------------------------


class EligibilityEvaluator:
    """Reads one trial's criteria against one patient's relevant evidence."""

    def __init__(self, model: StructuredModel, *, max_attempts: int = MAX_ATTEMPTS) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._model = model
        self._max_attempts = max_attempts

    @property
    def model_version(self) -> str:
        return self._model.config.version_tag

    async def evaluate(
        self,
        *,
        nct_id: str,
        eligibility: NormalizedEligibility,
        screening: DeterministicScreeningResult,
        profile: PatientProfile,
    ) -> EvaluationResult:
        """Assess a candidate, skipping the model when the answer is settled."""
        if not screening.requires_semantic_evaluation:
            return self._bypass(nct_id, screening, profile)

        projection = EligibilityProjection.for_trial(profile, eligibility)
        criteria = _semantic_criteria(eligibility)

        if not criteria:
            # Nothing to read. Deterministic screening is the whole answer.
            return self._deterministic_only(nct_id, screening, profile, projection)

        assessments, usage, attempts = await self._ask(criteria, projection, eligibility)
        evidence = _to_evidence(assessments, criteria)

        assessment = EligibilityAssessment(
            classification=classify(screening, evidence),
            hard_failures=screening.hard_failures,
            supporting_evidence=tuple(
                item for item in evidence if item.outcome is CriterionOutcome.MATCH
            ),
            conflicting_evidence=tuple(
                item for item in evidence if item.outcome is CriterionOutcome.CONFLICT
            ),
            unknowns=tuple(item for item in evidence if item.outcome is CriterionOutcome.UNKNOWN),
            rationale=_rationale(evidence, screening),
            confidence=_overall_confidence(evidence),
            nct_id=nct_id,
            evaluated_against_profile_version=profile.profile_version,
            evaluator_model_config_version=self.model_version,
        )

        return EvaluationResult(
            assessment=assessment,
            gap_candidates=_gap_candidates(evidence, criteria, nct_id),
            model_calls=1,
            attempts=attempts,
            input_tokens=usage[0],
            output_tokens=usage[1],
        )

    # -- short circuits ----------------------------------------------------

    def _bypass(
        self,
        nct_id: str,
        screening: DeterministicScreeningResult,
        profile: PatientProfile,
    ) -> EvaluationResult:
        """A hard failure settles the candidate. No model call happens."""
        failures = screening.hard_failures
        reason = failures[0].explanation if failures else "Screening ruled this trial out."

        assessment = EligibilityAssessment(
            classification=EligibilityClassification.LIKELY_NOT_ELIGIBLE,
            hard_failures=failures,
            rationale=reason,
            confidence=ConfidenceLevel.HIGH,
            nct_id=nct_id,
            evaluated_against_profile_version=profile.profile_version,
            evaluator_model_config_version=self.model_version,
        )
        return EvaluationResult(
            assessment=assessment, model_calls=0, avoided_model_calls=1, attempts=0
        )

    def _deterministic_only(
        self,
        nct_id: str,
        screening: DeterministicScreeningResult,
        profile: PatientProfile,
        projection: EligibilityProjection,
    ) -> EvaluationResult:
        """The trial states no free-text criteria, so there is nothing to read."""
        assessment = EligibilityAssessment(
            classification=classify(screening, ()),
            hard_failures=screening.hard_failures,
            rationale=(
                "This trial lists no free-text eligibility criteria, so only the "
                "structured checks could be applied."
            ),
            confidence=ConfidenceLevel.MEDIUM,
            nct_id=nct_id,
            evaluated_against_profile_version=profile.profile_version,
            evaluator_model_config_version=self.model_version,
        )
        return EvaluationResult(
            assessment=assessment, model_calls=0, avoided_model_calls=1, attempts=0
        )

    # -- model interaction -------------------------------------------------

    async def _ask(
        self,
        criteria: tuple[EligibilityCriterion, ...],
        projection: EligibilityProjection,
        eligibility: NormalizedEligibility,
    ) -> tuple[dict[str, _Assessed], tuple[int, int], int]:
        schema = build_assessment_schema()
        base_input = _render_input(criteria, projection, eligibility)
        correction: str | None = None

        for attempt in range(1, self._max_attempts + 1):
            input_text = base_input if correction is None else f"{base_input}\n\n{correction}"
            result = await self._model.complete(
                instructions=EVALUATOR_INSTRUCTIONS,
                input_text=input_text,
                schema_name=ASSESSMENT_SCHEMA_NAME,
                schema=schema,
            )
            try:
                assessed = _validate(result, criteria, projection)
            except ModelOutputError as exc:
                if attempt == self._max_attempts:
                    raise
                correction = (
                    "CORRECTION REQUIRED\n"
                    f"Your previous response was rejected: {exc.message}. "
                    "Assess every criterion exactly once using the ids given, and "
                    "cite only the patient fact ids supplied above."
                )
                continue

            usage = (result.usage.input_tokens, result.usage.output_tokens)
            return assessed, usage, attempt

        raise ModelOutputError("the model could not assess this trial")  # pragma: no cover


# --------------------------------------------------------------------------
# Rendering, validation, evidence
# --------------------------------------------------------------------------


class CriterionKind(StrEnum):
    """What a criterion is about. Objective, unlike how much it matters.

    Asking a model to classify *kind* is a far more reliable request than
    asking it to weigh *impact*, and materiality can then be derived from it
    deterministically -- see :func:`_effective_materiality`.
    """

    CLINICAL = "CLINICAL"
    ADMINISTRATIVE = "ADMINISTRATIVE"


def _effective_materiality(
    outcome: CriterionOutcome, kind: CriterionKind, claimed: Materiality
) -> Materiality:
    """Override a MINOR claim on an unresolved clinical requirement.

    Materiality decides whether an unresolved criterion caps the result, so a
    model that marks a decisive clinical requirement MINOR would produce
    LIKELY_ELIGIBLE on a trial whose central question is unanswered. Risk
    probing in Phase 6 confirmed that hole was reachable.

    The rule that closes it: if we could not establish something *clinical* the
    trial requires, that is material to eligibility by construction, whatever
    the model judged. Administrative criteria keep the model's judgement, so
    minor unknowns still do not cap a strong case.
    """
    if kind is CriterionKind.CLINICAL and outcome in {
        CriterionOutcome.UNKNOWN,
        CriterionOutcome.CONFLICT,
    }:
        return Materiality.MATERIAL
    return claimed


class _Assessed(FrozenDomainModel):
    """One validated criterion assessment straight off the model."""

    criterion_id: str
    outcome: CriterionOutcome
    materiality: Materiality
    criterion_kind: CriterionKind = CriterionKind.CLINICAL
    """Defaults to CLINICAL: an unclassified criterion is treated as decisive."""

    patient_fact_ids: tuple[str, ...] = ()
    confidence: ConfidenceLevel
    explanation: NonEmptyStr
    missing_information: str | None = None
    suggested_question: str | None = None


def _semantic_criteria(
    eligibility: NormalizedEligibility,
) -> tuple[EligibilityCriterion, ...]:
    return eligibility.criteria


def _render_input(
    criteria: tuple[EligibilityCriterion, ...],
    projection: EligibilityProjection,
    eligibility: NormalizedEligibility,
) -> str:
    facts = (
        "\n".join(fact.render() for fact in projection.facts)
        if projection.facts
        else "(no relevant patient information recorded)"
    )
    criteria_lines = "\n".join(
        f"- {criterion.id} [{criterion.criterion_type}] {criterion.original_text}"
        for criterion in criteria
    )
    return (
        f"PATIENT EVIDENCE\n{facts}\n\n"
        f"TRIAL CRITERIA\n{criteria_lines}\n\n"
        f"Assess all {len(criteria)} criteria."
    )


def _validate(
    result: ModelResult,
    criteria: tuple[EligibilityCriterion, ...],
    projection: EligibilityProjection,
) -> dict[str, _Assessed]:
    """Shape, completeness, and evidence provenance. All or nothing."""
    raw = result.payload.get("criterion_assessments")
    if not isinstance(raw, list):
        raise ModelOutputError("the response did not contain criterion assessments")

    expected = {criterion.id for criterion in criteria}
    allowed_facts = projection.fact_ids
    assessed: dict[str, _Assessed] = {}

    for entry in raw:
        try:
            item = _Assessed.model_validate(entry)
        except ValidationError as exc:
            raise ModelOutputError(
                "a criterion assessment had the wrong shape", detail=str(exc.errors()[:1])
            ) from exc

        if item.criterion_id not in expected:
            raise ModelOutputError(
                "the response assessed a criterion that was not supplied",
                detail=item.criterion_id,
            )
        if item.criterion_id in assessed:
            raise ModelOutputError(
                "the response assessed the same criterion twice", detail=item.criterion_id
            )

        invented = set(item.patient_fact_ids) - allowed_facts
        if invented:
            raise ModelOutputError(
                "the response cited patient facts that were not supplied",
                detail=", ".join(sorted(invented)),
            )

        if item.outcome is CriterionOutcome.UNKNOWN and not item.missing_information:
            raise ModelOutputError(
                "an UNKNOWN criterion did not say what is missing",
                detail=item.criterion_id,
            )

        assessed[item.criterion_id] = item

    missing = expected - assessed.keys()
    if missing:
        raise ModelOutputError(
            "the response left criteria unassessed",
            detail=", ".join(sorted(missing)[:5]),
        )
    return assessed


def _to_evidence(
    assessed: dict[str, _Assessed], criteria: tuple[EligibilityCriterion, ...]
) -> tuple[EligibilityEvidence, ...]:
    evidence: list[EligibilityEvidence] = []
    for criterion in criteria:
        item = assessed[criterion.id]
        evidence.append(
            EligibilityEvidence(
                criterion_id=criterion.id,
                criterion_type=criterion.criterion_type,
                trial_evidence=criterion.original_text,
                patient_fact_ids=item.patient_fact_ids,
                outcome=item.outcome,
                reasoning_type=ReasoningType.SEMANTIC,
                confidence=item.confidence,
                materiality=_effective_materiality(
                    item.outcome, item.criterion_kind, item.materiality
                ),
                explanation=item.explanation,
                missing_information=item.missing_information,
                suggested_question=item.suggested_question,
            )
        )
    return tuple(evidence)


def _rationale(
    evidence: tuple[EligibilityEvidence, ...], screening: DeterministicScreeningResult
) -> str:
    """One deterministic sentence. No second model call to summarise the first."""
    matches = sum(1 for item in evidence if item.outcome is CriterionOutcome.MATCH)
    conflicts = [item for item in evidence if item.outcome is CriterionOutcome.CONFLICT]
    unknowns = [item for item in evidence if item.outcome is CriterionOutcome.UNKNOWN]

    if conflicts:
        return (
            f"{conflicts[0].explanation} "
            f"({matches} of {len(evidence)} criteria matched.)"
        )
    material = [item for item in unknowns if item.is_material]
    if material:
        missing = ", ".join(
            dict.fromkeys(item.missing_information or "further detail" for item in material[:2])
        )
        return (
            f"{matches} of {len(evidence)} criteria matched. "
            f"Confirmation still needed: {missing}."
        )
    if screening.overall is ScreeningOutcome.UNKNOWN:
        return (
            f"{matches} of {len(evidence)} criteria matched, but a structured "
            "eligibility check could not be confirmed from the registry record."
        )
    return f"All {len(evidence)} criteria that could be checked are consistent with your situation."


def _gap_candidates(
    evidence: tuple[EligibilityEvidence, ...],
    criteria: tuple[EligibilityCriterion, ...],
    nct_id: str,
) -> tuple[KnowledgeGapCandidate, ...]:
    """Package material unknowns for the orchestrator. No decision is made here."""
    by_id = {criterion.id: criterion for criterion in criteria}
    candidates: list[KnowledgeGapCandidate] = []

    for item in evidence:
        if item.outcome is not CriterionOutcome.UNKNOWN or not item.is_material:
            continue
        criterion = by_id.get(item.criterion_id or "")
        side = (
            "an inclusion requirement"
            if criterion is not None and criterion.criterion_type is CriterionType.INCLUSION
            else "an eligibility criterion"
        )
        candidates.append(
            KnowledgeGapCandidate(
                concept=item.missing_information or "unspecified",
                reason=f"Needed to decide {side} for {nct_id}.",
                related_trial_id=nct_id,
                related_criterion_id=item.criterion_id,
                impact=Impact.HIGH,
                candidate_question=item.suggested_question,
            )
        )
    return tuple(candidates)


__all__ = [
    "EligibilityEvaluator",
    "EligibilityProjection",
    "EvaluationFact",
    "EvaluationResult",
    "KnowledgeGapCandidate",
    "classify",
]
