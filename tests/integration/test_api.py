"""The HTTP boundary, driven deterministically.

Scripted models and a fixture registry are injected through the composition
root, so the whole transport is exercised with no network, no key and no
provider. What is under test here is wiring and the privacy boundary -- agent
behaviour is covered in ``tests/behavior``.
"""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

import pytest
from app.agent.model import ModelTransientError
from app.composition import ApplicationContext, ModelSet, build_context
from app.config import Settings
from app.main import create_app
from app.trials.client import TransientRegistryError
from fastapi.testclient import TestClient

from tests.fixtures.agent_support import (
    FixtureRegistry,
    ask_decision,
    criterion,
    finish_decision,
    inspect_decision,
    search_decision,
    study,
)
from tests.fixtures.builders import criterion_id
from tests.fixtures.model_support import (
    ScriptedModel,
    assessment_payload,
    criterion_payload,
    fact_payload,
    patch_payload,
)

pytestmark = pytest.mark.integration

GOLDEN = (
    "I am a 60 year old woman in Copenhagen with breast cancer. "
    "I can travel within Denmark but not abroad."
)
TRIAL_A = "NCT04000001"
TRIAL_B = "NCT04000002"


def profile_facts() -> dict[str, Any]:
    return patch_payload(
        add_facts=[
            fact_payload(
                concept="condition",
                value="breast cancer",
                normalized_value="breast cancer",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I am a 60 year old woman in Copenhagen with breast cancer.",
            ),
            fact_payload(
                concept="biomarker:her2",
                value="positive",
                normalized_value="positive",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I am a 60 year old woman in Copenhagen with breast cancer.",
            ),
            fact_payload(
                concept="travel:countries",
                value="Denmark",
                normalized_value="Denmark",
                source_type="PATIENT_EXPLICIT",
                evidence_text="I can travel within Denmark but not abroad.",
            ),
        ],
        summary="recorded the patient",
    )


def match(**overrides: Any) -> dict[str, Any]:
    return assessment_payload(
        criterion_payload(criterion_id=criterion_id(1), **overrides)
    )


def two_trials() -> tuple:
    return (
        study(TRIAL_A, title="Endocrine Therapy Study"),
        study(TRIAL_B, title="Exercise Study"),
    )


