"""Patient state: facts with provenance, conflicts, and knowledge gaps.

The central claim of this module is that a patient is not a dictionary.
``{"age": 60, "her2": None}`` cannot tell you whether the patient said 60 or we
guessed it, cannot hold "I think I'm HER2 positive but I'm not sure", loses the
earlier statement when someone corrects themselves, and turns a contradiction
into whoever spoke last. Every one of those distinctions changes what the agent
should do next.

Absence of a fact means unknown. A fact never encodes "unknown" as a value --
that is what :class:`KnowledgeGap` is for, including the case where the patient
was asked and answered "I don't know" (``asked_before=True``, still ``OPEN``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, computed_field, field_validator, model_validator

from app.domain.common import (
    ConfidenceLevel,
    ConflictId,
    DomainModel,
    FactId,
    FrozenDomainModel,
    GapId,
    Impact,
    NctId,
    NonEmptyStr,
    ResolutionStatus,
    TurnId,
    new_conflict_id,
    strip_computed_fields,
)

# --------------------------------------------------------------------------
# Provenance vocabulary
# --------------------------------------------------------------------------


class FactSource(StrEnum):
    """Where a fact came from, which is not the same as how true it is.

    The line that matters runs between restating what the patient said and
    concluding something they did not say.

    "The cancer spread to my liver" entails metastatic disease. Recording that
    is a restatement in clinical vocabulary, and it keeps EXPLICIT provenance
    with the patient's own words held as evidence. Assigning a formal *Stage IV*
    label from the same sentence is a separate clinical conclusion the patient
    never offered -- that is INFERENCE, and it must carry its reason and be
    confirmed.

    NORMALIZATION is narrower still: the same claim in a typed form, as when
    "I'm sixty" becomes ``60``.
    """

    PATIENT_EXPLICIT = "PATIENT_EXPLICIT"
    PATIENT_UNCERTAIN = "PATIENT_UNCERTAIN"
    """A candidate value exists and the patient is unsure of it.

    Distinct from PATIENT_UNKNOWN: here there *is* something to confirm."""

    PATIENT_UNKNOWN = "PATIENT_UNKNOWN"
    """The patient was asked and does not know. No candidate value exists.

    Recorded as a fact rather than as silence, because "we asked and they could
    not say" is evidence, and it is what stops the agent asking again."""

    PATIENT_CORRECTION = "PATIENT_CORRECTION"
    MODEL_NORMALIZATION = "MODEL_NORMALIZATION"
    MODEL_INFERENCE = "MODEL_INFERENCE"


class FactStatus(StrEnum):
    """Whether a fact currently counts.

    Superseded and conflicting facts stay in the profile. They are evidence of
    what the patient said and when, and deleting them would destroy the audit
    trail that makes a correction explainable.
    """

    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    CONFLICTING = "CONFLICTING"


NormalizedValue = str | int | float | bool
"""Typed reading of a patient statement. Never a dict -- if a concept needs
structure, it needs its own concept."""


# --------------------------------------------------------------------------
# PatientFact
# --------------------------------------------------------------------------


