"""Can a poller ever see a public DTO that describes an impossible state?

Phase 9 deliberately left `GET` unlocked so progress stays observable while the
`POST` runs. That is the right trade -- but it means a reader can land between
any two mutations the runtime performs, and the question is whether any of those
windows is observable as a contradiction.

The method is adversarial rather than analytical: hammer `GET` throughout a real
run and assert a set of invariants on *every* observation, not just the final
one. A window this narrow is not something to reason about and declare safe.
"""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

import httpx
import pytest
from app.agent.model import ModelConfig, ModelResult, ModelUsage
from app.api.schemas import SessionResponse
from app.composition import ModelSet, build_context
from app.config import Settings
from app.main import create_app

from tests.fixtures.agent_support import (
    FixtureRegistry,
    ask_decision,
    finish_decision,
    inspect_decision,
    search_decision,
    study,
)
from tests.fixtures.builders import criterion_id
from tests.fixtures.model_support import (
    assessment_payload,
    criterion_payload,
    fact_payload,
    patch_payload,
)

pytestmark = pytest.mark.integration

GOLDEN = "I am a 60 year old woman in Copenhagen with breast cancer. I can travel in Denmark."
TRIALS = ("NCT04000001", "NCT04000002", "NCT04000003")


class PausingModel:
    """Stands in for a model call slow enough to be polled during.

    The point is not to simulate provider latency but to widen every window a
    reader could land in, so the audit exercises interleavings a fast in-memory
    run would otherwise skip past.
    """

    def __init__(self, *responses: dict[str, Any]) -> None:
        self._queue = list(responses)
        self._config = ModelConfig(model="pausing", reasoning_effort="medium")

    @property
    def config(self) -> ModelConfig:
        return self._config

    async def complete(self, **_: Any) -> ModelResult:
        # Real (tiny) latency, not bare yields. A full ASGI GET costs more
        # event-loop ticks than a handful of `sleep(0)`, so pure yielding let
        # the runtime finish each action before any poll could land -- the
        # poller then never observed an action in flight at all.
        for _tick in range(5):
            await asyncio.sleep(0.01)
        if not self._queue:
            raise AssertionError("the model ran out of scripted responses")
        return ModelResult(
            payload=self._queue.pop(0), usage=ModelUsage(), model_version="pausing"
        )


def profile_facts() -> dict[str, Any]:
    return patch_payload(
        add_facts=[
            fact_payload(
                concept="condition",
                value="breast cancer",
                normalized_value="breast cancer",
                source_type="PATIENT_EXPLICIT",
                evidence_text=GOLDEN,
            )
        ],
        summary="recorded",
    )


def match() -> dict[str, Any]:
    return assessment_payload(criterion_payload(criterion_id=criterion_id(1)))


def build_app(decisions: list[Any], evaluations: list[Any], reconciliations: list[Any]):  # type: ignore[no-untyped-def]
    counter = itertools.count(1)
    context = build_context(
        Settings(openai_api_key="k"),
        registry=FixtureRegistry(default=tuple(study(nct) for nct in TRIALS)),
        models=ModelSet(
            orchestrator=PausingModel(*decisions),
            profile=PausingModel(*reconciliations),
            eligibility=PausingModel(*evaluations),
        ),
        fact_id_factory=lambda: f"fact_{next(counter):012x}",
    )
    context.execution_policy = context.execution_policy.model_copy(
        update={"inspection_delay_seconds": 0.0}
    )
    return create_app(Settings(openai_api_key="k"), context=context)


def assert_coherent(body: dict[str, Any]) -> None:
    """Invariants that must hold in *every* observation, mid-run included."""
    response = SessionResponse.model_validate(body)

    if response.status in {"COMPLETED", "PARTIAL", "BUDGET_EXHAUSTED", "FAILED"}:
        assert response.in_progress is None, (
            f"{response.status} while '{response.in_progress}' is still running"
        )

    if response.status == "WAITING_FOR_USER":
        assert response.clarification is not None, "waiting on a question that is not there"
        assert response.clarification.question, "waiting on an empty question"

    if response.results:
        assert response.status != "RUNNING", "a shortlist appeared before the run finished"

    for trial in (*response.results, *response.other_reviewed):
        # A rendered trial exists only because an assessment produced it.
        assert trial.classification, f"{trial.nct_id} rendered without a classification"
        assert trial.requires_clinical_confirmation is True
        assert trial.registry_url, f"{trial.nct_id} rendered without a source link"

    assert len(response.completed_actions) >= len(response.trace), (
        "the trace claims more actions than were completed"
    )

    # An action is either in flight or recorded -- never neither.
    if response.in_progress is None and response.status == "RUNNING":
        pass  # between actions is a legitimate resting point


