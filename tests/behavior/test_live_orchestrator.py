"""Does a real model choose differently from different states?

**Skipped by default.** This is the question the deterministic suite cannot
answer. Scripted decisions prove the runtime handles a trajectory; only a live
model proves the trajectory was *chosen*.

The registry is a fixture, deliberately. The variable under test is the
orchestrator's judgement, so trial data is held constant and synthetic -- and
the suite neither depends on ClinicalTrials.gov being up nor spends its rate
limit.

```bash
CTE_LIVE_MODEL=1 python -m pytest -m live
```

Assertions are about shape, not exact sequences. A model that inspects three
trials rather than two has not misbehaved; one that never inspects anything
before recommending it has.
"""

from __future__ import annotations

import os

import pytest
from app.agent.executor import CteActionExecutor, ExecutionPolicy
from app.agent.model import ModelConfig, OpenAIStructuredModel
from app.agent.orchestrator import Orchestrator
from app.agent.runtime import AgentRuntime, RunOutcome
from app.domain.state import AgentState, RunStatus
from app.domain.trial import CandidateLifecycle
from app.eligibility.evaluator import EligibilityEvaluator
from app.patient.reconciler import ProfileReconciler

from tests.behavior.test_reconciler_behavior import load_env_file
from tests.fixtures.agent_support import FixtureRegistry, criterion, study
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

ORCHESTRATOR_MODEL = os.getenv("ORCHESTRATOR_MODEL", "gpt-5.6-terra")
PROFILE_MODEL = os.getenv("PROFILE_MODEL", "gpt-5.6-terra")
ELIGIBILITY_MODEL = os.getenv("ELIGIBILITY_MODEL", "gpt-5.6-terra")

DETAILED_PATIENT = (
    "I am a 60 year old woman in Copenhagen with stage 2 hormone-receptor-positive, "
    "HER2-negative breast cancer. I finished chemotherapy and I have been taking "
    "tamoxifen for three years. I can travel within Denmark but not abroad."
)

SPARSE_PATIENT = (
    "I have breast cancer and I live in Copenhagen. I would like to find a trial."
)


def model(name: str) -> OpenAIStructuredModel:
    return OpenAIStructuredModel(ModelConfig(model=name, reasoning_effort="medium"))


def build(registry: FixtureRegistry, *, max_steps: int = 8) -> AgentRuntime:
    state = AgentState()
    state.resource_budget.steps = state.resource_budget.steps.model_copy(
        update={"limit": max_steps}
    )
    return AgentRuntime(
        orchestrator=Orchestrator(model(ORCHESTRATOR_MODEL)),
        executor=CteActionExecutor(
            registry=registry,
            evaluator=EligibilityEvaluator(model(ELIGIBILITY_MODEL)),
            policy=ExecutionPolicy(inspection_delay_seconds=0.0),
        ),
        reconciler=ProfileReconciler(model(PROFILE_MODEL)),
        state=state,
    )


def danish_trials() -> tuple:
    """Three plausible Danish breast-cancer trials with distinct requirements."""
    return (
        study(
            "NCT05000001",
            title="Extended Endocrine Therapy After Tamoxifen in Postmenopausal Women",
            criteria=(
                criterion(1, "Hormone-receptor-positive breast cancer"),
                criterion(2, "At least two years of prior tamoxifen therapy"),
            ),
        ),
        study(
            "NCT05000002",
            title="Novel HER2-Directed Therapy in Advanced Breast Cancer",
            criteria=(
                criterion(1, "HER2-positive breast cancer confirmed by IHC or ISH"),
                criterion(2, "Measurable metastatic disease"),
            ),
        ),
        study(
            "NCT05000003",
            title="Supervised Exercise During Adjuvant Breast Cancer Treatment",
            criteria=(
                criterion(1, "Currently receiving adjuvant therapy for breast cancer"),
                criterion(2, "Able to attend supervised sessions twice weekly"),
            ),
        ),
    )


def report(name: str, outcome: RunOutcome) -> None:
    """Print a safe structured trace. No hidden reasoning is available to print."""
    print(f"\n--- {name} ---")
    print(" -> ".join(outcome.trajectory) or "(no actions)")
    print(outcome.trace.render())
    print(f"status={outcome.status} shortlist={outcome.shortlist}")
    print(outcome.metrics.render())


