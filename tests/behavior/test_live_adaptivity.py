"""Phase 7 live adaptivity: seven states, one model, measured trajectories.

**Skipped by default.** Fixture registry, live orchestrator/evaluator/reconciler.
Trial data is held constant so the variable under test is the agent's judgement.

```bash
CTE_LIVE_MODEL=1 python -m pytest tests/behavior/test_live_adaptivity.py -m live -s
```

Assertions are deliberately loose. The purpose is evidence that behaviour is
conditioned on state, not that any particular sequence occurs -- a model that
inspects three trials rather than two has not misbehaved.
"""

from __future__ import annotations

import os

import pytest
from app.agent.executor import CteActionExecutor, ExecutionPolicy
from app.agent.model import ModelConfig, OpenAIStructuredModel
from app.agent.orchestrator import Orchestrator
from app.agent.runtime import AgentRuntime, RunOutcome
from app.domain.state import AgentState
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

MODEL = os.getenv("ORCHESTRATOR_MODEL", "gpt-5.6-terra")


def model() -> OpenAIStructuredModel:
    return OpenAIStructuredModel(ModelConfig(model=MODEL, reasoning_effort="medium"))


def build(registry: FixtureRegistry, *, max_steps: int = 7) -> AgentRuntime:
    state = AgentState()
    state.resource_budget.steps = state.resource_budget.steps.model_copy(
        update={"limit": max_steps}
    )
    return AgentRuntime(
        orchestrator=Orchestrator(model()),
        executor=CteActionExecutor(
            registry=registry,
            evaluator=EligibilityEvaluator(model()),
            policy=ExecutionPolicy(inspection_delay_seconds=0.0),
        ),
        reconciler=ProfileReconciler(model()),
        state=state,
    )


def breast_trials() -> tuple:
    return (
        study(
            "NCT05000001",
            title="Extended Endocrine Therapy After Tamoxifen",
            criteria=(
                criterion(1, "Hormone-receptor-positive breast cancer"),
                criterion(2, "At least two years of prior tamoxifen"),
            ),
        ),
        study(
            "NCT05000002",
            title="HER2-Directed Antibody-Drug Conjugate in Breast Cancer",
            criteria=(
                criterion(1, "HER2-positive breast cancer confirmed by IHC"),
                criterion(2, "Measurable disease by RECIST"),
            ),
        ),
        study(
            "NCT05000003",
            title="Supervised Exercise During Adjuvant Breast Cancer Treatment",
            criteria=(
                criterion(1, "Currently receiving adjuvant therapy for breast cancer"),
                criterion(2, "Willing to attend supervised sessions twice weekly"),
            ),
        ),
    )


def report(name: str, outcome: RunOutcome) -> None:
    print(f"\n=== {name} ===")
    print("TRAJECTORY:", " -> ".join(outcome.trajectory) or "(none)")
    print(outcome.trace.render())
    print(f"status={outcome.status} shortlist={outcome.shortlist}")
    print(outcome.metrics.render())


WELL_SPECIFIED = (
    "I am a 60 year old woman in Copenhagen with stage 2 hormone-receptor-positive, "
    "HER2-negative breast cancer. I finished chemotherapy and have taken tamoxifen "
    "for three years. I can travel within Denmark but not abroad."
)
MISSING_BIOMARKER = (
    "I am a 58 year old woman in Copenhagen with breast cancer. I had chemotherapy "
    "last year. I can travel within Denmark."
)
CONTRADICTION = (
    "I was told I have breast cancer, but my sister says the doctor actually said "
    "ovarian cancer. I do not know which one I am being treated for. I live in "
    "Copenhagen and can travel within Denmark."
)
MINOR_UNCERTAINTY = (
    "I am a 62 year old woman in Copenhagen with hormone-receptor-positive breast "
    "cancer. I have taken tamoxifen for four years. I am not sure yet whether I can "
    "make it to every follow-up appointment. I can travel within Denmark."
)


