"""The orchestrator's action surface: exactly four choices, exactly one at a time.

The one-action-per-cycle invariant is expressed in the type system rather than
enforced by a check somewhere in the loop: :class:`OrchestratorDecision` holds a
single :data:`AgentAction`, so a decision containing two actions does not fail a
validation rule -- it fails to parse.

Every action carries a ``decision_summary``. It is required and non-empty
because an unexplained action is an unauditable one. It is the agent's own
concise statement of intent, not private reasoning.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.domain.common import (
    FrozenDomainModel,
    GapId,
    NctId,
    NonEmptyStr,
)
from app.domain.trial import SearchParameters

MAX_TRIALS_PER_INSPECTION_ACTION = 6
"""Structural ceiling on one inspection batch, per the specification.

The *policy* cap lives in ``AgentResourceBudget.max_trials_per_inspection`` and
may be tuned lower by configuration. This constant is the outer bound below
which any policy must sit -- it stops an absurd batch from ever reaching the
runtime, while leaving the tunable knob where operations can reach it.
"""


class ActionType(StrEnum):
    ASK_USER = "ASK_USER"
    SEARCH_TRIALS = "SEARCH_TRIALS"
    INSPECT_TRIALS = "INSPECT_TRIALS"
    FINISH = "FINISH"


class BaseAction(FrozenDomainModel):
    decision_summary: NonEmptyStr
    """Why this action, in one concise line, written for the trace."""


class AskUserAction(BaseAction):
    """Pause and ask the patient one high-value question.

    Execution stops here until an answer arrives. The UI always offers "I don't
    know" -- uncertainty is a valid answer that resolves nothing but tells the
    agent to stop asking.
    """

    action_type: Literal[ActionType.ASK_USER] = ActionType.ASK_USER
    question: NonEmptyStr
    knowledge_gap_ids: tuple[GapId, ...] = ()
    """Which gaps this question is meant to close."""


class SearchTrialsAction(BaseAction):
    """Discovery. Summary fields only.

    The model owns what to search for. The runtime owns how: endpoint mechanics,
    recruiting-only enforcement, field selection, page size, retries, timeouts.
    """

    action_type: Literal[ActionType.SEARCH_TRIALS] = ActionType.SEARCH_TRIALS
    search_intent: NonEmptyStr
    condition_terms: tuple[NonEmptyStr, ...] = Field(min_length=1)
    location: str | None = None
    additional_terms: tuple[NonEmptyStr, ...] = ()

    def to_parameters(self) -> SearchParameters:
        """Canonicalise for execution and duplicate detection."""
        return SearchParameters.normalized(
            condition_terms=self.condition_terms,
            location=self.location,
            additional_terms=self.additional_terms,
        )


class InspectTrialsAction(BaseAction):
    """Read selected trials closely.

    Batching is mechanical, not semantic: choosing six trials to inspect is one
    decision made on the evidence available, so it is one action.
    """

    action_type: Literal[ActionType.INSPECT_TRIALS] = ActionType.INSPECT_TRIALS
    trial_ids: tuple[NctId, ...] = Field(
        min_length=1, max_length=MAX_TRIALS_PER_INSPECTION_ACTION
    )

    @field_validator("trial_ids")
    @classmethod
    def _no_repeats(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("cannot inspect the same trial twice in one action")
        return value


class FinishAction(BaseAction):
    """Stop, with a ranked shortlist.

    An empty ``ranked_trial_ids`` is valid and sometimes correct. Zero honest
    candidates beats fabricated recommendations.
    """

    action_type: Literal[ActionType.FINISH] = ActionType.FINISH
    ranked_trial_ids: tuple[NctId, ...] = ()

    @field_validator("ranked_trial_ids")
    @classmethod
    def _no_repeats(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("a shortlist cannot list the same trial twice")
        return value

    @property
    def is_empty_shortlist(self) -> bool:
        return not self.ranked_trial_ids


AgentAction = Annotated[
    AskUserAction | SearchTrialsAction | InspectTrialsAction | FinishAction,
    Field(discriminator="action_type"),
]


class OrchestratorDecision(FrozenDomainModel):
    """One control cycle's output: one action, and nothing else.

    There is no list here, and ``extra="forbid"`` means a payload trying to
    smuggle a second action alongside the first is rejected at parse time.
    """

    action: AgentAction

    @property
    def action_type(self) -> ActionType:
        return self.action.action_type

    @property
    def pauses_execution(self) -> bool:
        return isinstance(self.action, AskUserAction)

    @property
    def terminates_run(self) -> bool:
        return isinstance(self.action, FinishAction)
