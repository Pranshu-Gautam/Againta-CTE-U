"""The bounded agent runtime.

The loop is short on purpose: project state, ask for one action, validate it,
execute it, record what happened, decide whether to continue. Every guard is
visible in one place, and nothing about control flow is hidden behind a
framework.

The division of responsibility it enforces:

**The agent decides normal termination.** It calls FINISH when it judges more
work would not improve the answer. Nothing here second-guesses that.

**The runtime guarantees eventual termination.** Three independent stops --
the step budget, the no-progress streak, and repeated invalid output -- each
end the run gracefully with whatever was found. A run cannot loop, and it
cannot hang.

Failures degrade rather than propagate. A registry outage becomes an
observation the agent can respond to; an unreadable model response becomes a
correction and a retry. Canonical state survives all of it, because every
executor writes through the same versioned methods.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import Field

from app.agent.contracts import (
    ActionMetrics,
    ActionRecord,
    OutcomeStatus,
    RuntimeModel,
)
from app.agent.executor import ActionExecutor, CteOutcome
from app.agent.model import ModelError, ModelOutputError
from app.agent.orchestrator import Orchestrator
from app.agent.progress import ProgressTracker
from app.agent.projector import StateProjector, rank_candidates
from app.agent.validator import action_fingerprint, available_actions, validate
from app.domain.actions import AgentAction, AskUserAction, FinishAction
from app.domain.common import new_fact_id
from app.domain.state import AgentState, CompletionState, ConversationRole, RunStatus
from app.eligibility.invalidation import assess_staleness
from app.observability.metrics import RunMetrics
from app.observability.trace import ActionTrace
from app.patient.patch import apply_patch
from app.patient.reconciler import ProfileReconciler, ReconcilerInput


class RuntimePolicy(RuntimeModel):
    """When the runtime stops trusting the agent to get there on its own."""

    stall_warning_after: int = Field(default=2, ge=1)
    """Consecutive fruitless actions before the agent is told it is stuck."""

    stall_termination_after: int = Field(default=4, ge=2)
    """Consecutive fruitless actions before the runtime ends the run itself."""

    max_invalid_decisions: int = Field(default=3, ge=1)
    """Unreadable or rejected decisions tolerated in one run."""

    steps_per_message: int = Field(default=6, ge=1)
    """Loop iterations granted when a patient sends a further message.

    A correction arriving after the run concluded deserves to be acted on, and
    a session whose step budget is spent could otherwise only answer
    "exhausted". Searches, inspections and clarifications stay capped for the
    whole session -- only the cheap counter is topped up.
    """


class RunOutcome(RuntimeModel):
    """Where a run got to, and how.

    A live view, not a frozen copy: it holds the runtime's own state, trace and
    metrics. Resuming the session updates an outcome returned earlier. Callers
    wanting a stable record should take a snapshot
    (:mod:`app.observability.snapshot`) rather than holding this.
    """

    state: AgentState
    trace: ActionTrace
    metrics: RunMetrics

    @property
    def status(self) -> RunStatus:
        return self.state.completion.status

    @property
    def awaiting_user(self) -> bool:
        return self.state.completion.is_awaiting_user

    @property
    def pending_question(self) -> str | None:
        return self.state.completion.summary if self.awaiting_user else None

    @property
    def shortlist(self) -> tuple[str, ...]:
        return self.state.completion.ranked_trial_ids

    @property
    def trajectory(self) -> tuple[str, ...]:
        """The sequence of actions taken. The evidence of adaptive behaviour."""
        return self.trace.trajectory


class AgentRuntime:
    """Runs one patient session to a conclusion, or to a pause."""

    def __init__(
        self,
        *,
        orchestrator: Orchestrator,
        executor: ActionExecutor,
        reconciler: ProfileReconciler,
        state: AgentState | None = None,
        projector: StateProjector | None = None,
        policy: RuntimePolicy | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        fact_id_factory: Callable[[], str] = new_fact_id,
    ) -> None:
        self._orchestrator = orchestrator
        self._executor = executor
        self._reconciler = reconciler
        self._projector = projector or StateProjector()
        self._policy = policy or RuntimePolicy()
        self._clock = clock
        self._fact_id_factory = fact_id_factory

        self.state = state or AgentState()
        self.trace = ActionTrace()
        self.metrics = RunMetrics()
        self._tracker = ProgressTracker()
        self._notes: list[str] = []
        self._invalid_decisions = 0

    # -- entry points ------------------------------------------------------

    async def start(self, message: str) -> RunOutcome:
        """Begin a run from the patient's first description."""
        await self._ingest(message)
        return await self._run()

    async def submit(self, message: str) -> RunOutcome:
        """Take any patient message and do the right thing with it.

        The transport should not have to know whether a session is fresh,
        paused on a question, or already finished. One entry point, three
        cases, canonical state deciding which.
        """
        completion = self.state.completion
        if completion.is_awaiting_user:
            return await self.resume(message)
        if completion.is_terminal:
            return await self.reopen(message)
        return await self.start(message)

    async def reopen(self, message: str) -> RunOutcome:
        """Continue a concluded run with new information from the patient.

        A correction after the shortlist was delivered is a normal thing for a
        patient to send. The session keeps its canonical state -- facts,
        candidates, assessments -- and the message is reconciled into it, so
        earlier work survives except where the correction undermines it.
        """
        if not self.state.completion.is_terminal:
            raise RuntimeError("the run has not concluded")

        self._grant_steps()
        await self._ingest(message)
        self.state.set_completion(CompletionState(status=RunStatus.RUNNING))
        return await self._run()

    def _grant_steps(self) -> None:
        budget = self.state.resource_budget
        budget.steps = budget.steps.model_copy(
            update={"limit": budget.steps.limit + self._policy.steps_per_message}
        )

    async def resume(self, message: str) -> RunOutcome:
        """Take the patient's answer and carry on from canonical state.

        Truth is never reconstructed from the conversation. The message is
        reconciled into the profile, dependent assessments are invalidated, and
        the loop resumes from state -- which is why a correction three messages
        ago still counts.
        """
        if not self.state.completion.is_awaiting_user:
            raise RuntimeError("the run is not waiting for a patient response")

        pending = self.state.completion.summary
        self._grant_steps()
        await self._ingest(message, pending_question=pending)

        self.state.set_completion(CompletionState(status=RunStatus.RUNNING))
        return await self._run()

    # -- patient input -----------------------------------------------------

    async def _ingest(self, message: str, *, pending_question: str | None = None) -> None:
        """Reconcile one patient message and invalidate what it undermines."""
        turn = self.state.record_turn(ConversationRole.PATIENT, message)

        try:
            result = await self._reconciler.reconcile(
                ReconcilerInput.for_message(
                    message,
                    self.state.patient_profile,
                    pending_question=pending_question,
                    open_gaps=self.state.open_gaps(),
                )
            )
        except ModelError as exc:
            # A message we could not read leaves the profile untouched. The run
            # continues on what it already knew rather than failing outright.
            self._note(f"The latest message could not be interpreted ({exc.message}).")
            self.metrics.record_failure()
            return

        self.metrics.record_model_call(result.input_tokens, result.output_tokens)

        application = apply_patch(
            self.state.patient_profile,
            result.patch,
            step=self.state.current_step,
            turn_id=turn.id,
            fact_id_factory=self._fact_id_factory,
        )
        if application.changed_profile:
            self.state._bump()

        # A resolved gap names the trials that were waiting on it. That is a
        # far better signal than "some fact arrived": it says precisely whose
        # open question this answer closes, so nothing else gets re-read.
        answered_trials: set[str] = set()
        for gap_id in application.resolved_gap_ids:
            answered_trials.update(self.state.gap_by_id(gap_id).related_trial_ids)
            self.state.resolve_gap(gap_id, fact_ids=application.added_fact_ids)

        self._invalidate(
            application.superseded_fact_ids + application.added_fact_ids,
            answered_trial_ids=answered_trials,
        )

    def _invalidate(
        self,
        changed_fact_ids: tuple[str, ...],
        *,
        answered_trial_ids: set[str] | None = None,
    ) -> None:
        """Drop assessments the change undermines. Keep the rest.

        Selective on purpose: re-evaluating every candidate after an unrelated
        correction would spend model calls to reproduce identical conclusions.

        Both directions matter, and each needs its own signal.

        A *changed* fact undermines any conclusion that cited it -- ordinary
        dependency, detected by comparing fact ids.

        A *new* fact cites nothing yet, so no id comparison can find it. It
        matters where an assessment left a material question open, because an
        UNKNOWN criterion depends on the absence of a fact. But "some fact
        arrived" is far too broad a trigger: answering one trial's question
        would reopen every other trial's unrelated unknowns, spend the
        inspection budget re-reading them, and -- observed live -- drop a
        well-matched trial off the shortlist because its re-read never got a
        turn. So the trigger is ``answered_trial_ids``: the trials that were
        actually waiting on the gap this message resolved.
        """
        answered = answered_trial_ids or set()
        if not changed_fact_ids and not answered:
            return

        version = self.state.patient_profile.profile_version
        invalidated = 0

        for nct_id, candidate in self.state.candidates.items():
            assessment = candidate.semantic_assessment
            if assessment is None:
                continue
            verdict = assess_staleness(
                assessment,
                profile_version=version,
                changed_fact_ids=set(changed_fact_ids),
                # Only this trial's own answered question reopens it.
                open_question_answered=nct_id in answered,
            )
            if not verdict.is_stale:
                continue

            candidate.reopen_for_reevaluation()
            invalidated += 1

        if invalidated:
            self.metrics.assessments_invalidated += invalidated
            self._note(
                f"{invalidated} earlier trial assessment"
                f"{'s are' if invalidated > 1 else ' is'} out of date after the "
                "patient's latest message and may need re-checking."
            )

    # -- the loop ----------------------------------------------------------

    async def _run(self) -> RunOutcome:
        started = time.perf_counter()

        while not self.state.completion.is_terminal:
            if self.state.completion.is_awaiting_user:
                break

            try:
                self.state.begin_step()
            except ValueError:
                self._terminate(
                    RunStatus.TERMINATED_BUDGET_EXHAUSTED,
                    "The search was stopped after reaching its step limit.",
                )
                break

            if not await self._cycle():
                break

        self.metrics.elapsed_ms = (time.perf_counter() - started) * 1000
        self.metrics.steps = self.state.current_step
        return RunOutcome(state=self.state, trace=self.trace, metrics=self.metrics)

    async def _cycle(self) -> bool:
        """One decision and its consequences. Returns whether to keep looping."""
        context = self._projector.project(
            self.state,
            available=available_actions(self.state),
            no_progress_streak=self._tracker.no_progress_streak,
            notes=tuple(self._notes),
        )
        self._notes.clear()

        try:
            decision = await self._orchestrator.decide(context)
        except ModelOutputError as exc:
            return self._handle_invalid(f"the decision could not be read ({exc.message})")
        except ModelError as exc:
            self.metrics.record_failure()
            self._terminate(
                RunStatus.FAILED, f"The assistant could not continue: {exc.message}."
            )
            return False

        self.metrics.record_model_call(decision.input_tokens, decision.output_tokens)
        action = decision.action

        rejection = validate(action, self.state, self._tracker)
        if rejection is not None:
            self._tracker.record_block()
            self.metrics.duplicates_blocked += 1
            self._record(action, rejection.as_observation(), started=self._clock())
            return self._handle_invalid(rejection.reason, counts_as_invalid=False)

        self._tracker.remember(action_fingerprint(action), step=self.state.current_step)
        started_at = self._clock()
        self.state.begin_action(action.action_type.value)
        try:
            outcome = await self._executor.execute(action, self.state)
        except BaseException:
            self.state.end_action()
            raise

        # Record before clearing, so a reader can never see an action that is
        # neither in flight nor in the trace. Today no `await` separates these
        # statements, which makes the window unobservable anyway -- ordering it
        # this way keeps that true if one is ever introduced.
        self.metrics.absorb(action.action_type, outcome)
        self._record(action, _summarise(outcome), started=started_at, outcome=outcome)
        self.state.end_action()

        if outcome.status is OutcomeStatus.FAILURE and outcome.error is not None:
            self._note(outcome.error.message)

        made_progress = self._tracker.record(outcome.progress_signals)

        # A question always scores as no progress, because the progress it
        # produces is the patient's answer and that cannot exist yet. Letting
        # the stall detector see it first therefore terminated runs on the one
        # action whose whole point is to wait -- overwriting the AWAITING_USER
        # state the executor had just set, and discarding a question already
        # written into the trace. Observed live: a patient was shown results
        # while the trace held a specific, decision-relevant question she was
        # never asked.
        #
        # Question-looping is still bounded, by the clarification budget and
        # the step budget. That is the right guard for it; the stall detector
        # is for actions that were supposed to gather something and did not.
        if isinstance(action, AskUserAction) and outcome.status is OutcomeStatus.SUCCESS:
            return False

        if not made_progress:
            return self._handle_stall()

        # Both end the run: a question waits for the patient, and FINISH is the
        # agent saying it has enough. Anything else continues.
        return not isinstance(action, AskUserAction | FinishAction)

    # -- guards ------------------------------------------------------------

    def _handle_invalid(self, reason: str, *, counts_as_invalid: bool = True) -> bool:
        """Correct the agent, up to a point, then stop cleanly."""
        if counts_as_invalid:
            self._invalid_decisions += 1
            self.metrics.record_failure()

        if self._invalid_decisions >= self._policy.max_invalid_decisions:
            self._terminate(
                RunStatus.FAILED,
                "The search was stopped after repeated invalid decisions.",
            )
            return False

        self._note(reason)
        return True

    def _handle_stall(self) -> bool:
        """Nothing changed. Warn, then end the run rather than let it circle."""
        if self._tracker.is_stalling(threshold=self._policy.stall_termination_after):
            self._terminate(
                RunStatus.TERMINATED_NO_PROGRESS,
                "The search was stopped because further attempts stopped producing "
                "new information.",
            )
            return False

        if self._tracker.is_stalling(threshold=self._policy.stall_warning_after):
            self._note(
                "Recent actions produced no new patient information, trials, or "
                "eligibility evidence. Choose a materially different action, or finish."
            )
        return True

    def _terminate(self, status: RunStatus, reason: str) -> None:
        """End the run, keeping whatever was found.

        A partial answer is still an answer; the status is what tells the reader
        it was cut short.
        """
        shortlist = rank_candidates(self.state)
        self.state.set_completion(
            CompletionState(
                status=status,
                finished_at_step=self.state.current_step,
                ranked_trial_ids=shortlist,
                summary=(
                    f"{len(shortlist)} candidate trials found before stopping"
                    if shortlist
                    else "no candidate trials were confirmed before stopping"
                ),
                termination_reason=reason,
            )
        )
        self.metrics.forced_termination = True

    # -- bookkeeping -------------------------------------------------------

    def _note(self, text: str) -> None:
        if text not in self._notes:
            self._notes.append(text)

    def _record(
        self,
        action: AgentAction,
        summary: str,
        *,
        started: datetime,
        outcome: CteOutcome | None = None,
    ) -> None:
        record: ActionRecord[AgentAction] = ActionRecord(
            step=self.state.current_step,
            action_type=action.action_type.value,
            arguments=action,
            decision_summary=action.decision_summary,
            started_at=started,
            completed_at=self._clock(),
            result_summary=summary,
            state_version_before=(
                outcome.state_version_before if outcome else self.state.state_version
            ),
            state_version_after=self.state.state_version,
            metrics=outcome.metrics if outcome else ActionMetrics(),
        )
        self.state.record_action(record)
        self.trace.append(record)


def _summarise(outcome: CteOutcome) -> str:
    if outcome.status is OutcomeStatus.FAILURE and outcome.error is not None:
        return outcome.error.message
    return outcome.data or "no change"
