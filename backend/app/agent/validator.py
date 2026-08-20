"""Runtime policy: what the agent is not allowed to do.

The division this module exists to hold: the agent owns judgment, the runtime
owns invariants. A rejection here always means the action was *impossible or
prohibited* -- over budget, a duplicate that would teach nothing, a trial that
does not exist, a shortlist naming candidates that were never assessed.

It never means "a different action would have been better". Second-guessing
valid judgment would destroy the thing being evaluated.

Every rejection produces a concise observation the agent can act on, because a
guard that blocks without explaining just produces the same action again.
"""

from __future__ import annotations

from app.agent.contracts import FailureCategory, RuntimeModel
from app.agent.progress import ProgressTracker, fingerprint
from app.domain.actions import (
    ActionType,
    AgentAction,
    AskUserAction,
    FinishAction,
    InspectTrialsAction,
    SearchTrialsAction,
)
from app.domain.state import AgentState
from app.domain.trial import CandidateLifecycle


class PolicyRejection(RuntimeModel):
    """Why an action was refused, phrased for the agent to read."""

    reason: str
    category: FailureCategory = FailureCategory.POLICY_REJECTION

    def as_observation(self) -> str:
        return f"That action was rejected: {self.reason}"


def action_fingerprint(action: AgentAction) -> str:
    """Identity of what this action would do."""
    if isinstance(action, SearchTrialsAction):
        return fingerprint("search", action.to_parameters().fingerprint)
    if isinstance(action, InspectTrialsAction):
        return fingerprint("inspect", action.trial_ids)
    if isinstance(action, AskUserAction):
        return fingerprint("ask", action.question, action.knowledge_gap_ids)
    return fingerprint("finish", action.ranked_trial_ids)


def available_actions(state: AgentState) -> tuple[ActionType, ...]:
    """Which actions the budgets still permit.

    FINISH is always available. An agent that has run out of everything else
    must still be able to conclude.
    """
    budget = state.resource_budget
    actions: list[ActionType] = []

    if not budget.clarifications.is_exhausted and not state.completion.is_terminal:
        actions.append(ActionType.ASK_USER)
    if not budget.searches.is_exhausted:
        actions.append(ActionType.SEARCH_TRIALS)
    if not budget.inspections.is_exhausted and state.candidates:
        actions.append(ActionType.INSPECT_TRIALS)
    actions.append(ActionType.FINISH)
    return tuple(actions)


def validate(
    action: AgentAction, state: AgentState, tracker: ProgressTracker
) -> PolicyRejection | None:
    """Check one action against runtime policy. ``None`` means allowed."""
    if action.action_type not in available_actions(state):
        return PolicyRejection(
            reason=(
                f"{action.action_type} is not available now. "
                f"Available: {', '.join(available_actions(state))}."
            )
        )

    if isinstance(action, SearchTrialsAction):
        return _validate_search(action, state, tracker)
    if isinstance(action, InspectTrialsAction):
        return _validate_inspection(action, state)
    if isinstance(action, AskUserAction):
        return _validate_question(action, state, tracker)
    return _validate_finish(action, state)


def _validate_search(
    action: SearchTrialsAction, state: AgentState, tracker: ProgressTracker
) -> PolicyRejection | None:
    parameters = action.to_parameters()
    if state.has_search_fingerprint(parameters.fingerprint):
        return PolicyRejection(
            reason=(
                "that search has already been run and returned what it returned. "
                "Search for something materially different, inspect what you have, "
                "or finish."
            )
        )
    if tracker.has_seen(action_fingerprint(action)):
        return PolicyRejection(reason="that exact search was already attempted.")
    return None


def _validate_inspection(
    action: InspectTrialsAction, state: AgentState
) -> PolicyRejection | None:
    unknown = [nct_id for nct_id in action.trial_ids if nct_id not in state.candidates]
    if unknown:
        return PolicyRejection(
            reason=(
                f"{', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} not among the "
                "trials discovered so far. Only inspect trials a search has returned."
            )
        )

    # A candidate whose assessment was invalidated by a patient correction has
    # no current conclusion, so re-reading it is progress rather than a repeat.
    already = [
        nct_id
        for nct_id in action.trial_ids
        if state.candidate(nct_id).semantic_assessment is not None
        and state.candidate(nct_id).inspection_status
        in {
            CandidateLifecycle.INSPECTED,
            CandidateLifecycle.EVALUATED,
            CandidateLifecycle.SHORTLISTED,
        }
    ]
    if already:
        return PolicyRejection(
            reason=(
                f"{', '.join(already)} already been inspected. "
                "Inspect different trials, or use what you have."
            )
        )

    rejected = [
        nct_id
        for nct_id in action.trial_ids
        if state.candidate(nct_id).inspection_status is CandidateLifecycle.REJECTED
    ]
    if rejected:
        return PolicyRejection(
            reason=f"{', '.join(rejected)} already been ruled out by screening."
        )

    budget = state.resource_budget
    try:
        budget.check_inspection_batch(len(action.trial_ids))
    except ValueError as exc:
        return PolicyRejection(reason=str(exc))

    if not budget.inspections.can_consume(len(action.trial_ids)):
        return PolicyRejection(
            reason=(
                f"only {budget.inspections.remaining} deep inspections remain; "
                f"you asked for {len(action.trial_ids)}."
            )
        )
    return None


def _validate_question(
    action: AskUserAction, state: AgentState, tracker: ProgressTracker
) -> PolicyRejection | None:
    if tracker.has_seen(action_fingerprint(action)):
        return PolicyRejection(
            reason="that question has already been put to the patient."
        )

    for gap_id in action.knowledge_gap_ids:
        try:
            gap = state.gap_by_id(gap_id)
        except KeyError:
            return PolicyRejection(reason=f"{gap_id} is not an open question.")
        if gap.asked_before:
            # The patient already answered, possibly with "I don't know".
            # Asking again is interrogation, not information gathering.
            return PolicyRejection(
                reason=(
                    f"the patient has already been asked about {gap.concept} and could "
                    "not resolve it. Work with the uncertainty or finish."
                )
            )
    return None


def _validate_finish(action: FinishAction, state: AgentState) -> PolicyRejection | None:
    """An empty shortlist is valid. A dishonest one is not."""
    unknown = [nct_id for nct_id in action.ranked_trial_ids if nct_id not in state.candidates]
    if unknown:
        return PolicyRejection(
            reason=f"{', '.join(unknown)} were never discovered and cannot be recommended."
        )

    unassessed = [
        nct_id
        for nct_id in action.ranked_trial_ids
        if state.candidate(nct_id).semantic_assessment is None
    ]
    if unassessed:
        return PolicyRejection(
            reason=(
                f"{', '.join(unassessed)} have not been inspected and assessed. "
                "Inspect them first, or leave them out of the shortlist."
            )
        )

    failed = [
        nct_id
        for nct_id in action.ranked_trial_ids
        if state.candidate(nct_id).has_hard_failure
    ]
    if failed:
        return PolicyRejection(
            reason=(
                f"{', '.join(failed)} failed a hard eligibility check and cannot be "
                "presented as candidates."
            )
        )
    return None