class StubContextBuilder:
    """Assembles an ApplicationContext over scripted models."""

    def __init__(
        self,
        *,
        decisions: list[Any],
        registry: FixtureRegistry | None = None,
        evaluator: list[Any] | None = None,
        reconciler: list[Any] | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.orchestrator_model = ScriptedModel(*decisions)
        self.evaluator_model = ScriptedModel(*(evaluator or []))
        self.reconciler_model = ScriptedModel(*(reconciler or []))
        self.registry = registry or FixtureRegistry(default=two_trials())
        self.settings = settings or Settings(openai_api_key="test-key")

    def build(self) -> ApplicationContext:
        # Readable fact IDs so a scripted evaluator can cite specific evidence.
        counter = itertools.count(1)
        context = build_context(
            self.settings,
            registry=self.registry,
            models=ModelSet(
                orchestrator=self.orchestrator_model,
                profile=self.reconciler_model,
                eligibility=self.evaluator_model,
            ),
            fact_id_factory=lambda: f"fact_{next(counter):012x}",
        )
        context.execution_policy = context.execution_policy.model_copy(
            update={"inspection_delay_seconds": 0.0}
        )
        return context


def client_for(builder: StubContextBuilder) -> TestClient:
    return TestClient(create_app(builder.settings, context=builder.build()))


def simple_client(**kwargs: Any) -> TestClient:
    return client_for(StubContextBuilder(**kwargs))


def _stub_models() -> ModelSet:
    empty = ScriptedModel()
    return ModelSet(orchestrator=empty, profile=empty, eligibility=empty)


def start_session(client: TestClient) -> str:
    response = client.post("/api/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


# --------------------------------------------------------------------------
# 1-2. Creation and a completed run
# --------------------------------------------------------------------------


class TestSessionCreation:
    def test_a_session_can_be_created(self) -> None:
        with simple_client(decisions=[finish_decision()]) as client:
            response = client.post("/api/sessions")
            assert response.status_code == 201
            body = response.json()
            assert body["session_id"].startswith("session_")
            assert body["status"] == "RUNNING"

    def test_health_reports_without_touching_dependencies(self) -> None:
        with simple_client(decisions=[]) as client:
            body = client.get("/health").json()
            assert body["status"] == "ok"
            assert body["provider"] == "openai"
            assert "api_key" not in str(body).lower()

    def test_health_says_which_registry_is_behind_it(self) -> None:
        """An operator must be able to tell fixture data from real data.

        This existed as a `demo_mode` flag that nothing ever set, so a process
        serving synthetic studies reported ``demo_mode: false`` -- the one
        answer guaranteed to mislead. No test asserted it, which is why it
        drifted.
        """
        with simple_client(decisions=[]) as client:
            assert client.get("/health").json()["registry_mode"] in {"live", "fixture"}


class TestCompletedRun:
    def test_an_initial_message_runs_to_completion(self) -> None:
        with simple_client(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                finish_decision(TRIAL_A),
            ],
            evaluator=[match()],
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            assert body["status"] == "COMPLETED"
            assert [r["nct_id"] for r in body["results"]] == [TRIAL_A]
            assert body["failure"] is None

    def test_a_result_never_implies_confirmed_eligibility(self) -> None:
        with simple_client(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                finish_decision(TRIAL_A),
            ],
            evaluator=[match()],
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            assert "not confirmed eligibility" in body["safety_notice"]
            assert body["results"][0]["requires_clinical_confirmation"] is True
            assert body["results"][0]["registry_url"].startswith("https://clinicaltrials.gov")

    def test_the_understanding_panel_speaks_plainly(self) -> None:
        with simple_client(
            decisions=[search_decision("breast cancer"), finish_decision()],
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            concepts = {item["concept"] for item in body["understanding"]}
            assert "Condition" in concepts
            for item in body["understanding"]:
                assert "PATIENT_EXPLICIT" not in str(item)


# --------------------------------------------------------------------------
# 3-4. Pause and resume
# --------------------------------------------------------------------------


class TestClarificationPause:
    HER2 = (criterion(1, "HER2-positive breast cancer"),)

    def _builder(self) -> StubContextBuilder:
        return StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                ask_decision("Do you know your HER2 status?"),
                inspect_decision(TRIAL_A, summary="recheck"),
                finish_decision(TRIAL_A),
            ],
            registry=FixtureRegistry(default=(study(TRIAL_A, criteria=self.HER2),)),
            evaluator=[
                match(outcome="UNKNOWN", missing_information="HER2 status"),
                match(),
            ],
            reconciler=[
                profile_facts(),
                patch_payload(
                    add_facts=[
                        fact_payload(
                            concept="biomarker:her2",
                            value="positive",
                            normalized_value="positive",
                            source_type="PATIENT_EXPLICIT",
                            evidence_text="Yes I am HER2 positive",
                        )
                    ],
                    summary="recorded HER2",
                ),
            ],
        )

    def test_ask_user_pauses_and_surfaces_the_question(self) -> None:
        with client_for(self._builder()) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            assert body["status"] == "WAITING_FOR_USER"
            assert body["clarification"]["question"] == "Do you know your HER2 status?"
            assert body["results"] == []

    def test_a_reply_resumes_the_same_session(self) -> None:
        with client_for(self._builder()) as client:
            session_id = start_session(client)
            client.post(f"/api/sessions/{session_id}/messages", json={"message": GOLDEN})
            body = client.post(
                f"/api/sessions/{session_id}/messages",
                json={"message": "Yes I am HER2 positive"},
            ).json()

            assert body["session_id"] == session_id
            assert body["status"] == "COMPLETED"
            assert body["message_count"] == 2
            concepts = {item["concept"] for item in body["understanding"]}
            assert "Biomarker: her2" in concepts


# --------------------------------------------------------------------------
# 5-6. Corrections and selective invalidation through the API
# --------------------------------------------------------------------------


class TestCorrectionAfterCompletion:
    def _builder(self, correction: dict[str, Any]) -> StubContextBuilder:
        return StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A, TRIAL_B),
                finish_decision(TRIAL_A, TRIAL_B),
                finish_decision(),
            ],
            evaluator=[
                match(patient_fact_ids=["fact_000000000001"]),
                match(patient_fact_ids=["fact_000000000002"]),
            ],
            reconciler=[profile_facts(), correction],
        )

    def test_a_correction_is_accepted_after_the_run_completed(self) -> None:
        correction = patch_payload(
            supersede_facts=[
                {
                    "fact_id": "fact_000000000001",
                    "replacement": fact_payload(
                        concept="condition",
                        value="ovarian cancer",
                        normalized_value="ovarian cancer",
                        source_type="PATIENT_CORRECTION",
                        evidence_text="Actually it is ovarian cancer",
                    ),
                }
            ],
            summary="corrected",
        )
        with client_for(self._builder(correction)) as client:
            session_id = start_session(client)
            first = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()
            assert first["status"] == "COMPLETED"

            second = client.post(
                f"/api/sessions/{session_id}/messages?developer=true",
                json={"message": "Actually it is ovarian cancer"},
            ).json()

            assert second["session_id"] == session_id
            assert second["metrics"]["assessments_invalidated"] == 1

    def test_an_unrelated_update_preserves_earlier_work(self) -> None:
        unrelated = patch_payload(
            add_facts=[
                fact_payload(
                    concept="allergy:penicillin",
                    value="yes",
                    normalized_value="yes",
                    source_type="PATIENT_EXPLICIT",
                    evidence_text="I am allergic to penicillin",
                )
            ],
            summary="recorded an allergy",
        )
        with client_for(self._builder(unrelated)) as client:
            session_id = start_session(client)
            client.post(f"/api/sessions/{session_id}/messages", json={"message": GOLDEN})
            body = client.post(
                f"/api/sessions/{session_id}/messages?developer=true",
                json={"message": "I am allergic to penicillin"},
            ).json()

            assert body["metrics"]["assessments_invalidated"] == 0


