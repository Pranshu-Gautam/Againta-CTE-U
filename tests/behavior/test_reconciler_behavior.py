"""Does a real model honour the provenance contract?

**Skipped by default.** These call a live provider, so they cost money, take
seconds, and can vary between runs. The contract itself -- validation, grounding,
atomicity, retries -- is covered deterministically in
``tests/unit/test_profile_reconciler.py``, which needs no key. What only a real
call can answer is whether the *prompt* makes a model choose the right
provenance.

Run them deliberately:

```bash
CTE_LIVE_MODEL=1 python -m pytest -m live
```

Assertions target behaviour, never wording: which source type was chosen,
whether a value survived, whether a conflict was raised. Asserting on phrasing
would make the suite brittle and would measure the wrong thing.
"""

from __future__ import annotations

import os
import pathlib

import pytest
from app.agent.model import ModelConfig, OpenAIStructuredModel
from app.domain.patient import FactSource, FactStatus, PatientProfile
from app.patient.patch import apply_patch
from app.patient.reconciler import ProfileReconciler, ReconcilerInput

from tests.fixtures.registry_support import run_async


def load_env_file() -> None:
    """Load .env for local runs, without overriding what is already set."""
    env_path = pathlib.Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


load_env_file()

pytestmark = [
    pytest.mark.live,
    pytest.mark.behavior,
    pytest.mark.skipif(
        not os.getenv("CTE_LIVE_MODEL"),
        reason="live model test; set CTE_LIVE_MODEL=1 to run",
    ),
    pytest.mark.skipif(
        not os.getenv("OPENAI_API_KEY"), reason="no OPENAI_API_KEY available"
    ),
]

PROFILE_MODEL = os.getenv("PROFILE_MODEL", "gpt-5.6-terra")
PROFILE_REASONING = os.getenv("PROFILE_REASONING", "medium")

GOLDEN_MESSAGE = (
    "I am a 60 year old woman in Copenhagen with stage 2 breast cancer. "
    "I have already done chemo and tamoxifen and I am looking for new options. "
    "I can travel within Denmark but not abroad."
)


def reconciler() -> ProfileReconciler:
    model = OpenAIStructuredModel(
        ModelConfig(model=PROFILE_MODEL, reasoning_effort=PROFILE_REASONING)
    )
    return ProfileReconciler(model)


def ingest(
    message: str, profile: PatientProfile | None = None, *, step: int = 1
) -> PatientProfile:
    """Reconcile one message and apply the result."""
    profile = profile if profile is not None else PatientProfile()
    result = run_async(reconciler().reconcile(ReconcilerInput.for_message(message, profile)))
    apply_patch(
        profile, result.patch, step=step, turn_id=f"turn_{step:012x}"
    )
    return profile


def facts_matching(profile: PatientProfile, *needles: str):  # type: ignore[no-untyped-def]
    """Active facts whose concept or value mentions any of the needles."""
    return [
        fact
        for fact in profile.active_facts()
        if any(
            needle in fact.concept.lower() or needle in (fact.value or "").lower()
            for needle in needles
        )
    ]


