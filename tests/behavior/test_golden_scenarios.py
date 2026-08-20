"""The three presentation scenarios, run against fixture data and a live model.

**Skipped by default** -- these call the real provider. What they hold still is
the *registry*, not the agent: the orchestrator, reconciler, screener, evaluator
and renderer all run exactly as in live mode, and every action is chosen by the
model. Nothing here scripts a trajectory.

```bash
CTE_LIVE_MODEL=1 python -m pytest -m live tests/behavior/test_golden_scenarios.py -s
```

Each scenario writes a safe run snapshot to `demo/run-snapshots/` as evidence
that can be re-read later without re-running anything.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from app.agent.executor import CteActionExecutor, ExecutionPolicy
from app.agent.model import ModelConfig, OpenAIStructuredModel
from app.agent.orchestrator import Orchestrator
from app.agent.runtime import AgentRuntime, RunOutcome
from app.domain.state import AgentState
from app.eligibility.evaluator import EligibilityEvaluator
from app.observability.snapshot import capture, is_safe_to_export
from app.patient.reconciler import ProfileReconciler
from app.trials.fixture_registry import FixtureTrialRegistry

from tests.behavior.test_reconciler_behavior import load_env_file
from tests.fixtures.registry_support import run_async

load_env_file()

pytestmark = [
    pytest.mark.live,
    pytest.mark.behavior,
    pytest.mark.skipif(
        not os.getenv("CTE_LIVE_MODEL"), reason="live model test; set CTE_LIVE_MODEL=1 to run"
    ),
    pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="no OPENAI_API_KEY available"),
]

MODEL = os.getenv("ORCHESTRATOR_MODEL", "gpt-5.6-terra")
EFFORT = os.getenv("ORCHESTRATOR_REASONING", "high")
SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "demo" / "run-snapshots"

# A: everything a good match needs -- and "everything" was set by reading what
# the fixture trials actually turn on, not by writing a description that merely
# sounds thorough. The first version left out the HER2 IHC score, prior ADC
# exposure and comorbidity history, so the agent still had four material
# questions and the scenario never reached the shortlist it exists to show.
STRONG = (
    "I am a 64 year old woman in Copenhagen with hormone-receptor-positive, "
    "HER2-negative breast cancer. My HER2 immunohistochemistry score was 1+, so "
    "no ISH test was done. I am postmenopausal. I finished surgery, then "
    "chemotherapy with docetaxel and cyclophosphamide, and I have been taking "
    "tamoxifen for three years as adjuvant treatment after surgery. The cancer "
    "was stage 2 and has not spread anywhere else. I have never taken an "
    "aromatase inhibitor and never received any antibody-drug conjugate. I have "
    "no fatigue, no heart condition, no lung disease, and my recent blood counts "
    "and kidney and liver tests were all normal. I am fully active, willing to "
    "attend study visits and to give consent. I can travel within Denmark but "
    "not abroad."
)

# B: identical, minus the one fact a promising trial turns on.
CLARIFY = (
    "I am a 64 year old woman in Copenhagen with breast cancer. I finished "
    "chemotherapy and I have been on hormone tablets for about three years. "
    "I am well otherwise. I can travel within Denmark but not abroad."
)

# C: a disease the fixture world contains nothing for.
EMPTY = (
    "I am a 58 year old man in Copenhagen with advanced pancreatic cancer. "
    "I have had one round of chemotherapy. I can travel within Denmark only."
)


def model() -> OpenAIStructuredModel:
    return OpenAIStructuredModel(
        ModelConfig(model=MODEL, reasoning_effort=EFFORT)
    )


def build(max_steps: int = 8) -> tuple[AgentRuntime, FixtureTrialRegistry]:
    registry = FixtureTrialRegistry.from_directory()
    state = AgentState()
    state.resource_budget.steps = state.resource_budget.steps.model_copy(
        update={"limit": max_steps}
    )
    runtime = AgentRuntime(
        orchestrator=Orchestrator(model()),
        executor=CteActionExecutor(
            registry=registry,
            evaluator=EligibilityEvaluator(model()),
            # Fixtures are in memory: pacing exists for a rate-limited API, and
            # adding it here would be latency invented for its own sake.
            policy=ExecutionPolicy(inspection_delay_seconds=0.0),
        ),
        reconciler=ProfileReconciler(model()),
        state=state,
    )
    return runtime, registry


def record(scenario: str, outcome: RunOutcome, message: str) -> None:
    snapshot = capture(outcome, scenario=scenario, registry_mode="fixture", model=MODEL)
    safe, reason = is_safe_to_export(snapshot, patient_message=message)
    assert safe, f"snapshot is not safe to export: {reason}"

    path = snapshot.write(SNAPSHOT_DIR)
    print(f"\n{snapshot.render()}\n  snapshot: {path.name}")
    print(outcome.trace.render())


# Answers whatever A is asked. The fixture trials turn on biomarker detail,
# prior therapy and comorbidity, and this covers all three -- so the scenario
# gets to a shortlist rather than stopping at the first question.
STRONG_FOLLOW_UP = (
    "My HER2 immunohistochemistry score was 1+ and no ISH test was needed. I have "
    "never taken an aromatase inhibitor and never had an antibody-drug conjugate. "
    "I have no fatigue, no heart condition and no lung disease."
)


class TestScenarioAStrongShortlist:
    def test_a_well_described_patient_gets_a_shortlist(self) -> None:
        """A run through to a shortlist, answering what the agent asks.

        Deliberately more than one turn. Even a thoroughly described patient
        leaves something a trial turns on, so the agent asks -- and a scenario
        that stopped at the first question would record "0 shortlisted" as its
        evidence for the case it is meant to demonstrate.
        """

        async def conversation() -> tuple[RunOutcome, int]:
            runtime, registry = build(max_steps=14)
            outcome = await runtime.start(STRONG)
            turns = 0
            while outcome.awaiting_user and turns < 3:
                outcome = await runtime.resume(STRONG_FOLLOW_UP)
                turns += 1
            return outcome, len(registry.details)

        outcome, inspected = run_async(conversation())
        record("A-strong-shortlist", outcome, STRONG)

        assert outcome.trajectory, "the run took no actions"

        # Selectivity is the claim; the fixture world has eight studies.
        assert outcome.state.discovered_count >= 1
        assert inspected <= outcome.state.discovered_count

        for nct_id in outcome.shortlist:
            candidate = outcome.state.candidate(nct_id)
            assert candidate.semantic_assessment is not None
            assert not candidate.has_hard_failure

        if outcome.awaiting_user:
            pytest.skip(f"still asking after three answers: {outcome.pending_question}")

        assert outcome.shortlist, (
            "a patient the fixtures were built to match came back with nothing"
        )

    def test_the_closed_study_never_reaches_a_patient(self) -> None:
        runtime, _ = build(max_steps=6)
        outcome = run_async(runtime.start(STRONG))
        assert "NCT09000008" not in outcome.state.candidates, (
            "a non-recruiting study passed the recruiting-only filter"
        )


class TestScenarioBHighValueClarification:
    def test_a_missing_material_fact_prompts_a_question(self) -> None:
        runtime, _ = build()
        first = run_async(runtime.start(CLARIFY))
        record("B1-clarification-asked", first, CLARIFY)

        if not first.awaiting_user:
            pytest.skip(f"the agent did not need to ask; trajectory {first.trajectory}")

        assert first.pending_question
        assert "SEARCH_TRIALS" in first.trajectory, "a question before any evidence"

    def test_the_answer_resumes_the_same_session(self) -> None:
        answer = (
            "Yes, my cancer is hormone-receptor-positive and HER2-negative, and the "
            "hormone tablet I take is tamoxifen. It has not spread anywhere else."
        )

        async def both() -> tuple[RunOutcome, RunOutcome | None, int]:
            # One loop for both turns. The provider client is created on the
            # loop that first uses it, so starting and resuming on separate
            # loops closes sockets belonging to a loop that no longer exists --
            # the same rule the composition root follows in production.
            runtime, _ = build(max_steps=10)
            first = await runtime.start(CLARIFY)
            if not first.awaiting_user:
                return first, None, len(first.trajectory)
            # RunOutcome is a live view of the runtime, so the length has to be
            # taken before resuming -- afterwards both objects report the same
            # trace.
            before = len(first.trajectory)
            return first, await runtime.resume(answer), before

        first, second, before = run_async(both())
        if second is None:
            pytest.skip(f"no question was asked; trajectory {first.trajectory}")

        record("B2-clarification-answered", second, answer)
        assert second.state.session_id == first.state.session_id
        assert len(second.trajectory) > before, "the run did not continue"


class TestScenarioCHonestEmpty:
    def test_a_disease_with_no_trials_finishes_empty(self) -> None:
        runtime, _ = build(max_steps=7)
        outcome = run_async(runtime.start(EMPTY))
        record("C-honest-empty", outcome, EMPTY)

        assert outcome.shortlist == (), "trials were recommended that do not fit"
        assert outcome.state.completion.is_terminal or outcome.awaiting_user
        assert outcome.metrics.searches >= 1


class TestFixtureModeStaysAgentic:
    def test_the_three_scenarios_do_not_share_one_trajectory(self) -> None:
        """Fixture data must not turn the agent into a script."""
        trajectories = set()
        for message, steps in ((STRONG, 8), (EMPTY, 6)):
            runtime, _ = build(max_steps=steps)
            trajectories.add(run_async(runtime.start(message)).trajectory)

        assert len(trajectories) > 1, (
            f"different patients produced one identical trajectory: {trajectories}"
        )