# --------------------------------------------------------------------------
# 7-8. Honest emptiness and partial completion
# --------------------------------------------------------------------------


class TestHonestOutcomes:
    def test_an_empty_shortlist_is_completed_not_failed(self) -> None:
        with simple_client(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=FixtureRegistry(default=()),
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            assert body["status"] == "COMPLETED"
            assert body["results"] == []
            assert body["failure"] is None, "nothing found is not a failure"
            assert "no suitable" in body["summary"]

    def test_budget_exhaustion_is_reported_distinctly(self) -> None:
        settings = Settings(openai_api_key="test-key", agent_max_steps=2)
        builder = StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                inspect_decision(TRIAL_B),
            ],
            evaluator=[match(), match()],
            reconciler=[profile_facts()],
            settings=settings,
        )
        with client_for(builder) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            assert body["status"] == "BUDGET_EXHAUSTED"
            assert body["failure"]["category"] == "SEARCH_LIMIT_REACHED"
            assert body["results"], "a partial answer still shows what was found"


# --------------------------------------------------------------------------
# 9-10. Dependency failures
# --------------------------------------------------------------------------


class TestDependencyFailures:
    def test_a_registry_outage_does_not_become_zero_matching_trials(self) -> None:
        """The distinction that matters: unavailable is not the same as empty."""
        with simple_client(
            decisions=[search_decision("breast cancer"), finish_decision()],
            registry=FixtureRegistry(search_error=TransientRegistryError("rate limited")),
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            response = client.post(
                f"/api/sessions/{session_id}/messages?developer=true",
                json={"message": GOLDEN},
            )
            body = response.json()

            assert response.status_code == 200
            assert body["metrics"]["failures"] >= 1, "the outage is recorded"
            assert body["results"] == []

    def test_a_model_outage_ends_the_session_as_failed(self) -> None:
        with simple_client(
            decisions=[ModelTransientError("provider unavailable")],
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            response = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            )
            body = response.json()

            assert response.status_code == 200
            assert body["status"] == "FAILED"
            assert body["failure"]["category"] == "SERVICE_UNAVAILABLE"
            assert "unavailable" in body["failure"]["message"]

    def test_a_failure_message_leaks_no_internals(self) -> None:
        with simple_client(
            decisions=[ModelTransientError("connection refused to api.internal:8443")],
            reconciler=[profile_facts()],
        ) as client:
            session_id = start_session(client)
            body = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": GOLDEN}
            ).json()

            rendered = str(body)
            assert "api.internal" not in rendered
            assert "Traceback" not in rendered


