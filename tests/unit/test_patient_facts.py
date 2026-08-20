"""Provenance, normalization vs inference, corrections, and profile versioning."""

from __future__ import annotations

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.patient import FactSource, FactStatus, PatientFact, PatientProfile
from pydantic import ValidationError

from tests.fixtures.builders import (
    fact_id,
    make_entailed_fact,
    make_fact,
    make_inferred_fact,
    make_uncertain_fact,
    turn_id,
)

pytestmark = pytest.mark.unit


class TestProvenanceInvariants:
    def test_uncertain_fact_cannot_claim_high_certainty(self) -> None:
        with pytest.raises(ValidationError, match="cannot have HIGH certainty"):
            make_fact(
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.HIGH,
                requires_confirmation=True,
            )

    def test_uncertain_fact_must_require_confirmation(self) -> None:
        with pytest.raises(ValidationError, match="must require confirmation"):
            make_fact(
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=False,
            )

    def test_inferred_fact_must_require_confirmation(self) -> None:
        """The patient did not say it, so it cannot stand unchallenged."""
        with pytest.raises(ValidationError, match="the patient did not say this"):
            make_fact(
                concept="metastatic",
                source_type=FactSource.MODEL_INFERENCE,
                certainty=ConfidenceLevel.MEDIUM,
                requires_confirmation=False,
            )

    def test_normalization_must_carry_a_normalized_value(self) -> None:
        with pytest.raises(ValidationError, match="must carry a normalized_value"):
            make_fact(source_type=FactSource.MODEL_NORMALIZATION, normalized_value=None)

    def test_fact_cannot_supersede_itself(self) -> None:
        with pytest.raises(ValidationError, match="cannot supersede itself"):
            make_fact(n=1, supersedes_fact_id=fact_id(1))

    def test_evidence_text_cannot_be_blank(self) -> None:
        with pytest.raises(ValidationError):
            make_fact(evidence_text="   ")

    def test_created_step_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            make_fact(step=-1)


class TestNormalizationVersusInference:
    """The distinction the specification calls out explicitly."""

    def test_sixty_becomes_age_60_by_normalization_not_inference(self) -> None:
        fact = make_fact(
            concept="age",
            value="sixty",
            normalized_value=60,
            source_type=FactSource.MODEL_NORMALIZATION,
            evidence_text="I'm sixty",
        )
        assert fact.source_type is FactSource.MODEL_NORMALIZATION
        assert fact.is_model_derived
        assert fact.requires_confirmation is False

    def test_an_entailed_restatement_keeps_the_patients_provenance(self) -> None:
        """"Spread to my liver" *is* metastatic disease, said in other words."""
        fact = make_entailed_fact()
        assert fact.source_type is FactSource.PATIENT_EXPLICIT
        assert fact.is_patient_asserted
        assert fact.requires_confirmation is False
        assert fact.evidence_text == "The cancer spread to my liver"

    def test_a_derived_clinical_label_is_inference_and_must_be_confirmed(self) -> None:
        """A formal stage the patient never gave is a separate conclusion."""
        fact = make_inferred_fact()
        assert fact.source_type is FactSource.MODEL_INFERENCE
        assert fact.requires_confirmation is True
        assert fact.inference_reason

    def test_an_inference_without_a_reason_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="record why the conclusion"):
            make_inferred_fact(inference_reason=None)

    def test_only_inferences_carry_an_inference_reason(self) -> None:
        with pytest.raises(ValidationError, match="only MODEL_INFERENCE"):
            make_fact(
                source_type=FactSource.PATIENT_EXPLICIT, inference_reason="should not be here"
            )

    def test_patient_asserted_sources_are_distinguished_from_derived(self) -> None:
        explicit = make_fact(source_type=FactSource.PATIENT_EXPLICIT)
        uncertain = make_uncertain_fact()
        normalized = make_fact(source_type=FactSource.MODEL_NORMALIZATION)

        assert explicit.is_patient_asserted
        assert uncertain.is_patient_asserted
        assert normalized.is_model_derived
        assert not normalized.is_patient_asserted


class TestFactImmutability:
    def test_a_fact_cannot_be_edited_in_place(self) -> None:
        fact = make_fact()
        with pytest.raises(ValidationError):
            fact.status = FactStatus.SUPERSEDED  # type: ignore[misc]

    def test_with_status_returns_a_revalidated_copy(self) -> None:
        fact = make_fact()
        superseded = fact.with_status(FactStatus.SUPERSEDED)

        assert fact.status is FactStatus.ACTIVE, "original must be untouched"
        assert superseded.status is FactStatus.SUPERSEDED
        assert superseded.id == fact.id
        assert superseded.evidence_text == fact.evidence_text


