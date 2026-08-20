"""The profile patch: what one patient message changed, and how it is applied.

A patch is a *proposal*. It arrives from a language model, so it is treated as
untrusted input: fully validated before anything is written, then applied all at
once or not at all.

**Atomicity is the rule this module exists to enforce.** A patch that adds three
good facts and one that references a nonexistent conflict must leave the profile
exactly as it was -- not three-quarters updated. Every operation is staged
against a copy, and the copy replaces the real profile only once all of it has
succeeded.

**Identifiers are ours, not the model's.** Proposals carry no fact IDs. The
runtime assigns them on application, so a model cannot overwrite an existing
fact by guessing its identifier, and cannot invent references to facts that
never existed.

**Evidence must be grounded.** Every proposed fact quotes the patient. If the
quote is not in the message the patient actually sent, the fact is fabricated
and the whole patch is rejected. This is the cheapest available guard against a
model inventing a diagnosis.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from pydantic import Field, model_validator

from app.domain.common import (
    ConfidenceLevel,
    ConflictId,
    FactId,
    FrozenDomainModel,
    GapId,
    NonEmptyStr,
    new_conflict_id,
    new_fact_id,
)
from app.domain.patient import (
    FactSource,
    NormalizedValue,
    PatientFact,
    PatientProfile,
)


class PatchError(Exception):
    """A patch could not be applied. The profile is unchanged."""

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


# --------------------------------------------------------------------------
# Proposals
# --------------------------------------------------------------------------


class FactProposal(FrozenDomainModel):
    """A fact the reconciler wants to record.

    Mirrors :class:`PatientFact` minus the fields the runtime owns: identifier,
    status, step, and source message. :meth:`to_fact` fills those in and runs
    the full provenance validation, so an ill-formed proposal fails before it
    can touch the profile.
    """

    concept: NonEmptyStr
    value: NonEmptyStr | None = None
    normalized_value: NormalizedValue | None = None
    source_type: FactSource
    certainty: ConfidenceLevel
    evidence_text: NonEmptyStr
    requires_confirmation: bool = False
    inference_reason: str | None = None

    def to_fact(
        self, *, fact_id: str, turn_id: str, step: int, supersedes_fact_id: str | None = None
    ) -> PatientFact:
        return PatientFact(
            id=fact_id,
            concept=self.concept,
            value=self.value,
            normalized_value=self.normalized_value,
            source_type=self.source_type,
            certainty=self.certainty,
            evidence_text=self.evidence_text,
            requires_confirmation=self.requires_confirmation,
            inference_reason=self.inference_reason,
            source_message_id=turn_id,
            supersedes_fact_id=supersedes_fact_id,
            created_at_step=step,
        )


class SupersessionProposal(FrozenDomainModel):
    """Replace an existing fact, keeping the original visible as history."""

    fact_id: FactId
    replacement: FactProposal


class ConflictProposal(FrozenDomainModel):
    """Two or more statements that cannot both hold.

    New facts are referenced by their index in ``add_facts`` because they have
    no identifier until the patch is applied. Existing facts are referenced by
    ID. Both together must name at least two facts.
    """

    concept: NonEmptyStr
    existing_fact_ids: tuple[FactId, ...] = ()
    new_fact_indexes: tuple[int, ...] = ()
    description: NonEmptyStr

    @model_validator(mode="after")
    def _needs_two_sides(self) -> ConflictProposal:
        if len(self.existing_fact_ids) + len(self.new_fact_indexes) < 2:
            raise ValueError("a conflict needs at least two facts")
        if len(set(self.existing_fact_ids)) != len(self.existing_fact_ids):
            raise ValueError("a conflict cannot list the same existing fact twice")
        if len(set(self.new_fact_indexes)) != len(self.new_fact_indexes):
            raise ValueError("a conflict cannot list the same new fact twice")
        if any(index < 0 for index in self.new_fact_indexes):
            raise ValueError("new fact indexes must be non-negative")
        return self


class ConflictResolution(FrozenDomainModel):
    conflict_id: ConflictId
    note: str | None = None


class ProfilePatch(FrozenDomainModel):
    """Everything one patient message changed about what we know."""

    add_facts: tuple[FactProposal, ...] = ()
    supersede_facts: tuple[SupersessionProposal, ...] = ()
    create_conflicts: tuple[ConflictProposal, ...] = ()
    resolve_conflicts: tuple[ConflictResolution, ...] = ()
    resolved_gap_ids: tuple[GapId, ...] = ()
    summary: str = ""
    """One concise line for the trace. Not reasoning -- a description of the change."""

    @property
    def is_empty(self) -> bool:
        """True when the message changed nothing. A normal, common outcome."""
        return not (
            self.add_facts
            or self.supersede_facts
            or self.create_conflicts
            or self.resolve_conflicts
            or self.resolved_gap_ids
        )

    @property
    def proposed_facts(self) -> tuple[FactProposal, ...]:
        """Every fact in the patch, whether new or a replacement."""
        return (*self.add_facts, *(item.replacement for item in self.supersede_facts))


class PatchApplication(FrozenDomainModel):
    """What applying a patch actually did."""

    added_fact_ids: tuple[str, ...] = ()
    superseded_fact_ids: tuple[str, ...] = ()
    replacement_fact_ids: tuple[str, ...] = ()
    created_conflict_ids: tuple[str, ...] = ()
    resolved_conflict_ids: tuple[str, ...] = ()
    resolved_gap_ids: tuple[str, ...] = ()
    """Gaps the message closed.

    Reported rather than applied: knowledge gaps live on ``AgentState``, not on
    the profile, so the caller closes them. Wiring that into one state-level
    transaction is Phase 6's job.
    """

    profile_version_before: int = Field(ge=0)
    profile_version_after: int = Field(ge=0)

    @property
    def changed_profile(self) -> bool:
        return self.profile_version_after > self.profile_version_before

    @property
    def facts_added(self) -> int:
        return len(self.added_fact_ids) + len(self.replacement_fact_ids)


# --------------------------------------------------------------------------
# Grounding
# --------------------------------------------------------------------------

_WHITESPACE = re.compile(r"\s+")


def _comparable(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip().casefold()


def ungrounded_evidence(patch: ProfilePatch, message: str) -> tuple[str, ...]:
    """Quotes in the patch that do not appear in the patient's message.

    A model that cannot point at the words it used has invented the fact. Exact
    substring matching is strict, and deliberately so: paraphrase tolerance is
    exactly the room a fabricated diagnosis would need.
    """
    haystack = _comparable(message)
    return tuple(
        proposal.evidence_text
        for proposal in patch.proposed_facts
        if _comparable(proposal.evidence_text) not in haystack
    )


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------


def apply_patch(
    profile: PatientProfile,
    patch: ProfilePatch,
    *,
    step: int,
    turn_id: str,
    fact_id_factory: Callable[[], str] = new_fact_id,
    conflict_id_factory: Callable[[], str] = new_conflict_id,
) -> PatchApplication:
    """Apply a patch atomically, bumping the profile version exactly once.

    Everything is staged on a copy. If any part fails -- an unknown fact ID, an
    already-resolved conflict, a proposal that violates provenance rules -- the
    caller's profile is left untouched and :class:`PatchError` is raised.

    One patch is one logical change, so it produces one version increment
    regardless of how many facts it carries. An empty patch produces none.
    """
    version_before = profile.profile_version

    if patch.is_empty:
        return PatchApplication(
            profile_version_before=version_before, profile_version_after=version_before
        )

    working = profile.model_copy(deep=True)

    try:
        added_ids = _stage_additions(working, patch, step=step, turn_id=turn_id,
                                     fact_id_factory=fact_id_factory)
        superseded_ids, replacement_ids = _stage_supersessions(
            working, patch, step=step, turn_id=turn_id, fact_id_factory=fact_id_factory
        )
        conflict_ids = _stage_conflicts(
            working, patch, added_ids, step=step, conflict_id_factory=conflict_id_factory
        )
        resolved_conflicts = _stage_resolutions(working, patch, step=step)
    except PatchError:
        raise
    except (ValueError, KeyError) as exc:
        raise PatchError("patch rejected; profile unchanged", detail=str(exc)) from exc

    # Commit. Nothing above touched the caller's profile.
    profile.facts = working.facts
    profile.conflicts = working.conflicts
    profile.profile_version = version_before + 1

    return PatchApplication(
        added_fact_ids=added_ids,
        superseded_fact_ids=superseded_ids,
        replacement_fact_ids=replacement_ids,
        created_conflict_ids=conflict_ids,
        resolved_conflict_ids=resolved_conflicts,
        resolved_gap_ids=patch.resolved_gap_ids,
        profile_version_before=version_before,
        profile_version_after=profile.profile_version,
    )


def _stage_additions(
    working: PatientProfile,
    patch: ProfilePatch,
    *,
    step: int,
    turn_id: str,
    fact_id_factory: Callable[[], str],
) -> tuple[str, ...]:
    added: list[str] = []
    for proposal in patch.add_facts:
        fact = proposal.to_fact(fact_id=fact_id_factory(), turn_id=turn_id, step=step)
        working.add_fact(fact)
        added.append(fact.id)
    return tuple(added)


def _stage_supersessions(
    working: PatientProfile,
    patch: ProfilePatch,
    *,
    step: int,
    turn_id: str,
    fact_id_factory: Callable[[], str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    superseded: list[str] = []
    replacements: list[str] = []
    for item in patch.supersede_facts:
        replacement = item.replacement.to_fact(
            fact_id=fact_id_factory(),
            turn_id=turn_id,
            step=step,
            supersedes_fact_id=item.fact_id,
        )
        working.supersede_fact(item.fact_id, replacement)
        superseded.append(item.fact_id)
        replacements.append(replacement.id)
    return tuple(superseded), tuple(replacements)


def _stage_conflicts(
    working: PatientProfile,
    patch: ProfilePatch,
    added_ids: tuple[str, ...],
    *,
    step: int,
    conflict_id_factory: Callable[[], str],
) -> tuple[str, ...]:
    created: list[str] = []
    for proposal in patch.create_conflicts:
        resolved_ids = list(proposal.existing_fact_ids)
        for index in proposal.new_fact_indexes:
            if index >= len(added_ids):
                raise PatchError(
                    "conflict references a fact the patch never added",
                    detail=f"index {index} of {len(added_ids)}",
                )
            resolved_ids.append(added_ids[index])

        conflict = working.record_conflict(
            concept=proposal.concept,
            fact_ids=tuple(resolved_ids),
            description=proposal.description,
            step=step,
            conflict_id=conflict_id_factory(),
        )
        created.append(conflict.id)
    return tuple(created)


def _stage_resolutions(
    working: PatientProfile, patch: ProfilePatch, *, step: int
) -> tuple[str, ...]:
    resolved: list[str] = []
    for item in patch.resolve_conflicts:
        working.resolve_conflict(item.conflict_id, step=step, note=item.note)
        resolved.append(item.conflict_id)
    return tuple(resolved)