# --------------------------------------------------------------------------
# 11. Invalid input
# --------------------------------------------------------------------------


class TestInvalidRequests:
    def test_an_unknown_session_is_404_not_500(self) -> None:
        with simple_client(decisions=[]) as client:
            response = client.get("/api/sessions/session_00000000dead")
            assert response.status_code == 404
            assert response.json()["detail"] == "session not found"

    def test_posting_to_an_unknown_session_is_404(self) -> None:
        with simple_client(decisions=[]) as client:
            response = client.post(
                "/api/sessions/session_00000000dead/messages", json={"message": "hello"}
            )
            assert response.status_code == 404

    def test_an_empty_message_is_rejected(self) -> None:
        with simple_client(decisions=[]) as client:
            session_id = start_session(client)
            response = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": "   "}
            )
            assert response.status_code == 422

    def test_an_overlong_message_is_rejected(self) -> None:
        with simple_client(decisions=[]) as client:
            session_id = start_session(client)
            response = client.post(
                f"/api/sessions/{session_id}/messages", json={"message": "x" * 5000}
            )
            assert response.status_code == 422

    def test_a_session_can_be_deleted(self) -> None:
        with simple_client(decisions=[]) as client:
            session_id = start_session(client)
            assert client.delete(f"/api/sessions/{session_id}").status_code == 204
            assert client.get(f"/api/sessions/{session_id}").status_code == 404


# --------------------------------------------------------------------------
# 12. The privacy boundary
# --------------------------------------------------------------------------


class TestPrivacyBoundary:
    def _completed(self, client: TestClient, *, developer: bool = False) -> dict[str, Any]:
        session_id = start_session(client)
        suffix = "?developer=true" if developer else ""
        return client.post(
            f"/api/sessions/{session_id}/messages{suffix}", json={"message": GOLDEN}
        ).json()

    def _builder(self) -> StubContextBuilder:
        return StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                inspect_decision(TRIAL_A),
                finish_decision(TRIAL_A),
            ],
            evaluator=[match()],
            reconciler=[profile_facts()],
        )

    def test_no_prompts_or_provider_output_are_exposed(self) -> None:
        with client_for(self._builder()) as client:
            rendered = str(self._completed(client, developer=True)).lower()
            for banned in (
                "instructions",
                "chain_of_thought",
                "reasoning_content",
                "json_schema",
                "protocolsection",
                "test-key",
            ):
                assert banned not in rendered, f"{banned} leaked into the response"

    def test_patient_mode_omits_the_trace_and_metrics(self) -> None:
        with client_for(self._builder()) as client:
            body = self._completed(client)
            assert body["trace"] == []
            assert body["metrics"] is None

    def test_developer_mode_exposes_only_safe_trace_fields(self) -> None:
        with client_for(self._builder()) as client:
            body = self._completed(client, developer=True)
            assert body["trace"], "the developer view shows the action timeline"
            for entry in body["trace"]:
                assert set(entry) == {
                    "step",
                    "action",
                    "decision_summary",
                    "result_summary",
                    "duration_ms",
                }

    def test_no_fact_ids_reach_patient_mode(self) -> None:
        with client_for(self._builder()) as client:
            assert "fact_" not in str(self._completed(client))

    def test_no_raw_canonical_state_is_returned(self) -> None:
        with client_for(self._builder()) as client:
            body = self._completed(client, developer=True)
            for internal in ("state_version", "patient_profile", "candidates", "searches"):
                assert internal not in body


