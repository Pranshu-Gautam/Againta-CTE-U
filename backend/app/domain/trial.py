"""Trials: discovery summaries, candidate lifecycle, and search records.

Two design points carry weight here.

**The candidate lifecycle is a state machine, not a pipeline stage counter.**
Different candidates sit at different stages simultaneously, and the legal
transitions encode the hard-failure bypass directly: ``INSPECTED -> REJECTED``
is the path a candidate takes when deterministic screening settles it, skipping
``EVALUATED`` and the model call it would have cost.

**Searches are first-class state.** Recording which returned IDs were novel
versus already-seen is what makes diminishing returns visible to the agent --
28 novel, then 4, then 0 is a signal it can act on.
"""

from __future__ import annotations

from enum import StrEnum
from hashlib import sha256
from typing import Any

from pydantic import Field, computed_field, field_validator, model_validator

from app.domain.common import (
    DomainModel,
    FrozenDomainModel,
    GapId,
    NctId,
    NonEmptyStr,
    SearchId,
    strip_computed_fields,
)
from app.domain.eligibility import (
    DeterministicScreeningResult,
    EligibilityAssessment,
    EligibilityEvidence,
    NormalizedEligibility,
)

REGISTRY_URL_TEMPLATE = "https://clinicaltrials.gov/study/{nct_id}"


# --------------------------------------------------------------------------
# Registry vocabulary
# --------------------------------------------------------------------------


class RecruitmentStatus(StrEnum):
    """Registry ``overallStatus``.

    Only ``RECRUITING`` trials may reach a patient -- enforced by the runtime,
    not by hope. ``UNKNOWN`` is the registry's own value for stale records.
    """

    RECRUITING = "RECRUITING"
    NOT_YET_RECRUITING = "NOT_YET_RECRUITING"
    ENROLLING_BY_INVITATION = "ENROLLING_BY_INVITATION"
    ACTIVE_NOT_RECRUITING = "ACTIVE_NOT_RECRUITING"
    SUSPENDED = "SUSPENDED"
    TERMINATED = "TERMINATED"
    COMPLETED = "COMPLETED"
    WITHDRAWN = "WITHDRAWN"
    UNKNOWN = "UNKNOWN"


class TrialPhase(StrEnum):
    EARLY_PHASE1 = "EARLY_PHASE1"
    PHASE1 = "PHASE1"
    PHASE1_PHASE2 = "PHASE1_PHASE2"
    PHASE2 = "PHASE2"
    PHASE2_PHASE3 = "PHASE2_PHASE3"
    PHASE3 = "PHASE3"
    PHASE4 = "PHASE4"
    NA = "NA"
    """Registry ``NA`` -- trials without phases, such as device studies."""

    UNKNOWN = "UNKNOWN"


class TrialLocation(FrozenDomainModel):
    """One study site. Registry location data is uneven, so every field is optional."""

    facility: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None
    status: RecruitmentStatus | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @property
    def is_locatable(self) -> bool:
        """False when the record is too sparse to reason about geography."""
        return self.country is not None or self.city is not None

    @property
    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def label(self) -> str:
        parts = [part for part in (self.city, self.country) if part]
        return ", ".join(parts) if parts else "Location not stated"


class TrialSummary(FrozenDomainModel):
    """What discovery returns. Enough to decide what is worth reading closely.

    Deliberately does not include eligibility criteria: fetching those for every
    search hit is the brute-force behaviour this design exists to avoid.
    """

    nct_id: NctId
    title: NonEmptyStr
    status: RecruitmentStatus
    phase: TrialPhase = TrialPhase.UNKNOWN
    conditions: tuple[str, ...] = ()
    brief_summary: str | None = None
    synthetic: bool = False
    """True for a fixture record that names no real study.

    Synthetic records carry NCT-shaped identifiers because the domain requires
    them, but they must never be presented as findable: a link would 404 at
    best, and at worst send a patient to somebody else's trial."""

    @property
    def registry_url(self) -> str | None:
        """``None`` for synthetic records. There is nothing honest to link to."""
        if self.synthetic:
            return None
        return REGISTRY_URL_TEMPLATE.format(nct_id=self.nct_id)

    @property
    def is_recruiting(self) -> bool:
        return self.status is RecruitmentStatus.RECRUITING


# --------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------


