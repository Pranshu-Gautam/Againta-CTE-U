"""The reconciler treats model output as untrusted input."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from app.agent.model import ModelOutputError, ModelTransientError
from app.domain.patient import FactSource, PatientProfile
from app.patient.reconciler import ProfileReconciler, ReconcilerInput

from tests.fixtures.builders import make_fact, make_gap
from tests.fixtures.model_support import ScriptedModel, fact_payload, patch_payload
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.unit

MESSAGE = "I am a 60 year old woman and I think I had chemotherapy."


def request_for(
    message: str = MESSAGE, profile: PatientProfile | None = None, **kwargs: Any
) -> ReconcilerInput:
    return ReconcilerInput.for_message(message, profile or PatientProfile(), **kwargs)


def reconcile(  # type: ignore[no-untyped-def]
    model: ScriptedModel, request: ReconcilerInput | None = None
):
    return run_async(ProfileReconciler(model).reconcile(request or request_for()))


class TestHappyPath:
    def test_a_valid_patch_comes_back_parsed(self) -> None:
        model = ScriptedModel(
            patch_payload(
                add_facts=[fact_payload(evidence_text="I am a 60 year old woman")],
                summary="recorded age",
            )
        )
        result = reconcile(model)

        assert result.attempts == 1
        assert len(result.patch.add_facts) == 1
        assert result.patch.add_facts[0].concept == "age"
        assert result.changed_anything

    def test_an_empty_patch_is_a_normal_answer(self) -> None:
        """Most messages change nothing. That is not a failure."""
        result = reconcile(ScriptedModel(patch_payload()))
        assert result.patch.is_empty
        assert not result.changed_anything

    def test_usage_and_model_version_are_reported(self) -> None:
        result = reconcile(ScriptedModel(patch_payload()))
        assert result.input_tokens == 100
        assert result.output_tokens == 50
        assert result.model_version == "test-model/medium"

    def test_nothing_is_mutated_by_reconciling(self) -> None:
        """Producing a patch and applying one are separate steps."""
        profile = PatientProfile()
        profile.add_fact(make_fact())
        before = profile.model_dump_json()

        reconcile(
            ScriptedModel(
                patch_payload(add_facts=[fact_payload(evidence_text="I am a 60 year old woman")])
            ),
            request_for(profile=profile),
        )
        assert profile.model_dump_json() == before


class TestGroundingEnforcement:
    def test_a_fabricated_quote_is_rejected(self) -> None:
        """The cheapest guard against an invented diagnosis."""
        fabricated = patch_payload(
            add_facts=[
                fact_payload(
                    concept="biomarker:her2",
                    value="positive",
                    normalized_value="positive",
                    source_type="PATIENT_EXPLICIT",
                    evidence_text="my HER2 test came back positive",
                )
            ]
        )
        model = ScriptedModel(fabricated, fabricated, fabricated)

        with pytest.raises(ModelOutputError, match="not found in the patient's message"):
            reconcile(model)

    def test_one_bad_quote_rejects_the_whole_patch(self) -> None:
        """Atomicity again: no partial acceptance of a partly-invented answer."""
        mixed = patch_payload(
            add_facts=[
                fact_payload(evidence_text="I am a 60 year old woman"),
                fact_payload(concept="stage", value="IV", evidence_text="I have stage IV disease"),
            ]
        )
        model = ScriptedModel(mixed, mixed, mixed)
        with pytest.raises(ModelOutputError):
            reconcile(model)


class TestProvenanceEnforcement:
    def test_an_inference_without_a_reason_is_rejected(self) -> None:
        bad = patch_payload(
            add_facts=[
                fact_payload(
                    concept="stage",
                    value="IV",
                    normalized_value="IV",
                    source_type="MODEL_INFERENCE",
                    requires_confirmation=True,
                    inference_reason=None,
                    evidence_text="I think I had chemotherapy",
                )
            ]
        )
        with pytest.raises(ModelOutputError, match="provenance rules"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_an_uncertain_fact_claiming_high_certainty_is_rejected(self) -> None:
        bad = patch_payload(
            add_facts=[
                fact_payload(
                    source_type="PATIENT_UNCERTAIN",
                    certainty="HIGH",
                    requires_confirmation=True,
                    evidence_text="I think I had chemotherapy",
                )
            ]
        )
        with pytest.raises(ModelOutputError, match="provenance rules"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_an_unknown_carrying_a_value_is_rejected(self) -> None:
        """PATIENT_UNKNOWN means no candidate exists. A value contradicts that."""
        bad = patch_payload(
            add_facts=[
                fact_payload(
                    concept="stage",
                    value="2",
                    normalized_value="2",
                    source_type="PATIENT_UNKNOWN",
                    requires_confirmation=True,
                    evidence_text="I think I had chemotherapy",
                )
            ]
        )
        with pytest.raises(ModelOutputError, match="provenance rules"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_a_wellformed_unknown_is_accepted(self) -> None:
        good = patch_payload(
            add_facts=[
                fact_payload(
                    concept="stage",
                    value=None,
                    normalized_value=None,
                    source_type="PATIENT_UNKNOWN",
                    certainty="HIGH",
                    requires_confirmation=True,
                    evidence_text="I think I had chemotherapy",
                )
            ]
        )
        result = reconcile(ScriptedModel(good))
        fact = result.patch.add_facts[0]
        assert fact.source_type is FactSource.PATIENT_UNKNOWN
        assert fact.value is None


class TestReferenceChecking:
    def test_superseding_an_unrecorded_fact_is_rejected(self) -> None:
        bad = patch_payload(
            supersede_facts=[
                {
                    "fact_id": "fact_0000000000ff",
                    "replacement": fact_payload(evidence_text="I am a 60 year old woman"),
                }
            ]
        )
        with pytest.raises(ModelOutputError, match="not currently recorded"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_superseding_a_recorded_fact_is_accepted(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        good = patch_payload(
            supersede_facts=[
                {
                    "fact_id": "fact_000000000001",
                    "replacement": fact_payload(
                        value="61",
                        normalized_value=61,
                        source_type="PATIENT_CORRECTION",
                        evidence_text="I am a 60 year old woman",
                    ),
                }
            ]
        )
        result = reconcile(ScriptedModel(good), request_for(profile=profile))
        assert len(result.patch.supersede_facts) == 1

    def test_a_conflict_referencing_an_unknown_fact_is_rejected(self) -> None:
        bad = patch_payload(
            add_facts=[fact_payload(evidence_text="I am a 60 year old woman")],
            create_conflicts=[
                {
                    "concept": "age",
                    "existing_fact_ids": ["fact_0000000000ff"],
                    "new_fact_indexes": [0],
                    "description": "mismatch",
                }
            ],
        )
        with pytest.raises(ModelOutputError, match="not currently recorded"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_a_conflict_indexing_past_the_added_facts_is_rejected(self) -> None:
        bad = patch_payload(
            add_facts=[fact_payload(evidence_text="I am a 60 year old woman")],
            create_conflicts=[
                {
                    "concept": "age",
                    "existing_fact_ids": [],
                    "new_fact_indexes": [0, 3],
                    "description": "mismatch",
                }
            ],
        )
        with pytest.raises(ModelOutputError, match="does not add"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_resolving_a_conflict_that_is_not_open_is_rejected(self) -> None:
        bad = patch_payload(
            resolve_conflicts=[{"conflict_id": "conflict_0000000000aa", "note": None}]
        )
        with pytest.raises(ModelOutputError, match="not open"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_closing_a_question_that_is_not_open_is_rejected(self) -> None:
        bad = patch_payload(resolved_gap_ids=["gap_0000000000aa"])
        with pytest.raises(ModelOutputError, match="not open"):
            reconcile(ScriptedModel(bad, bad, bad))

    def test_closing_an_open_question_is_accepted(self) -> None:
        gap = make_gap(n=1)
        result = reconcile(
            ScriptedModel(patch_payload(resolved_gap_ids=[gap.id])),
            request_for(open_gaps=(gap,)),
        )
        assert result.patch.resolved_gap_ids == (gap.id,)


class TestBoundedRetries:
    def test_a_rejected_patch_is_retried_with_a_correction(self) -> None:
        bad = patch_payload(add_facts=[fact_payload(evidence_text="invented text")])
        good = patch_payload(add_facts=[fact_payload(evidence_text="I am a 60 year old woman")])
        model = ScriptedModel(bad, good)

        result = reconcile(model)

        assert result.attempts == 2
        assert model.call_count == 2
        assert "CORRECTION REQUIRED" in model.last_input

    def test_retries_are_bounded(self) -> None:
        bad = patch_payload(add_facts=[fact_payload(evidence_text="invented text")])
        model = ScriptedModel(bad, bad, bad)

        with pytest.raises(ModelOutputError):
            reconcile(model)
        assert model.call_count == 3, "three total attempts, not three extra ones"

    def test_the_attempt_budget_is_configurable(self) -> None:
        bad = patch_payload(add_facts=[fact_payload(evidence_text="invented text")])
        model = ScriptedModel(bad)

        with pytest.raises(ModelOutputError):
            run_async(ProfileReconciler(model, max_attempts=1).reconcile(request_for()))
        assert model.call_count == 1

    def test_malformed_json_shape_is_rejected(self) -> None:
        with pytest.raises(ModelOutputError, match="required shape"):
            reconcile(ScriptedModel({"nonsense": True}, {"nonsense": True}, {"nonsense": True}))

    def test_a_transient_provider_error_is_not_swallowed(self) -> None:
        """Retrying a rate limit is the runtime's job, not the reconciler's."""
        model = ScriptedModel(ModelTransientError("rate limited"))
        with pytest.raises(ModelTransientError):
            reconcile(model)

    def test_an_invalid_attempt_count_is_refused(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            ProfileReconciler(ScriptedModel(), max_attempts=0)


class TestDataMinimisation:
    """The reconciler sees the patient, not the search."""

    def test_the_input_carries_the_message_and_the_record(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1))
        model = ScriptedModel(patch_payload())
        reconcile(model, request_for(profile=profile))

        rendered = model.last_input
        assert MESSAGE in rendered
        assert "fact_000000000001" in rendered

    def test_the_input_carries_no_trial_or_budget_context(self) -> None:
        model = ScriptedModel(patch_payload())
        reconcile(model)

        rendered = model.last_input.lower()
        for leaked in ("nct", "trial", "budget", "search", "inspect"):
            assert leaked not in rendered, f"{leaked!r} reached the reconciler"

    def test_a_pending_question_is_included_when_there_is_one(self) -> None:
        model = ScriptedModel(patch_payload())
        reconcile(model, request_for(pending_question="Do you know your HER2 status?"))
        assert "HER2" in model.last_input

    def test_open_questions_are_listed_so_they_can_be_closed(self) -> None:
        gap = make_gap(n=1)
        model = ScriptedModel(patch_payload())
        reconcile(model, request_for(open_gaps=(gap,)))
        assert gap.id in model.last_input

    def test_superseded_facts_are_not_sent(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, value="60", normalized_value=60))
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
        model = ScriptedModel(patch_payload())
        reconcile(model, request_for(profile=profile))

        assert "fact_000000000002" in model.last_input
        assert "fact_000000000001" not in model.last_input

    def test_an_unknown_fact_renders_readably(self) -> None:
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1,
                concept="stage",
                value=None,
                normalized_value=None,
                source_type=FactSource.PATIENT_UNKNOWN,
                requires_confirmation=True,
            )
        )
        model = ScriptedModel(patch_payload())
        reconcile(model, request_for(profile=profile))
        assert "unknown" in model.last_input


class TestPromptContract:
    def test_the_instructions_state_the_provenance_rules(self) -> None:
        model = ScriptedModel(patch_payload())
        reconcile(model)
        instructions = model.last_instructions

        for rule in (
            "PATIENT_UNCERTAIN",
            "PATIENT_UNKNOWN",
            "MODEL_INFERENCE",
            "PATIENT_CORRECTION",
            "verbatim",
        ):
            assert rule in instructions

    def test_the_instructions_name_the_shared_concepts(self) -> None:
        """Screening reads these exact names; drift here breaks it silently."""
        from app.domain import concepts

        model = ScriptedModel(patch_payload())
        reconcile(model)

        for concept in (concepts.AGE, concepts.SEX, concepts.CONDITION,
                        concepts.TRAVEL_COUNTRIES):
            assert concept in model.last_instructions

    def test_the_schema_is_strict(self) -> None:
        model = ScriptedModel(patch_payload())
        reconcile(model)
        schema = model.calls[-1]["schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) >= {"add_facts", "supersede_facts", "summary"}


class TestConcurrencySafety:
    def test_two_reconciliations_do_not_share_state(self) -> None:
        async def run_both() -> tuple[int, int]:
            first = ProfileReconciler(
                ScriptedModel(patch_payload(add_facts=[fact_payload(evidence_text="I am 60")]))
            )
            second = ProfileReconciler(ScriptedModel(patch_payload()))
            results = await asyncio.gather(
                first.reconcile(request_for("I am 60")),
                second.reconcile(request_for("hello")),
            )
            return len(results[0].patch.add_facts), len(results[1].patch.add_facts)

        assert run_async(run_both()) == (1, 0)