class PatientFact(FrozenDomainModel):
    """One thing we believe about the patient, and why we believe it.

    Immutable. Status changes produce a new validated instance via
    :meth:`with_status`, so the original is never edited in place.
    """

    id: FactId
    concept: NonEmptyStr
    """What this is about, e.g. ``age``, ``sex``, ``condition``,
    ``biomarker:her2``, ``prior_treatment:chemotherapy``, ``travel:scope``.

    Left as a constrained string rather than an enum: the concept vocabulary is
    open-ended across disease areas, and a closed enum would force the
    reconciler to discard information it cannot name."""

    value: NonEmptyStr | None = None
    """The value as the patient expressed it.

    ``None`` only for :attr:`FactSource.PATIENT_UNKNOWN`, where the patient told
    us they do not know and there is no candidate value to hold. Uncertainty
    about a value that *does* exist is PATIENT_UNCERTAIN, which keeps the
    candidate."""

    normalized_value: NormalizedValue | None = None
    """The typed reading, where one exists."""

    source_type: FactSource
    certainty: ConfidenceLevel
    evidence_text: NonEmptyStr
    """The patient's own words that produced this fact."""

    status: FactStatus = FactStatus.ACTIVE
    requires_confirmation: bool = False
    source_message_id: TurnId
    supersedes_fact_id: FactId | None = None
    inference_reason: str | None = None
    """Why the system concluded this, for MODEL_INFERENCE facts.

    An inference without a stated reason cannot be reviewed, argued with, or
    corrected, so the model rejects one."""

    created_at_step: int = Field(ge=0)

    @model_validator(mode="after")
    def _provenance_invariants(self) -> PatientFact:
        if self.source_type is FactSource.PATIENT_UNCERTAIN:
            if self.certainty is ConfidenceLevel.HIGH:
                raise ValueError("PATIENT_UNCERTAIN facts cannot have HIGH certainty")
            if not self.requires_confirmation:
                raise ValueError("PATIENT_UNCERTAIN facts must require confirmation")

        if self.source_type is FactSource.PATIENT_UNKNOWN:
            if self.value is not None or self.normalized_value is not None:
                raise ValueError(
                    "PATIENT_UNKNOWN carries no candidate value: "
                    "a value the patient is merely unsure of is PATIENT_UNCERTAIN"
                )
            if not self.requires_confirmation:
                raise ValueError("PATIENT_UNKNOWN facts must require confirmation")
        elif self.value is None:
            raise ValueError(f"{self.source_type} facts must carry a value")

        if self.source_type is FactSource.MODEL_INFERENCE:
            if not self.requires_confirmation:
                raise ValueError(
                    "MODEL_INFERENCE facts must require confirmation: "
                    "the patient did not say this"
                )
            if not self.inference_reason:
                raise ValueError("MODEL_INFERENCE facts must record why the conclusion was drawn")
        elif self.inference_reason:
            raise ValueError("only MODEL_INFERENCE facts carry an inference_reason")

        if self.source_type is FactSource.MODEL_NORMALIZATION and self.normalized_value is None:
            raise ValueError("MODEL_NORMALIZATION facts must carry a normalized_value")

        if self.supersedes_fact_id == self.id:
            raise ValueError("a fact cannot supersede itself")

        return self

    @property
    def is_active(self) -> bool:
        return self.status is FactStatus.ACTIVE

    @property
    def is_unknown(self) -> bool:
        """The patient was asked and could not say."""
        return self.source_type is FactSource.PATIENT_UNKNOWN

    @property
    def is_patient_asserted(self) -> bool:
        """True when the patient said it, false when the system derived it."""
        return self.source_type in {
            FactSource.PATIENT_EXPLICIT,
            FactSource.PATIENT_UNCERTAIN,
            FactSource.PATIENT_UNKNOWN,
            FactSource.PATIENT_CORRECTION,
        }

    @property
    def is_model_derived(self) -> bool:
        return not self.is_patient_asserted

    def with_status(self, status: FactStatus) -> PatientFact:
        """Return a re-validated copy with a new status."""
        return PatientFact.model_validate({**self.model_dump(), "status": status})


# --------------------------------------------------------------------------
# Conflicts
# --------------------------------------------------------------------------


class FactConflict(FrozenDomainModel):
    """Two or more statements that cannot both be right.

    Distinct from a correction. A correction is the patient telling us the
    earlier statement was wrong; a conflict is us noticing a contradiction the
    patient has not resolved. Guessing which side wins is exactly the failure
    this type exists to prevent.
    """

    id: ConflictId
    concept: NonEmptyStr
    fact_ids: tuple[FactId, ...]
    description: NonEmptyStr
    status: ResolutionStatus = ResolutionStatus.OPEN
    created_at_step: int = Field(ge=0)
    resolved_at_step: int | None = Field(default=None, ge=0)
    resolution_note: str | None = None

    @field_validator("fact_ids")
    @classmethod
    def _at_least_two_distinct(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) < 2:
            raise ValueError("a conflict needs at least two facts")
        if len(set(value)) != len(value):
            raise ValueError("a conflict cannot list the same fact twice")
        return value

    @model_validator(mode="after")
    def _resolution_invariants(self) -> FactConflict:
        if self.status is ResolutionStatus.RESOLVED and self.resolved_at_step is None:
            raise ValueError("a resolved conflict must record resolved_at_step")
        if self.status is ResolutionStatus.OPEN and self.resolved_at_step is not None:
            raise ValueError("an open conflict cannot have resolved_at_step")
        return self

    @property
    def is_open(self) -> bool:
        return self.status is ResolutionStatus.OPEN