class TestProfileVersioning:
    def test_adding_a_fact_bumps_the_profile_version(self) -> None:
        profile = PatientProfile()
        assert profile.profile_version == 0

        profile.add_fact(make_fact(n=1))
        assert profile.profile_version == 1

        profile.add_fact(make_fact(n=2, concept="sex", value="female"))
        assert profile.profile_version == 2

    def test_duplicate_fact_ids_are_rejected(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        with pytest.raises(ValueError, match="duplicate fact id"):
            profile.add_fact(make_fact(n=1, concept="sex"))

    def test_add_fact_refuses_a_replacement(self) -> None:
        """Superseding has its own method so the old fact is always handled."""
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        replacement = make_fact(n=2, supersedes_fact_id=fact_id(1))

        with pytest.raises(ValueError, match="use supersede_fact"):
            profile.add_fact(replacement)


class TestCorrectionAndSupersession:
    """'I never had chemotherapy' followed by 'Actually, I completed it last year'."""

    @staticmethod
    def _profile_with_original() -> PatientProfile:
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
        return profile

    def test_correction_supersedes_without_deleting(self) -> None:
        profile = self._profile_with_original()
        correction = make_fact(
            n=2,
            concept="prior_treatment:chemotherapy",
            value="completed",
            normalized_value=True,
            source_type=FactSource.PATIENT_CORRECTION,
            evidence_text="Actually, I completed chemotherapy last year",
            supersedes_fact_id=fact_id(1),
            step=2,
        )
        profile.supersede_fact(fact_id(1), correction)

        old = profile.fact_by_id(fact_id(1))
        new = profile.fact_by_id(fact_id(2))

        assert old.status is FactStatus.SUPERSEDED
        assert not old.is_active
        assert new.status is FactStatus.ACTIVE
        assert new.supersedes_fact_id == fact_id(1)
        assert len(profile.facts) == 2, "the earlier statement is history, not garbage"

    def test_superseded_facts_are_excluded_from_active_facts(self) -> None:
        profile = self._profile_with_original()
        profile.supersede_fact(
            fact_id(1),
            make_fact(
                n=2,
                concept="prior_treatment:chemotherapy",
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id=fact_id(1),
            ),
        )
        active_ids = {fact.id for fact in profile.active_facts()}
        assert active_ids == {fact_id(2)}

    def test_supersession_bumps_the_profile_version(self) -> None:
        profile = self._profile_with_original()
        version_before = profile.profile_version
        profile.supersede_fact(
            fact_id(1),
            make_fact(
                n=2, source_type=FactSource.PATIENT_CORRECTION, supersedes_fact_id=fact_id(1)
            ),
        )
        assert profile.profile_version == version_before + 1

    def test_replacement_must_declare_what_it_supersedes(self) -> None:
        profile = self._profile_with_original()
        with pytest.raises(ValueError, match="must declare supersedes_fact_id"):
            profile.supersede_fact(fact_id(1), make_fact(n=2))

    def test_a_fact_cannot_be_superseded_twice(self) -> None:
        profile = self._profile_with_original()
        profile.supersede_fact(
            fact_id(1),
            make_fact(
                n=2, source_type=FactSource.PATIENT_CORRECTION, supersedes_fact_id=fact_id(1)
            ),
        )
        with pytest.raises(ValueError, match="already superseded"):
            profile.supersede_fact(
                fact_id(1),
                make_fact(
                    n=3, source_type=FactSource.PATIENT_CORRECTION, supersedes_fact_id=fact_id(1)
                ),
            )

    def test_superseding_an_unknown_fact_raises(self) -> None:
        profile = PatientProfile()
        with pytest.raises(KeyError, match="unknown fact"):
            profile.supersede_fact(
                fact_id(9),
                make_fact(
                    n=2, source_type=FactSource.PATIENT_CORRECTION, supersedes_fact_id=fact_id(9)
                ),
            )


class TestUnresolvedInferences:
    def test_unconfirmed_inferences_are_surfaced(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        profile.add_fact(make_inferred_fact(n=2))

        assert profile.unresolved_inferences == (fact_id(2),)

    def test_superseded_inferences_drop_out(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_inferred_fact(n=1))
        profile.supersede_fact(
            fact_id(1),
            make_fact(
                n=2,
                concept="metastatic",
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id=fact_id(1),
            ),
        )
        assert profile.unresolved_inferences == ()

    def test_unresolved_inferences_are_serialised(self) -> None:
        """Derived, but present in exports so a run snapshot is complete."""
        profile = PatientProfile()
        profile.add_fact(make_inferred_fact(n=1))
        assert profile.model_dump()["unresolved_inferences"] == (fact_id(1),)


class TestFactQueries:
    def test_facts_for_concept_filters_by_activity(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept="age"))
        profile.supersede_fact(
            fact_id(1),
            make_fact(
                n=2,
                concept="age",
                value="61",
                normalized_value=61,
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id=fact_id(1),
            ),
        )
        assert len(profile.facts_for_concept("age")) == 1
        assert len(profile.facts_for_concept("age", active_only=False)) == 2

    def test_unknown_fact_lookup_raises(self) -> None:
        with pytest.raises(KeyError, match="unknown fact"):
            PatientProfile().fact_by_id(fact_id(7))


class TestIdentifierTyping:
    def test_a_turn_id_is_not_accepted_as_a_fact_id(self) -> None:
        """Prefixed ID types catch cross-wiring at the boundary."""
        with pytest.raises(ValidationError):
            PatientFact(
                id=turn_id(1),  # wrong kind of identifier
                concept="age",
                value="60",
                normalized_value=60,
                source_type=FactSource.MODEL_NORMALIZATION,
                certainty=ConfidenceLevel.HIGH,
                evidence_text="I am 60",
                source_message_id=turn_id(1),
                created_at_step=0,
            )
