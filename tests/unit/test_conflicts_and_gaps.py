"""Contradictions are preserved, and unknowns stay unknown."""

from __future__ import annotations

import pytest
from app.domain.common import ConfidenceLevel, Impact, ResolutionStatus
from app.domain.patient import (
    FactConflict,
    FactSource,
    FactStatus,
    KnowledgeGap,
    PatientProfile,
)
from pydantic import ValidationError

from tests.fixtures.builders import conflict_id, fact_id, gap_id, make_fact, make_gap

pytestmark = pytest.mark.unit


class TestAmbiguousContradiction:
    """'I never had chemotherapy' then 'Maybe I received chemo in hospital, I'm not sure'.

    Neither statement wins. That is the whole point -- a correction is the
    patient telling us the first was wrong; this is not.
    """

    @staticmethod
    def _contradicted_profile() -> PatientProfile:
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1,
                concept="prior_treatment:chemotherapy",
                value="none",
                normalized_value=False,
                source_type=FactSource.PATIENT_EXPLICIT,
                evidence_text="I never had chemotherapy",
            )
        )
        profile.add_fact(
            make_fact(
                n=2,
                concept="prior_treatment:chemotherapy",
                value="possibly",
                normalized_value="possibly",
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
                evidence_text="Maybe I received chemo in hospital, I'm not sure",
                step=2,
            )
        )
        return profile

    def test_both_statements_survive_the_contradiction(self) -> None:
        profile = self._contradicted_profile()
        profile.record_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="Patient denied chemotherapy, then suggested it may have happened",
            step=2,
        )

        assert len(profile.facts) == 2
        assert profile.fact_by_id(fact_id(1)).status is FactStatus.CONFLICTING
        assert profile.fact_by_id(fact_id(2)).status is FactStatus.CONFLICTING
        assert profile.active_facts() == (), "neither side counts while unresolved"

    def test_conflict_is_open_and_records_both_facts(self) -> None:
        profile = self._contradicted_profile()
        conflict = profile.record_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="contradictory chemotherapy history",
            step=2,
        )
        assert conflict.is_open
        assert set(conflict.fact_ids) == {fact_id(1), fact_id(2)}
        assert profile.open_conflicts() == (conflict,)

    def test_recording_a_conflict_bumps_the_profile_version(self) -> None:
        profile = self._contradicted_profile()
        before = profile.profile_version
        profile.record_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="contradictory chemotherapy history",
            step=2,
        )
        assert profile.profile_version == before + 1

    def test_resolving_returns_the_facts_to_active(self) -> None:
        profile = self._contradicted_profile()
        conflict = profile.record_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="contradictory chemotherapy history",
            step=2,
        )
        resolved = profile.resolve_conflict(conflict.id, step=4, note="Patient confirmed chemo")

        assert resolved.status is ResolutionStatus.RESOLVED
        assert resolved.resolved_at_step == 4
        assert profile.fact_by_id(fact_id(1)).status is FactStatus.ACTIVE
        assert profile.open_conflicts() == ()

    def test_a_conflict_cannot_be_resolved_twice(self) -> None:
        profile = self._contradicted_profile()
        conflict = profile.record_conflict(
            concept="prior_treatment:chemotherapy",
            fact_ids=(fact_id(1), fact_id(2)),
            description="contradictory chemotherapy history",
            step=2,
        )
        profile.resolve_conflict(conflict.id, step=4)
        with pytest.raises(ValueError, match="already resolved"):
            profile.resolve_conflict(conflict.id, step=5)

    def test_conflict_over_an_unknown_fact_raises(self) -> None:
        profile = self._contradicted_profile()
        with pytest.raises(KeyError, match="unknown fact"):
            profile.record_conflict(
                concept="age",
                fact_ids=(fact_id(1), fact_id(99)),
                description="nonsense",
                step=2,
            )


class TestConflictModelInvariants:
    def test_a_conflict_needs_two_facts(self) -> None:
        with pytest.raises(ValidationError, match="at least two facts"):
            FactConflict(
                id=conflict_id(1),
                concept="age",
                fact_ids=(fact_id(1),),
                description="one is not a contradiction",
                created_at_step=0,
            )

    def test_a_conflict_cannot_cite_the_same_fact_twice(self) -> None:
        with pytest.raises(ValidationError, match="same fact twice"):
            FactConflict(
                id=conflict_id(1),
                concept="age",
                fact_ids=(fact_id(1), fact_id(1)),
                description="duplicated",
                created_at_step=0,
            )

    def test_resolved_conflict_must_record_when(self) -> None:
        with pytest.raises(ValidationError, match="must record resolved_at_step"):
            FactConflict(
                id=conflict_id(1),
                concept="age",
                fact_ids=(fact_id(1), fact_id(2)),
                description="resolved without a timestamp",
                status=ResolutionStatus.RESOLVED,
                created_at_step=0,
            )

    def test_open_conflict_cannot_record_a_resolution_step(self) -> None:
        with pytest.raises(ValidationError, match="cannot have resolved_at_step"):
            FactConflict(
                id=conflict_id(1),
                concept="age",
                fact_ids=(fact_id(1), fact_id(2)),
                description="open but timestamped",
                created_at_step=0,
                resolved_at_step=3,
            )


class TestKnowledgeGaps:
    def test_a_gap_records_why_the_absence_matters(self) -> None:
        gap = make_gap(
            concept="biomarker:her2",
            reason="required by three otherwise promising trials",
            impact=Impact.HIGH,
            related_trial_ids=("NCT00000001", "NCT00000002", "NCT00000003"),
        )
        assert gap.is_open
        assert gap.impact is Impact.HIGH
        assert len(gap.related_trial_ids) == 3

    def test_asking_is_recorded_without_resolving(self) -> None:
        gap = make_gap().marked_asked()
        assert gap.asked_before is True
        assert gap.is_open, "asking does not by itself produce an answer"

    def test_i_dont_know_leaves_the_gap_open_and_asked(self) -> None:
        """The patient answered. The answer was unknown.

        Structurally distinct from never having asked, so the agent knows not
        to ask again.
        """
        gap = make_gap().marked_asked()
        assert gap.asked_before and gap.status is ResolutionStatus.OPEN

    def test_resolution_records_the_facts_that_closed_it(self) -> None:
        gap = make_gap().resolved(step=3, fact_ids=(fact_id(5),))
        assert gap.status is ResolutionStatus.RESOLVED
        assert gap.resolved_at_step == 3
        assert gap.resolved_by_fact_ids == (fact_id(5),)
        assert not gap.is_open

    def test_resolved_gap_must_record_when(self) -> None:
        with pytest.raises(ValidationError, match="must record resolved_at_step"):
            KnowledgeGap(
                id=gap_id(1),
                concept="biomarker:her2",
                reason="needed",
                impact=Impact.HIGH,
                status=ResolutionStatus.RESOLVED,
                created_at_step=0,
            )

    def test_open_gap_cannot_record_a_resolution_step(self) -> None:
        with pytest.raises(ValidationError, match="cannot have resolved_at_step"):
            KnowledgeGap(
                id=gap_id(1),
                concept="biomarker:her2",
                reason="needed",
                impact=Impact.HIGH,
                created_at_step=0,
                resolved_at_step=2,
            )

    def test_a_gap_needs_a_reason(self) -> None:
        """'This field is null' is not a reason to interrogate a patient."""
        with pytest.raises(ValidationError):
            make_gap(reason="  ")