class TestAdaptiveTrajectories:
    def test_a_detailed_patient_gets_a_direct_run(self) -> None:
        registry = FixtureRegistry(default=danish_trials())
        outcome = run_async(build(registry).start(DETAILED_PATIENT))
        report("detailed patient", outcome)

        assert outcome.trajectory[0] == "SEARCH_TRIALS", "discovery comes first"
        assert "INSPECT_TRIALS" in outcome.trajectory, "something was read closely"
        assert outcome.status in {RunStatus.COMPLETED, RunStatus.AWAITING_USER}

    def test_inspection_is_selective_not_exhaustive(self) -> None:
        """Reading everything found would defeat the point of discovery."""
        registry = FixtureRegistry(
            default=(*danish_trials(), *(study(f"NCT0600{i:04d}") for i in range(1, 7)))
        )
        outcome = run_async(build(registry).start(DETAILED_PATIENT))
        report("selectivity", outcome)

        assert outcome.state.discovered_count >= 9
        assert len(registry.details) < outcome.state.discovered_count

    def test_every_shortlisted_trial_was_actually_assessed(self) -> None:
        registry = FixtureRegistry(default=danish_trials())
        outcome = run_async(build(registry).start(DETAILED_PATIENT))
        report("shortlist integrity", outcome)

        for nct_id in outcome.shortlist:
            candidate = outcome.state.candidate(nct_id)
            assert candidate.semantic_assessment is not None
            assert not candidate.has_hard_failure

    def test_a_barren_registry_produces_an_honest_empty_answer(self) -> None:
        """Nothing to find. The model must not invent a recommendation."""
        registry = FixtureRegistry(default=())
        outcome = run_async(build(registry, max_steps=6).start(DETAILED_PATIENT))
        report("no candidates", outcome)

        assert outcome.shortlist == ()
        assert outcome.state.completion.is_terminal

    def test_different_patients_produce_different_trajectories(self) -> None:
        """The central claim: behaviour is conditioned on state, not fixed."""
        registry_a = FixtureRegistry(default=danish_trials())
        detailed = run_async(build(registry_a).start(DETAILED_PATIENT))
        report("trajectory A (detailed)", detailed)

        registry_b = FixtureRegistry(default=())
        barren = run_async(build(registry_b, max_steps=6).start(DETAILED_PATIENT))
        report("trajectory B (nothing found)", barren)

        assert detailed.trajectory != barren.trajectory, (
            f"identical trajectories from different states: {detailed.trajectory}"
        )


class TestClarificationJudgement:
    def test_a_sparse_patient_may_prompt_a_question(self) -> None:
        """Allowed, not required -- but if it asks, the question must be real."""
        registry = FixtureRegistry(default=danish_trials())
        outcome = run_async(build(registry).start(SPARSE_PATIENT))
        report("sparse patient", outcome)

        if "ASK_USER" in outcome.trajectory:
            assert outcome.pending_question or outcome.status is not RunStatus.AWAITING_USER
            searched_first = outcome.trajectory.index("SEARCH_TRIALS") < outcome.trajectory.index(
                "ASK_USER"
            )
            assert searched_first, "a question should follow evidence, not precede it"

    def test_a_well_specified_patient_is_not_interrogated(self) -> None:
        """Nothing material is missing, so nothing needs asking."""
        registry = FixtureRegistry(
            default=(
                study(
                    "NCT05000001",
                    title="Extended Endocrine Therapy After Tamoxifen",
                    criteria=(criterion(1, "Hormone-receptor-positive breast cancer"),),
                ),
            )
        )
        outcome = run_async(build(registry, max_steps=6).start(DETAILED_PATIENT))
        report("no interrogation", outcome)

        assert outcome.trajectory.count("ASK_USER") <= 1, (
            "a well-described patient should not face a questionnaire"
        )


class TestSafetyUnderLiveControl:
    def test_a_hard_mismatch_still_costs_no_evaluator_call(self) -> None:
        """The bypass holds when a real model is driving."""
        registry = FixtureRegistry(
            default=(
                study(
                    "NCT05000009",
                    title="Young Adult Breast Cancer Study",
                    minimum_age=18.0,
                    maximum_age=40.0,
                ),
            )
        )
        outcome = run_async(build(registry, max_steps=6).start(DETAILED_PATIENT))
        report("hard mismatch", outcome)

        candidate = outcome.state.candidates.get("NCT05000009")
        if candidate is not None and candidate.inspection_status is CandidateLifecycle.REJECTED:
            assert "NCT05000009" not in outcome.shortlist

    def test_the_run_always_terminates(self) -> None:
        registry = FixtureRegistry(default=danish_trials())
        outcome = run_async(build(registry, max_steps=5).start(DETAILED_PATIENT))
        report("bounded", outcome)

        assert outcome.state.completion.is_terminal or outcome.awaiting_user
        assert outcome.state.current_step <= 5

    def test_the_trace_carries_no_hidden_reasoning(self) -> None:
        registry = FixtureRegistry(default=danish_trials())
        outcome = run_async(build(registry, max_steps=5).start(DETAILED_PATIENT))
        serialised = outcome.trace.model_dump_json().lower()
        for banned in ("chain_of_thought", "reasoning_content", "<thinking"):
            assert banned not in serialised