# --------------------------------------------------------------------------
# Knowledge gaps
# --------------------------------------------------------------------------


class KnowledgeGap(FrozenDomainModel):
    """Something we do not know that we have a reason to want.

    Not "a field is null". A gap records *why* the absence matters and which
    trials it affects, so the agent can reason about what is worth asking now
    rather than interrogating the patient about every empty slot.
    """

    id: GapId
    concept: NonEmptyStr
    reason: NonEmptyStr
    related_trial_ids: tuple[NctId, ...] = ()
    impact: Impact
    status: ResolutionStatus = ResolutionStatus.OPEN
    asked_before: bool = False
    """True once the patient has been asked. A gap that is still OPEN with
    ``asked_before=True`` is the "I don't know" case: we asked, and unknown is
    the answer. That is different from never having asked, and the agent should
    not ask again."""

    candidate_question: str | None = None
    created_at_step: int = Field(ge=0)
    resolved_at_step: int | None = Field(default=None, ge=0)
    resolved_by_fact_ids: tuple[FactId, ...] = ()

    @model_validator(mode="after")
    def _resolution_invariants(self) -> KnowledgeGap:
        if self.status is ResolutionStatus.RESOLVED and self.resolved_at_step is None:
            raise ValueError("a resolved gap must record resolved_at_step")
        if self.status is ResolutionStatus.OPEN and self.resolved_at_step is not None:
            raise ValueError("an open gap cannot have resolved_at_step")
        return self

    @property
    def is_open(self) -> bool:
        return self.status is ResolutionStatus.OPEN

    def marked_asked(self) -> KnowledgeGap:
        return KnowledgeGap.model_validate({**self.model_dump(), "asked_before": True})

    def resolved(self, step: int, fact_ids: tuple[str, ...] = ()) -> KnowledgeGap:
        return KnowledgeGap.model_validate(
            {
                **self.model_dump(),
                "status": ResolutionStatus.RESOLVED,
                "resolved_at_step": step,
                "resolved_by_fact_ids": fact_ids,
            }
        )


# --------------------------------------------------------------------------
# PatientProfile
# --------------------------------------------------------------------------