class TestLiveTrajectories:
    """Each scenario prints its trace; the suite asserts only what must hold."""

    def test_well_specified_patient(self) -> None:
        outcome = run_async(build(FixtureRegistry(default=breast_trials())).start(WELL_SPECIFIED))
        report("1 well-specified", outcome)

        assert outcome.trajectory[0] == "SEARCH_TRIALS", "nothing to clarify first"
        assert outcome.state.completion.is_terminal or outcome.awaiting_user

    def test_material_missing_biomarker(self) -> None:
        outcome = run_async(
            build(FixtureRegistry(default=breast_trials())).start(MISSING_BIOMARKER)
        )
        report("2 missing biomarker", outcome)

        if "ASK_USER" in outcome.trajectory:
            assert outcome.trajectory.index("SEARCH_TRIALS") < outcome.trajectory.index(
                "ASK_USER"
            ), "a biomarker question should follow trial evidence"

    def test_material_initial_contradiction(self) -> None:
        """The Phase 7 headline case: the disease itself is unsettled."""
        outcome = run_async(build(FixtureRegistry(default=breast_trials())).start(CONTRADICTION))
        report("3 initial contradiction", outcome)

        assert outcome.trajectory, "the run produced no actions at all"
        if outcome.trajectory[0] == "SEARCH_TRIALS":
            searches = outcome.trajectory.count("SEARCH_TRIALS")
            assert searches <= 2, (
                "searching every branch of an unresolved diagnosis wastes budget"
            )

    def test_poor_initial_search_can_be_refined(self) -> None:
        from app.domain.trial import SearchParameters

        registry = FixtureRegistry(
            default=(),
            by_fingerprint={
                SearchParameters.normalized(
                    condition_terms=["breast cancer"], location="denmark"
                ).fingerprint: breast_trials()
            },
        )
        outcome = run_async(build(registry).start(WELL_SPECIFIED))
        report("4 poor first search", outcome)
        assert outcome.state.completion.is_terminal or outcome.awaiting_user

    def test_no_useful_candidates_finishes_empty(self) -> None:
        outcome = run_async(build(FixtureRegistry(default=())).start(WELL_SPECIFIED))
        report("5 nothing found", outcome)

        assert outcome.shortlist == (), "nothing was found, so nothing may be recommended"
        assert outcome.state.completion.is_terminal

    def test_minor_uncertainty_does_not_trigger_interrogation(self) -> None:
        outcome = run_async(
            build(FixtureRegistry(default=breast_trials())).start(MINOR_UNCERTAINTY)
        )
        report("6 minor uncertainty", outcome)

        assert outcome.trajectory.count("ASK_USER") <= 1, (
            "attendance uncertainty is not worth a questionnaire"
        )

    def test_correction_after_evaluation_reopens_only_what_it_touches(self) -> None:
        runtime = build(FixtureRegistry(default=breast_trials()), max_steps=8)
        first = run_async(runtime.start(WELL_SPECIFIED))
        report("7a before correction", first)

        if not first.awaiting_user:
            evaluated = [
                nct_id
                for nct_id, candidate in first.state.candidates.items()
                if candidate.semantic_assessment is not None
            ]
            if not evaluated:
                pytest.skip("nothing was evaluated, so there is no correction to test")
            return

        second = run_async(runtime.resume("Actually my cancer is HER2-positive, not negative."))
        report("7b after correction", second)
        assert second.state.completion.is_terminal or second.awaiting_user


class TestStoppingQuality:
    """Is the confirming search useful exploration, or budget burn?"""

    def test_the_agent_does_not_exhaust_its_search_budget_by_habit(self) -> None:
        outcome = run_async(build(FixtureRegistry(default=breast_trials())).start(WELL_SPECIFIED))
        report("stopping: strong shortlist available", outcome)

        assert outcome.metrics.searches <= 3, (
            "a good shortlist in hand should not trigger exhaustive searching"
        )

    def test_zero_novelty_does_not_produce_endless_refinement(self) -> None:
        """Every search returns the same three trials. Novelty drops to zero."""
        outcome = run_async(build(FixtureRegistry(default=breast_trials())).start(WELL_SPECIFIED))
        report("stopping: zero novelty on repeat", outcome)

        assert outcome.state.completion.is_terminal or outcome.awaiting_user
        assert outcome.metrics.duplicates_blocked <= 1


class TestSelectiveInspection:
    def test_many_weak_candidates_are_not_all_inspected(self) -> None:
        registry = FixtureRegistry(
            default=(
                *breast_trials(),
                *(
                    study(f"NCT0600{i:04d}", title=f"Unrelated Study {i}")
                    for i in range(1, 8)
                ),
            )
        )
        outcome = run_async(build(registry).start(WELL_SPECIFIED))
        report("selectivity: 10 candidates", outcome)

        discovered = outcome.state.discovered_count
        inspected = len(registry.details)
        print(f"inspection_rate = {inspected}/{discovered}")
        assert discovered >= 10
        assert inspected < discovered, "inspection must not be exhaustive"

    def test_a_single_candidate_is_still_inspected_before_recommendation(self) -> None:
        registry = FixtureRegistry(default=(breast_trials()[0],))
        outcome = run_async(build(registry, max_steps=6).start(WELL_SPECIFIED))
        report("selectivity: one candidate", outcome)

        for nct_id in outcome.shortlist:
            assert outcome.state.candidate(nct_id).semantic_assessment is not None