class SearchParameters(FrozenDomainModel):
    """Normalized search terms.

    Normalization is what makes duplicate detection meaningful: "Breast Cancer"
    and "breast cancer " must produce the same fingerprint, or the agent can
    loop forever on cosmetically different repeats of one query.
    """

    condition_terms: tuple[str, ...]
    location: str | None = None
    additional_terms: tuple[str, ...] = ()
    recruiting_only: bool = True
    """Always true. A runtime invariant from the assignment brief, represented
    here so a search record cannot claim otherwise."""

    @model_validator(mode="before")
    @classmethod
    def _ignore_derived_input(cls, data: Any) -> Any:
        return strip_computed_fields(data, "fingerprint")

    @field_validator("recruiting_only")
    @classmethod
    def _recruiting_only_is_not_optional(cls, value: bool) -> bool:
        if not value:
            raise ValueError("recruiting-only enforcement cannot be disabled")
        return value

    @field_validator("condition_terms")
    @classmethod
    def _at_least_one_condition(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("a search needs at least one condition term")
        return value

    @classmethod
    def normalized(
        cls,
        *,
        condition_terms: tuple[str, ...] | list[str],
        location: str | None = None,
        additional_terms: tuple[str, ...] | list[str] = (),
    ) -> SearchParameters:
        """Build parameters in canonical form: trimmed, lowercased, deduped, sorted."""

        def canon(terms: tuple[str, ...] | list[str]) -> tuple[str, ...]:
            cleaned = {term.strip().lower() for term in terms if term.strip()}
            return tuple(sorted(cleaned))

        normalized_location = location.strip().lower() if location and location.strip() else None
        return cls(
            condition_terms=canon(condition_terms),
            location=normalized_location,
            additional_terms=canon(additional_terms),
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def fingerprint(self) -> str:
        """Stable identity of this query, for duplicate-action detection."""
        payload = "|".join(
            (
                ",".join(self.condition_terms),
                self.location or "",
                ",".join(self.additional_terms),
                str(self.recruiting_only),
            )
        )
        return sha256(payload.encode("utf-8")).hexdigest()[:16]


class SearchStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    EMPTY = "EMPTY"
    """Zero results. A domain outcome, not an error."""

    FAILED = "FAILED"


class SearchRecord(FrozenDomainModel):
    """One executed search, with its yield broken down by novelty."""

    id: SearchId
    search_intent: NonEmptyStr
    """A concise, inspectable rationale the agent wrote. Not chain-of-thought."""

    normalized_parameters: SearchParameters
    result_count: int = Field(ge=0)
    """Total matches the registry reported, which may exceed the page returned."""

    returned_trial_ids: tuple[NctId, ...] = ()
    novel_trial_ids: tuple[NctId, ...] = ()
    duplicate_trial_ids: tuple[NctId, ...] = ()
    executed_at_step: int = Field(ge=0)
    status: SearchStatus
    result_summary: NonEmptyStr

    @model_validator(mode="after")
    def _yield_invariants(self) -> SearchRecord:
        returned = set(self.returned_trial_ids)
        novel = set(self.novel_trial_ids)
        duplicate = set(self.duplicate_trial_ids)

        if len(returned) != len(self.returned_trial_ids):
            raise ValueError("returned_trial_ids contains duplicates")
        if novel & duplicate:
            raise ValueError("a trial cannot be both novel and a duplicate")
        if novel | duplicate != returned:
            raise ValueError("novel and duplicate IDs must partition the returned IDs")
        if self.result_count < len(returned):
            raise ValueError("result_count cannot be smaller than the number returned")

        if self.status is SearchStatus.SUCCEEDED and not returned:
            raise ValueError("a SUCCEEDED search must have returned something")
        if self.status is not SearchStatus.SUCCEEDED and returned:
            raise ValueError(f"a {self.status} search cannot have returned trials")
        if self.status is SearchStatus.FAILED and self.result_count:
            raise ValueError("a FAILED search cannot report a result count")
        return self

    @property
    def novel_count(self) -> int:
        return len(self.novel_trial_ids)

    @property
    def fingerprint(self) -> str:
        return self.normalized_parameters.fingerprint


# --------------------------------------------------------------------------
# Candidate lifecycle
# --------------------------------------------------------------------------


class CandidateLifecycle(StrEnum):
    DISCOVERED = "DISCOVERED"
    SCREENED = "SCREENED"
    """Coarse screening from summary fields: recruitment status, geography."""

    SELECTED_FOR_INSPECTION = "SELECTED_FOR_INSPECTION"
    INSPECTED = "INSPECTED"
    EVALUATED = "EVALUATED"
    SHORTLISTED = "SHORTLISTED"
    REJECTED = "REJECTED"


_LEGAL_TRANSITIONS: dict[CandidateLifecycle, frozenset[CandidateLifecycle]] = {
    CandidateLifecycle.DISCOVERED: frozenset(
        {CandidateLifecycle.SCREENED, CandidateLifecycle.REJECTED}
    ),
    CandidateLifecycle.SCREENED: frozenset(
        {CandidateLifecycle.SELECTED_FOR_INSPECTION, CandidateLifecycle.REJECTED}
    ),
    CandidateLifecycle.SELECTED_FOR_INSPECTION: frozenset(
        {CandidateLifecycle.INSPECTED, CandidateLifecycle.REJECTED}
    ),
    # INSPECTED -> REJECTED is the hard-failure bypass: deterministic screening
    # settled it, so the semantic evaluator is never called.
    CandidateLifecycle.INSPECTED: frozenset(
        {CandidateLifecycle.EVALUATED, CandidateLifecycle.REJECTED}
    ),
    CandidateLifecycle.EVALUATED: frozenset(
        {CandidateLifecycle.SHORTLISTED, CandidateLifecycle.REJECTED}
    ),
    CandidateLifecycle.SHORTLISTED: frozenset(),
    CandidateLifecycle.REJECTED: frozenset(),
}


class ShortlistStatus(StrEnum):
    """Whether this candidate reaches the patient. Set by ``FINISH``."""

    PENDING = "PENDING"
    SHORTLISTED = "SHORTLISTED"
    EXCLUDED = "EXCLUDED"


class DiscoveryMetadata(FrozenDomainModel):
    """Which search first surfaced this trial, and when."""

    discovered_by_search_id: SearchId
    discovered_at_step: int = Field(ge=0)


class CandidateTrial(DomainModel):
    """One trial under consideration, and everything we have learned about it."""

    nct_id: NctId
    discovery_metadata: DiscoveryMetadata
    summary: TrialSummary
    recruiting_locations: tuple[TrialLocation, ...] = ()
    inspection_status: CandidateLifecycle = CandidateLifecycle.DISCOVERED
    normalized_eligibility: NormalizedEligibility | None = None
    deterministic_screening: DeterministicScreeningResult | None = None
    semantic_assessment: EligibilityAssessment | None = None
    evidence: tuple[EligibilityEvidence, ...] = ()
    open_knowledge_gap_ids: tuple[GapId, ...] = ()
    evaluated_against_profile_version: int | None = Field(default=None, ge=0)
    shortlist_status: ShortlistStatus = ShortlistStatus.PENDING
    rejection_reason: str | None = None
    deep_inspected: bool = False
    """Whether full detail was ever fetched for this trial.

    A separate flag rather than an inference from ``inspection_status``, because
    REJECTED is reachable both from coarse screening (never fetched) and from a
    hard failure after inspection (fetched). Conflating the two would inflate
    ``inspection_rate``, which is a headline selectivity metric."""

    @model_validator(mode="after")
    def _identity_and_terminal_invariants(self) -> CandidateTrial:
        if self.summary.nct_id != self.nct_id:
            raise ValueError("summary NCT ID must match the candidate NCT ID")

        if self.shortlist_status is ShortlistStatus.SHORTLISTED and (
            self.inspection_status is not CandidateLifecycle.SHORTLISTED
        ):
            raise ValueError("a shortlisted candidate must have reached the SHORTLISTED state")

        screening = self.deterministic_screening
        if (
            screening is not None
            and screening.hard_failures
            and self.shortlist_status is ShortlistStatus.SHORTLISTED
        ):
            raise ValueError("a candidate with a deterministic hard failure cannot be shortlisted")
        return self

    # -- queries ----------------------------------------------------------

    @property
    def registry_url(self) -> str | None:
        """``None`` for synthetic records, which name no real study."""
        return self.summary.registry_url

    @property
    def has_hard_failure(self) -> bool:
        screening = self.deterministic_screening
        return screening is not None and bool(screening.hard_failures)

    @property
    def is_terminal(self) -> bool:
        return not _LEGAL_TRANSITIONS[self.inspection_status]

    @property
    def needs_semantic_evaluation(self) -> bool:
        """True only once inspected, and only when screening did not settle it."""
        screening = self.deterministic_screening
        if screening is None:
            return False
        return (
            screening.requires_semantic_evaluation
            and self.inspection_status is CandidateLifecycle.INSPECTED
        )

    def is_stale_against(self, profile_version: int) -> bool:
        """True when the patient profile has moved past the state we evaluated."""
        if self.semantic_assessment is None:
            return False
        return self.evaluated_against_profile_version != profile_version

    def can_advance_to(self, target: CandidateLifecycle) -> bool:
        return target in _LEGAL_TRANSITIONS[self.inspection_status]

    # -- mutation ---------------------------------------------------------

    def reopen_for_reevaluation(self) -> None:
        """Roll back to SCREENED after an assessment is invalidated.

        The one backwards move in the lifecycle, and it needs to exist: when a
        patient correction invalidates a conclusion, the candidate must become
        re-inspectable or the agent is stuck holding a trial it can neither use
        nor re-check. Discovery-time screening still stands, so it returns to
        SCREENED rather than all the way to DISCOVERED.
        """
        # Order matters. ``validate_assignment`` runs the model invariants on
        # every field set, and a candidate that is still SHORTLISTED while its
        # lifecycle has already rolled back to SCREENED is an illegal state.
        # Clearing the shortlist first keeps every intermediate state valid.
        self.shortlist_status = ShortlistStatus.PENDING
        self.semantic_assessment = None
        self.evidence = ()
        self.evaluated_against_profile_version = None

        if self.inspection_status in {
            CandidateLifecycle.INSPECTED,
            CandidateLifecycle.EVALUATED,
            CandidateLifecycle.SHORTLISTED,
        }:
            self.inspection_status = CandidateLifecycle.SCREENED

    def advance_to(self, target: CandidateLifecycle, *, reason: str | None = None) -> None:
        """Move to the next lifecycle state, refusing illegal jumps."""
        if not self.can_advance_to(target):
            raise ValueError(
                f"illegal candidate transition: {self.inspection_status} -> {target}"
            )
        if target is CandidateLifecycle.REJECTED:
            self.rejection_reason = reason
        if target is CandidateLifecycle.INSPECTED:
            self.deep_inspected = True
        self.inspection_status = target