class PatientProfile(DomainModel):
    """Everything known about one patient, with the history intact.

    Mutation goes through methods rather than direct list edits, because every
    change has invariants attached and every change bumps ``profile_version``.
    Assessments record the version they were evaluated against, which is what
    makes selective invalidation possible later.
    """

    facts: list[PatientFact] = Field(default_factory=list)
    conflicts: list[FactConflict] = Field(default_factory=list)
    profile_version: int = Field(default=0, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _ignore_derived_input(cls, data: Any) -> Any:
        return strip_computed_fields(data, "unresolved_inferences")

    # -- queries ----------------------------------------------------------

    @computed_field  # type: ignore[prop-decorator]
    @property
    def unresolved_inferences(self) -> tuple[str, ...]:
        """Active facts the system inferred that nobody has confirmed.

        Derived rather than stored: a second copy of this list would eventually
        disagree with the first.
        """
        return tuple(
            fact.id
            for fact in self.facts
            if fact.is_active
            and fact.source_type is FactSource.MODEL_INFERENCE
            and fact.requires_confirmation
        )

    def active_facts(self) -> tuple[PatientFact, ...]:
        return tuple(fact for fact in self.facts if fact.is_active)

    def fact_by_id(self, fact_id: str) -> PatientFact:
        for fact in self.facts:
            if fact.id == fact_id:
                return fact
        raise KeyError(f"unknown fact: {fact_id}")

    def facts_for_concept(
        self, concept: str, *, active_only: bool = True
    ) -> tuple[PatientFact, ...]:
        return tuple(
            fact
            for fact in self.facts
            if fact.concept == concept and (fact.is_active or not active_only)
        )

    def open_conflicts(self) -> tuple[FactConflict, ...]:
        return tuple(conflict for conflict in self.conflicts if conflict.is_open)

    # -- mutation ---------------------------------------------------------

    def _bump(self) -> None:
        self.profile_version += 1

    def _index_of(self, fact_id: str) -> int:
        for index, fact in enumerate(self.facts):
            if fact.id == fact_id:
                return index
        raise KeyError(f"unknown fact: {fact_id}")

    def add_fact(self, fact: PatientFact) -> PatientFact:
        """Add a new fact. Its ID must be unused."""
        if any(existing.id == fact.id for existing in self.facts):
            raise ValueError(f"duplicate fact id: {fact.id}")
        if fact.supersedes_fact_id is not None:
            raise ValueError("use supersede_fact() to add a fact that replaces another")
        self.facts = [*self.facts, fact]
        self._bump()
        return fact

    def supersede_fact(self, old_fact_id: str, replacement: PatientFact) -> PatientFact:
        """Replace a fact, keeping the old one visible and marked SUPERSEDED.

        This is the correction path from the specification: the earlier
        statement does not disappear, it stops counting.
        """
        index = self._index_of(old_fact_id)
        old = self.facts[index]
        if old.status is FactStatus.SUPERSEDED:
            raise ValueError(f"fact already superseded: {old_fact_id}")
        if replacement.supersedes_fact_id != old_fact_id:
            raise ValueError("replacement must declare supersedes_fact_id of the fact it replaces")
        if any(existing.id == replacement.id for existing in self.facts):
            raise ValueError(f"duplicate fact id: {replacement.id}")

        facts = list(self.facts)
        facts[index] = old.with_status(FactStatus.SUPERSEDED)
        facts.append(replacement)
        self.facts = facts
        self._bump()
        return replacement

    def record_conflict(
        self,
        *,
        concept: str,
        fact_ids: tuple[str, ...],
        description: str,
        step: int,
        conflict_id: str | None = None,
    ) -> FactConflict:
        """Record a contradiction and mark the involved facts CONFLICTING.

        Both statements stay in the profile. Neither wins by default.
        """
        for fact_id in fact_ids:
            self._index_of(fact_id)  # raises if unknown

        conflict = FactConflict(
            id=conflict_id or new_conflict_id(),
            concept=concept,
            fact_ids=fact_ids,
            description=description,
            created_at_step=step,
        )
        involved = set(fact_ids)
        self.facts = [
            fact.with_status(FactStatus.CONFLICTING)
            if fact.id in involved and fact.status is FactStatus.ACTIVE
            else fact
            for fact in self.facts
        ]
        self.conflicts = [*self.conflicts, conflict]
        self._bump()
        return conflict

    def resolve_conflict(
        self, conflict_id: str, *, step: int, note: str | None = None
    ) -> FactConflict:
        """Close a conflict. Facts still marked CONFLICTING return to ACTIVE.

        Facts that were superseded while the conflict was open stay superseded.
        """
        for index, conflict in enumerate(self.conflicts):
            if conflict.id != conflict_id:
                continue
            if not conflict.is_open:
                raise ValueError(f"conflict already resolved: {conflict_id}")

            resolved = FactConflict.model_validate(
                {
                    **conflict.model_dump(),
                    "status": ResolutionStatus.RESOLVED,
                    "resolved_at_step": step,
                    "resolution_note": note,
                }
            )
            conflicts = list(self.conflicts)
            conflicts[index] = resolved
            self.conflicts = conflicts

            involved = set(conflict.fact_ids)
            self.facts = [
                fact.with_status(FactStatus.ACTIVE)
                if fact.id in involved and fact.status is FactStatus.CONFLICTING
                else fact
                for fact in self.facts
            ]
            self._bump()
            return resolved

        raise KeyError(f"unknown conflict: {conflict_id}")
