"""Applying a patch: all of it, or none of it."""

from __future__ import annotations

import itertools
from collections.abc import Callable

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.patient import FactSource, FactStatus, PatientProfile, ResolutionStatus
from app.patient.patch import (
    ConflictProposal,
    ConflictResolution,
    FactProposal,
    PatchApplication,
    PatchError,
    ProfilePatch,
    SupersessionProposal,
    apply_patch,
    ungrounded_evidence,
)
from pydantic import ValidationError

from tests.fixtures.builders import make_fact

pytestmark = pytest.mark.unit

TURN = "turn_000000000001"


def ids(prefix: str, start: int = 1) -> Callable[[], str]:
    counter = itertools.count(start)
    return lambda: f"{prefix}_{next(counter):012x}"


def proposal(
    *,
    concept: str = "age",
    value: str | None = "60",
    normalized_value: object = 60,
    source_type: FactSource = FactSource.MODEL_NORMALIZATION,
    certainty: ConfidenceLevel = ConfidenceLevel.HIGH,
    evidence_text: str = "I am 60",
    requires_confirmation: bool = False,
    inference_reason: str | None = None,
) -> FactProposal:
    return FactProposal(
        concept=concept,
        value=value,
        normalized_value=normalized_value,  # type: ignore[arg-type]
        source_type=source_type,
        certainty=certainty,
        evidence_text=evidence_text,
        requires_confirmation=requires_confirmation,
        inference_reason=inference_reason,
    )


def apply(profile: PatientProfile, patch: ProfilePatch, *, step: int = 1) -> PatchApplication:
    """Apply with readable, non-colliding IDs.

    The factory starts past the facts already on the profile, so a replacement
    never reuses the identifier of the fact it replaces.
    """
    return apply_patch(
        profile,
        patch,
        step=step,
        turn_id=TURN,
        fact_id_factory=ids("fact", start=len(profile.facts) + 1),
        conflict_id_factory=ids("conflict", start=len(profile.conflicts) + 1),
    )