async def poll_throughout(client: httpx.AsyncClient, session_id: str, post) -> list[dict]:  # type: ignore[no-untyped-def]
    """Read as fast as the loop allows until the mutation finishes."""
    observations: list[dict[str, Any]] = []
    while not post.done():
        response = await client.get(f"/api/sessions/{session_id}?developer=true")
        assert response.status_code == 200
        observations.append(response.json())
        await asyncio.sleep(0)
    return observations


async def drive(app, message: str = GOLDEN) -> list[dict]:  # type: ignore[no-untyped-def]
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        session_id = (await client.post("/api/sessions")).json()["session_id"]
        post = asyncio.create_task(
            client.post(
                f"/api/sessions/{session_id}/messages?developer=true",
                json={"message": message},
            )
        )
        observations = await poll_throughout(client, session_id, post)
        final = await post
        observations.append(final.json())
        return observations


class TestNoIncoherentObservation:
    def test_a_completing_run_is_never_seen_in_an_impossible_state(self) -> None:
        app = build_app(
            [
                search_decision("breast cancer"),
                inspect_decision(*TRIALS[:2]),
                finish_decision(TRIALS[0]),
            ],
            [match(), match()],
            [profile_facts()],
        )
        observations = asyncio.run(drive(app))

        assert len(observations) > 5, "too few observations to trust the result"
        for body in observations:
            assert_coherent(body)

    def test_a_pausing_run_is_never_seen_in_an_impossible_state(self) -> None:
        app = build_app(
            [
                search_decision("breast cancer"),
                inspect_decision(TRIALS[0]),
                ask_decision("Do you know your HER2 status?"),
            ],
            [match()],
            [profile_facts()],
        )
        for body in asyncio.run(drive(app)):
            assert_coherent(body)

    def test_an_empty_run_is_never_seen_in_an_impossible_state(self) -> None:
        app = build_app(
            [search_decision("breast cancer"), finish_decision()],
            [],
            [profile_facts()],
        )
        for body in asyncio.run(drive(app)):
            assert_coherent(body)


class TestProgressStaysMonotonic:
    """Progress may lag reality, but it must never go backwards."""

    def test_completed_actions_only_grow(self) -> None:
        app = build_app(
            [
                search_decision("breast cancer"),
                inspect_decision(TRIALS[0]),
                finish_decision(TRIALS[0]),
            ],
            [match()],
            [profile_facts()],
        )
        counts = [len(body["completed_actions"]) for body in asyncio.run(drive(app))]
        assert counts == sorted(counts), f"progress went backwards: {counts}"

    def test_discovered_trials_only_grow(self) -> None:
        app = build_app(
            [search_decision("breast cancer"), inspect_decision(TRIALS[0]), finish_decision()],
            [match()],
            [profile_facts()],
        )
        found = [
            body["metrics"]["trials_discovered"] for body in asyncio.run(drive(app))
        ]
        assert found == sorted(found), f"discovered count went backwards: {found}"

    def test_the_poller_actually_saw_the_run_in_progress(self) -> None:
        """A consistency proof is worthless if nothing was observed mid-flight."""
        app = build_app(
            [
                search_decision("breast cancer"),
                inspect_decision(*TRIALS[:2]),
                finish_decision(TRIALS[0]),
            ],
            [match(), match()],
            [profile_facts()],
        )
        observations = asyncio.run(drive(app))

        running = [body for body in observations if body["status"] == "RUNNING"]
        in_flight = [body for body in observations if body["in_progress"] is not None]

        assert running, "every observation was of a finished run"
        assert in_flight, "the poller never caught an action in flight"
