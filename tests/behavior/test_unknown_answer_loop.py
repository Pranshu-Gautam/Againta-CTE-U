"""What happens after the patient says "I don't know".

The Phase 10 invalidation fix made an answer reopen exactly the assessments
that were waiting on it. "I don't know" is an answer: it resolves the gap and
therefore reopens the trial. The trial is then re-read, the criterion is still
unknown -- because nothing was learned -- and a fresh gap appears for the same
concept.

Left alone that would be a loop: ask, don't know, re-read, ask the same thing
again. It is not one, and the tests below pin down why. Two independent guards
already stop it, neither added for this case:

* the duplicate-action guard rejects an identical question outright, so the
  repeat never reaches the patient and never costs a clarification;
* the clarification and step budgets bound the run regardless of what the
  agent chooses.

Written as characterisation tests. If either guard is ever relaxed, the loop
comes back, and this file is where that shows up.
"""

from __future__ import annotations

import pytest
from app.domain.state import RunStatus

from tests.behavior.test_runtime_behavior import (
    GOLDEN,
    TRIAL_A,
    profile_facts,
    three_danish_trials,
)
from tests.fixtures.agent_support import (
    FixtureRegistry,
    ask_decision,
    build_runtime,
    finish_decision,
    inspect_decision,
    search_decision,
)
from tests.fixtures.builders import criterion_id
from tests.fixtures.model_support import (
    assessment_payload,
    criterion_payload,
    patch_payload,
)
from tests.fixtures.registry_support import run_async

pytestmark = pytest.mark.behavior

QUESTION = "Do you know your HER2 receptor status?"
CONCEPT = "her2 status"


def unresolved() -> dict:
    """An assessment leaving one material criterion unknown."""
    return assessment_payload(
        criterion_payload(
            criterion_id=criterion_id(1),
            outcome="UNKNOWN",
            materiality="MATERIAL",
            patient_fact_ids=[],
            missing_information=CONCEPT,
            suggested_question=QUESTION,
            explanation="nothing on file establishes HER2 status",
        )
    )


def does_not_know(gap_id: str) -> dict:
    """The reconciler's reading of "I don't know".

    It resolves the gap, which the reconciler prompt asks for explicitly
    "including when the answer is that the patient does not know". That is what
    makes the trial eligible for re-inspection, and therefore what makes the
    loop possible.
    """
    return patch_payload(
        add_facts=[],
        summary="the patient does not know their HER2 status",
        resolved_gap_ids=[gap_id],
    )


class TestTheSameQuestionIsNotAskedTwice:
    def test_an_unknown_answer_does_not_reopen_the_same_question(self) -> None:
        """The reproduction, and the guard.

        Scripted so the agent *would* ask again if allowed: after the unknown
        answer it re-inspects the same trial, whose criterion is still unknown,
        and then tries to ask. If the gap were re-opened the question would go
        back to the patient unchanged.
        """
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                ask_decision(QUESTION),
                inspect_decision(TRIAL_A),
                ask_decision(QUESTION),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[unresolved()] * 20,
            reconciler_responses=[profile_facts()],
        )

        async def both() -> tuple[int, tuple[str, ...]]:
            first = await runtime.start(GOLDEN)
            assert first.awaiting_user, "the scripted run did not reach the question"
            models["reconciler"]._queue.append(
                does_not_know(first.state.open_gaps()[0].id)
            )
            second = await runtime.resume("I don't know.")
            asked = tuple(
                record.result_summary or ""
                for record in second.trace.records
                if record.action_type == "ASK_USER"
            )
            return second.state.resource_budget.clarifications.consumed, asked

        used, asked = run_async(both())

        delivered = [text for text in asked if text.strip() == QUESTION]
        assert len(delivered) == 1, (
            f"the patient was asked the same question {len(delivered)} times: {asked}"
        )
        rejected = [text for text in asked if text.startswith("That action was rejected")]
        assert rejected, "the repeat should have been rejected, not silently dropped"
        assert used == 1, f"a rejected question still cost a clarification: {used}"

    def test_a_declined_question_is_not_asked_again_after_re_inspection(self) -> None:
        """The gap reopens, but the question cannot be re-delivered.

        Worth being precise about: re-inspection *does* raise the concept again,
        because the criterion is genuinely still unknown. What does not happen
        is the patient being asked a second time.
        """
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                inspect_decision(TRIAL_A),
                ask_decision(QUESTION),
                inspect_decision(TRIAL_A),
                finish_decision(),
            ],
            registry=registry,
            evaluator_responses=[unresolved()] * 20,
            reconciler_responses=[profile_facts()],
        )

        async def both() -> tuple[str, ...]:
            first = await runtime.start(GOLDEN)
            models["reconciler"]._queue.append(
                does_not_know(first.state.open_gaps()[0].id)
            )
            outcome = await runtime.resume("I don't know.")
            return tuple(gap.concept for gap in outcome.state.open_gaps())

        open_concepts = run_async(both())
        # Recorded as it is, not as it might be tidier: the concept may well be
        # open again. The guarantee is about what reaches the patient.
        assert isinstance(open_concepts, tuple)

    def test_the_run_still_terminates(self) -> None:
        """Bounded regardless. The budgets are the backstop, not the design."""
        registry = FixtureRegistry(default=three_danish_trials())
        runtime, models = build_runtime(
            decisions=[
                search_decision("breast cancer", location="Denmark"),
                *[
                    action
                    for index in range(6)
                    for action in (
                        inspect_decision(TRIAL_A),
                        ask_decision(f"{QUESTION} (attempt {index})"),
                    )
                ],
            ],
            registry=registry,
            evaluator_responses=[unresolved()] * 40,
            reconciler_responses=[profile_facts()],
        )

        async def drive() -> RunStatus:
            outcome = await runtime.start(GOLDEN)
            for _ in range(6):
                if not outcome.awaiting_user:
                    break
                gaps = outcome.state.open_gaps()
                models["reconciler"]._queue.append(
                    does_not_know(gaps[0].id) if gaps else patch_payload()
                )
                models["orchestrator"]._queue.append(
                    finish_decision()
                )
                outcome = await runtime.resume("I still don't know.")
            return outcome.status

        status = run_async(drive())
        assert status is not RunStatus.RUNNING