class TestApplyingChanges:
    def test_a_fact_is_added_with_a_runtime_assigned_id(self) -> None:
        """Proposals carry no ID, so a model cannot target an existing fact."""
        profile = PatientProfile()
        result = apply(profile, ProfilePatch(add_facts=(proposal(),)))

        assert len(profile.active_facts()) == 1
        assert result.added_fact_ids == ("fact_000000000001",)
        assert profile.facts[0].source_message_id == TURN

    def test_several_facts_apply_together(self) -> None:
        profile = PatientProfile()
        patch = ProfilePatch(
            add_facts=(
                proposal(concept="age"),
                proposal(
                    concept="sex",
                    value="female",
                    normalized_value="female",
                    source_type=FactSource.PATIENT_EXPLICIT,
                    evidence_text="I am 60",
                ),
            )
        )
        apply(profile, patch)
        assert {fact.concept for fact in profile.active_facts()} == {"age", "sex"}

    def test_a_supersession_keeps_the_original_as_history(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept="prior_treatment:chemotherapy", value="none"))

        apply(
            profile,
            ProfilePatch(
                supersede_facts=(
                    SupersessionProposal(
                        fact_id="fact_000000000001",
                        replacement=proposal(
                            concept="prior_treatment:chemotherapy",
                            value="completed",
                            normalized_value="completed",
                            source_type=FactSource.PATIENT_CORRECTION,
                            evidence_text="Actually I completed chemotherapy last year",
                        ),
                    ),
                )
            ),
        )

        original = profile.fact_by_id("fact_000000000001")
        assert original.status is FactStatus.SUPERSEDED
        assert original.value == "none", "history is preserved verbatim"
        assert len(profile.active_facts()) == 1
        assert profile.active_facts()[0].value == "completed"

    def test_a_conflict_can_name_a_fact_the_same_patch_adds(self) -> None:
        """The ambiguous-contradiction shape: old fact plus new uncertain one."""
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept="prior_treatment:chemotherapy", value="none"))

        result = apply(
            profile,
            ProfilePatch(
                add_facts=(
                    proposal(
                        concept="prior_treatment:chemotherapy",
                        value="possibly received",
                        normalized_value="possibly received",
                        source_type=FactSource.PATIENT_UNCERTAIN,
                        certainty=ConfidenceLevel.LOW,
                        requires_confirmation=True,
                        evidence_text="I might have had chemotherapy",
                    ),
                ),
                create_conflicts=(
                    ConflictProposal(
                        concept="prior_treatment:chemotherapy",
                        existing_fact_ids=("fact_000000000001",),
                        new_fact_indexes=(0,),
                        description="denied earlier, now unsure",
                    ),
                ),
            ),
        )

        assert len(result.created_conflict_ids) == 1
        conflict = profile.conflicts[0]
        assert set(conflict.fact_ids) == {"fact_000000000001", "fact_000000000002"}
        assert all(
            profile.fact_by_id(fact_id).status is FactStatus.CONFLICTING
            for fact_id in conflict.fact_ids
        ), "neither side wins by default"

    def test_a_conflict_can_be_resolved(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        profile.add_fact(make_fact(n=2, value="70", normalized_value=70))
        conflict = profile.record_conflict(
            concept="age",
            fact_ids=("fact_000000000001", "fact_000000000002"),
            description="two ages",
            step=0,
        )

        apply(
            profile,
            ProfilePatch(
                resolve_conflicts=(ConflictResolution(conflict_id=conflict.id, note="clarified"),)
            ),
        )
        assert profile.conflicts[0].status is ResolutionStatus.RESOLVED

    def test_resolved_gaps_are_reported_for_the_caller(self) -> None:
        """Gaps live on AgentState, so the profile cannot close them itself."""
        profile = PatientProfile()
        result = apply(
            profile, ProfilePatch(add_facts=(proposal(),), resolved_gap_ids=("gap_00000000000a",))
        )
        assert result.resolved_gap_ids == ("gap_00000000000a",)


class TestVersioning:
    def test_one_patch_is_one_version_increment(self) -> None:
        """A message is one logical change, however many facts it carries."""
        profile = PatientProfile()
        patch = ProfilePatch(
            add_facts=(
                proposal(concept="age"),
                proposal(concept="sex", value="female", normalized_value="female"),
                proposal(concept="condition", value="breast cancer", normalized_value="bc"),
            )
        )
        result = apply(profile, patch)

        assert profile.profile_version == 1
        assert result.profile_version_before == 0
        assert result.profile_version_after == 1
        assert result.changed_profile

    def test_an_empty_patch_changes_nothing(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact())
        before = profile.profile_version

        result = apply(profile, ProfilePatch(summary="the patient said thank you"))

        assert profile.profile_version == before
        assert not result.changed_profile
        assert ProfilePatch().is_empty

    def test_successive_patches_increment_once_each(self) -> None:
        profile = PatientProfile()
        apply(profile, ProfilePatch(add_facts=(proposal(concept="age"),)))
        apply(
            profile,
            ProfilePatch(
                add_facts=(proposal(concept="sex", value="female", normalized_value="female"),)
            ),
        )
        assert profile.profile_version == 2


class TestAtomicity:
    """A rejected patch must leave no trace."""

    def test_an_unknown_supersession_target_aborts_the_whole_patch(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        before_version = profile.profile_version
        before_facts = len(profile.facts)

        patch = ProfilePatch(
            add_facts=(proposal(concept="sex", value="female", normalized_value="female"),),
            supersede_facts=(
                SupersessionProposal(fact_id="fact_00000000ffff", replacement=proposal()),
            ),
        )

        with pytest.raises(PatchError):
            apply(profile, patch)

        assert profile.profile_version == before_version
        assert len(profile.facts) == before_facts, "the good fact must not have landed"

    def test_a_conflict_referencing_a_missing_new_fact_aborts_everything(self) -> None:
        profile = PatientProfile()
        patch = ProfilePatch(
            add_facts=(proposal(),),
            create_conflicts=(
                ConflictProposal(
                    concept="age",
                    new_fact_indexes=(0, 5),
                    description="out of range",
                ),
            ),
        )
        with pytest.raises(PatchError, match="never added"):
            apply(profile, patch)

        assert profile.facts == []
        assert profile.profile_version == 0

    def test_resolving_an_unknown_conflict_aborts_everything(self) -> None:
        profile = PatientProfile()
        patch = ProfilePatch(
            add_facts=(proposal(),),
            resolve_conflicts=(ConflictResolution(conflict_id="conflict_0000000000ff"),),
        )
        with pytest.raises(PatchError):
            apply(profile, patch)

        assert profile.facts == []
        assert profile.profile_version == 0

    def test_superseding_an_already_superseded_fact_aborts_everything(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        profile.supersede_fact(
            "fact_000000000001",
            make_fact(
                n=2,
                value="61",
                normalized_value=61,
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id="fact_000000000001",
            ),
        )
        before = profile.profile_version

        patch = ProfilePatch(
            supersede_facts=(
                SupersessionProposal(fact_id="fact_000000000001", replacement=proposal()),
            )
        )
        with pytest.raises(PatchError):
            apply(profile, patch)
        assert profile.profile_version == before

    def test_a_provenance_violation_aborts_before_anything_is_written(self) -> None:
        """An inference with no reason is invalid; the good facts go with it."""
        profile = PatientProfile()
        patch = ProfilePatch(
            add_facts=(
                proposal(concept="age"),
                proposal(
                    concept="stage",
                    value="IV",
                    normalized_value="IV",
                    source_type=FactSource.MODEL_INFERENCE,
                    requires_confirmation=True,
                    inference_reason=None,
                ),
            )
        )
        with pytest.raises(PatchError):
            apply(profile, patch)

        assert profile.facts == []
        assert profile.profile_version == 0

    def test_the_caller_profile_is_untouched_even_mid_sequence(self) -> None:
        """Staging happens on a copy, so a late failure cannot leak early writes."""
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        snapshot = profile.model_dump_json()

        patch = ProfilePatch(
            add_facts=(proposal(concept="sex", value="female", normalized_value="female"),),
            resolve_conflicts=(ConflictResolution(conflict_id="conflict_0000000000aa"),),
        )
        with pytest.raises(PatchError):
            apply(profile, patch)

        assert profile.model_dump_json() == snapshot


class TestGrounding:
    MESSAGE = "I am a 60 year old woman and I think I had chemotherapy."

    def test_a_quote_from_the_message_is_grounded(self) -> None:
        patch = ProfilePatch(add_facts=(proposal(evidence_text="I am a 60 year old woman"),))
        assert ungrounded_evidence(patch, self.MESSAGE) == ()

    def test_a_fabricated_quote_is_caught(self) -> None:
        patch = ProfilePatch(add_facts=(proposal(evidence_text="I have HER2-positive disease"),))
        assert ungrounded_evidence(patch, self.MESSAGE) == ("I have HER2-positive disease",)

    def test_matching_ignores_case_and_whitespace(self) -> None:
        patch = ProfilePatch(add_facts=(proposal(evidence_text="i am a 60   YEAR old woman"),))
        assert ungrounded_evidence(patch, self.MESSAGE) == ()

    def test_replacement_facts_are_grounded_too(self) -> None:
        patch = ProfilePatch(
            supersede_facts=(
                SupersessionProposal(
                    fact_id="fact_000000000001",
                    replacement=proposal(evidence_text="invented text"),
                ),
            )
        )
        assert ungrounded_evidence(patch, self.MESSAGE) == ("invented text",)


class TestProposalShape:
    def test_a_conflict_needs_two_sides(self) -> None:
        with pytest.raises(ValidationError, match="at least two facts"):
            ConflictProposal(
                concept="age", existing_fact_ids=("fact_000000000001",), description="only one"
            )

    def test_a_conflict_cannot_name_the_same_fact_twice(self) -> None:
        with pytest.raises(ValidationError, match="same existing fact twice"):
            ConflictProposal(
                concept="age",
                existing_fact_ids=("fact_000000000001", "fact_000000000001"),
                description="doubled",
            )

    def test_a_negative_index_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="non-negative"):
            ConflictProposal(
                concept="age", new_fact_indexes=(0, -1), description="bad index"
            )

    def test_proposed_facts_covers_both_additions_and_replacements(self) -> None:
        patch = ProfilePatch(
            add_facts=(proposal(concept="age"),),
            supersede_facts=(
                SupersessionProposal(
                    fact_id="fact_000000000001", replacement=proposal(concept="sex")
                ),
            ),
        )
        assert len(patch.proposed_facts) == 2