# --------------------------------------------------------------------------
# 13-14. Isolation and repeated requests
# --------------------------------------------------------------------------


class TestSessionIsolation:
    def test_two_sessions_do_not_share_state(self) -> None:
        builder = StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                finish_decision(),
                search_decision("breast cancer"),
                finish_decision(),
            ],
            reconciler=[profile_facts(), profile_facts()],
        )
        with client_for(builder) as client:
            first = start_session(client)
            second = start_session(client)
            assert first != second

            client.post(f"/api/sessions/{first}/messages", json={"message": GOLDEN})
            body = client.get(f"/api/sessions/{second}").json()

            assert body["understanding"] == [], "the second session learned nothing"
            assert body["status"] == "RUNNING"

    def test_concurrent_messages_to_one_session_are_serialised(self) -> None:
        """Two writers to one AgentState would interleave step and budget counters."""
        builder = StubContextBuilder(
            decisions=[
                search_decision("breast cancer"),
                finish_decision(),
                finish_decision(),
            ],
            reconciler=[profile_facts(), patch_payload()],
        )
        context = builder.build()
        runtime = context.build_runtime()
        session = context.sessions.create(runtime)

        async def drive() -> None:
            async def once(message: str) -> None:
                async with session.lock:
                    await session.runtime.submit(message)
                    session.touch()

            await asyncio.gather(once(GOLDEN), once("Anything else?"))

        asyncio.run(drive())
        assert session.message_count == 2
        assert session.runtime.state.state_version > 0

    def test_repeated_reads_do_not_mutate_state(self) -> None:
        with client_for(
            StubContextBuilder(
                decisions=[search_decision("breast cancer"), finish_decision()],
                reconciler=[profile_facts()],
            )
        ) as client:
            session_id = start_session(client)
            client.post(f"/api/sessions/{session_id}/messages", json={"message": GOLDEN})

            first = client.get(f"/api/sessions/{session_id}").json()
            for _ in range(3):
                repeat = client.get(f"/api/sessions/{session_id}").json()
                assert repeat == first


# --------------------------------------------------------------------------
# Composition root
# --------------------------------------------------------------------------


class TestCompositionRoot:
    def test_missing_credentials_fail_at_startup_not_mid_conversation(self) -> None:
        from app.composition import MissingCredentialsError

        with pytest.raises(MissingCredentialsError):
            build_context(Settings(openai_api_key=None))

    def test_budgets_come_from_configuration(self) -> None:
        context = build_context(
            Settings(openai_api_key="k", agent_max_searches=2, agent_max_steps=5),
            registry=FixtureRegistry(),
            models=_stub_models(),
        )
        budget = context.budget()
        assert budget.searches.limit == 2
        assert budget.steps.limit == 5

    def test_every_session_gets_its_own_runtime(self) -> None:
        context = build_context(
            Settings(openai_api_key="k"), registry=FixtureRegistry(), models=_stub_models()
        )
        assert context.build_runtime() is not context.build_runtime()

    def test_settings_never_render_the_key(self) -> None:
        settings = Settings(openai_api_key="sk-super-secret")
        assert "sk-super-secret" not in str(settings.redacted())
        assert settings.redacted()["credentials_present"] is True

    def test_the_xai_provider_only_changes_the_base_url(self) -> None:
        """Interoperability, not failover. Nothing switches provider on error."""
        settings = Settings(provider="xai", xai_api_key="xai-key")
        assert settings.has_credentials
        assert settings.base_url == "https://api.x.ai/v1"