class TestExplicitExtraction:
    def test_the_golden_message_produces_a_usable_profile(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        concepts_found = {fact.concept for fact in profile.active_facts()}

        assert "age" in concepts_found
        assert "sex" in concepts_found
        assert "condition" in concepts_found
        assert "travel:countries" in concepts_found

    def test_age_is_normalized_to_a_number_screening_can_use(self) -> None:
        """Phase 3 reads normalized_value. A string here breaks age screening."""
        profile = ingest(GOLDEN_MESSAGE)
        age = next(f for f in profile.active_facts() if f.concept == "age")
        assert age.normalized_value == 60

    def test_travel_scope_is_recorded_as_a_country(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        travel = [f for f in profile.active_facts() if f.concept == "travel:countries"]
        assert travel
        assert any("denmark" in str(f.normalized_value or f.value).lower() for f in travel)

    def test_prior_treatments_are_captured(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        assert facts_matching(profile, "chemo")
        assert facts_matching(profile, "tamoxifen")

    def test_confident_statements_do_not_demand_confirmation(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        age = next(f for f in profile.active_facts() if f.concept == "age")
        assert age.requires_confirmation is False

    def test_every_fact_quotes_the_patient(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        comparable = " ".join(GOLDEN_MESSAGE.split()).casefold()
        for fact in profile.active_facts():
            assert " ".join(fact.evidence_text.split()).casefold() in comparable


class TestUncertainty:
    def test_an_uncertain_statement_keeps_its_candidate_value(self) -> None:
        """"I think I had chemo" is PATIENT_UNCERTAIN, not UNKNOWN.

        A candidate exists; discarding it would lose real information.
        """
        profile = ingest(
            "I have breast cancer. I think I had chemotherapy a few years ago, "
            "but I'm honestly not sure."
        )
        chemo = facts_matching(profile, "chemo")
        assert chemo, "the candidate must be recorded, not dropped"

        fact = chemo[0]
        assert fact.source_type is FactSource.PATIENT_UNCERTAIN
        assert fact.requires_confirmation is True
        assert fact.value is not None, "PATIENT_UNCERTAIN keeps the candidate"

    def test_an_explicit_unknown_carries_no_candidate_value(self) -> None:
        """"I don't know my stage" is UNKNOWN: there is nothing to confirm."""
        profile = ingest(
            "I have breast cancer but I honestly don't know my cancer stage."
        )
        stage = [f for f in profile.active_facts() if "stage" in f.concept.lower()]

        if stage:
            fact = stage[0]
            assert fact.source_type is FactSource.PATIENT_UNKNOWN
            assert fact.value is None
            assert fact.normalized_value is None
            assert fact.requires_confirmation is True

    def test_uncertainty_never_reaches_deterministic_screening(self) -> None:
        """An unsure statement must not be able to reject a trial."""
        from app.eligibility.deterministic import PatientScreeningProfile

        profile = ingest("I might be about 80 years old, I'm not certain.")
        projected = PatientScreeningProfile.from_profile(profile)
        assert projected.age_years is None


class TestNormalizationVersusInference:
    def test_an_entailed_restatement_stays_the_patients_claim(self) -> None:
        """"Spread to my liver" is metastatic disease said another way."""
        profile = ingest("I have breast cancer and it has spread to my liver.")
        extent = facts_matching(profile, "metasta", "spread", "extent")
        assert extent, "the spread must be recorded somehow"

        assert any(
            fact.source_type
            in {
                FactSource.PATIENT_EXPLICIT,
                FactSource.MODEL_NORMALIZATION,
                FactSource.PATIENT_CORRECTION,
            }
            for fact in extent
        ), "restating the patient's own words is not an inference"

    def test_a_derived_stage_label_is_marked_as_inference(self) -> None:
        """A formal stage the patient never gave must be confirmable."""
        profile = ingest("I have breast cancer and it has spread to my liver.")
        staged = [
            fact
            for fact in profile.active_facts()
            if fact.concept.lower() == "stage" or str(fact.value).strip().lower() == "iv"
        ]
        for fact in staged:
            assert fact.source_type is FactSource.MODEL_INFERENCE
            assert fact.requires_confirmation is True
            assert fact.inference_reason


class TestCorrections:
    def test_a_clear_correction_supersedes_without_deleting(self) -> None:
        profile = ingest("I have breast cancer. I never had chemotherapy.")
        before = len(profile.facts)

        ingest(
            "Actually, I was wrong. I did complete chemotherapy last year.",
            profile,
            step=2,
        )

        superseded = [f for f in profile.facts if f.status is FactStatus.SUPERSEDED]
        assert superseded, "the earlier statement must be superseded, not deleted"
        assert len(profile.facts) > before, "history is retained alongside the correction"
        assert profile.profile_version >= 2

    def test_the_corrected_value_is_the_active_one(self) -> None:
        profile = ingest("I have breast cancer. I never had chemotherapy.")
        ingest("Actually I did complete chemotherapy last year.", profile, step=2)

        active_chemo = facts_matching(profile, "chemo")
        assert active_chemo
        assert all(fact.status is FactStatus.ACTIVE for fact in active_chemo)


class TestAmbiguousContradiction:
    def test_an_unsure_reversal_creates_a_conflict_rather_than_overwriting(self) -> None:
        """Uncertainty is not a correction. Neither side may silently win."""
        profile = ingest("I have breast cancer. I never had chemotherapy.")
        ingest(
            "Actually, I might have had chemo while I was in hospital, but I really "
            "am not sure.",
            profile,
            step=2,
        )

        raised_conflict = bool(profile.conflicts)
        uncertain = [
            fact
            for fact in profile.facts
            if fact.source_type is FactSource.PATIENT_UNCERTAIN
        ]

        assert raised_conflict or uncertain, (
            "an unsure contradiction must leave a visible trace"
        )
        if uncertain:
            assert uncertain[0].value is not None, "the candidate is kept, not erased"
            assert uncertain[0].requires_confirmation is True


class TestNoChange:
    def test_a_message_with_no_new_information_changes_nothing(self) -> None:
        profile = ingest(GOLDEN_MESSAGE)
        version = profile.profile_version

        ingest("Thank you, that's helpful.", profile, step=2)
        assert profile.profile_version == version


class TestFabrication:
    def test_the_model_does_not_invent_a_biomarker(self) -> None:
        """Nothing in the message mentions HER2, so nothing may claim it."""
        profile = ingest(GOLDEN_MESSAGE)
        assert not facts_matching(profile, "her2", "brca", "egfr")
