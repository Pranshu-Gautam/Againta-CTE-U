"""The one autonomous component.

Given a projected context, it chooses a single semantic action. That is its
entire surface: it holds no state, executes nothing, and calls no tool. The
runtime projects, asks, validates, executes, and asks again.

Turning the model's flat response into exactly one typed action is what makes
"one semantic action per cycle" structural rather than aspirational. There is no
representation here in which two actions can be returned.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import Field, ValidationError

from app.agent.contracts import RuntimeModel
from app.agent.model import ModelOutputError, StructuredModel
from app.agent.projector import OrchestratorContext
from app.agent.prompts.orchestrator import (
    DECISION_SCHEMA_NAME,
    ORCHESTRATOR_INSTRUCTIONS,
    build_decision_schema,
)
from app.domain.actions import (
    ActionType,
    AgentAction,
    AskUserAction,
    FinishAction,
    InspectTrialsAction,
    OrchestratorDecision,
    SearchTrialsAction,
)


class DecisionOutcome(RuntimeModel):
    """One decision, plus what it cost."""

    decision: OrchestratorDecision
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def action(self) -> AgentAction:
        return self.decision.action


class Orchestrator:
    """Chooses the next action. Owns judgment, owns nothing else."""

    def __init__(self, model: StructuredModel) -> None:
        self._model = model

    @property
    def model_version(self) -> str:
        return self._model.config.version_tag

    async def decide(self, context: OrchestratorContext) -> DecisionOutcome:
        """Ask for one action and parse it into a typed decision.

        Raises :class:`ModelOutputError` when the response cannot be read as a
        valid action. Retrying is the runtime's call, not this method's -- it
        knows about budgets and corrective observations; this does not.
        """
        result = await self._model.complete(
            instructions=ORCHESTRATOR_INSTRUCTIONS,
            input_text=context.render(),
            schema_name=DECISION_SCHEMA_NAME,
            schema=build_decision_schema(),
        )
        action = _to_action(result.payload)
        return DecisionOutcome(
            decision=OrchestratorDecision(action=action),
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
        )


def _to_action(payload: dict[str, Any]) -> AgentAction:
    """Read the flat response as exactly one typed action."""
    raw_type = payload.get("action_type")
    try:
        action_type = ActionType(str(raw_type))
    except ValueError as exc:
        raise ModelOutputError(
            "the response did not name a known action", detail=str(raw_type)
        ) from exc

    summary = _text(payload.get("decision_summary")) or "no reason given"

    try:
        if action_type is ActionType.SEARCH_TRIALS:
            return SearchTrialsAction(
                decision_summary=summary,
                search_intent=_text(payload.get("search_intent")) or summary,
                condition_terms=_strings(payload.get("condition_terms")),
                location=_text(payload.get("location")),
                additional_terms=_strings(payload.get("additional_terms")),
            )
        if action_type is ActionType.INSPECT_TRIALS:
            return InspectTrialsAction(
                decision_summary=summary, trial_ids=_strings(payload.get("trial_ids"))
            )
        if action_type is ActionType.ASK_USER:
            return AskUserAction(
                decision_summary=summary,
                question=_text(payload.get("question")) or "",
                knowledge_gap_ids=_gap_ids(payload.get("knowledge_gap_ids")),
            )
        return FinishAction(
            decision_summary=summary,
            ranked_trial_ids=_strings(payload.get("ranked_trial_ids")),
        )
    except ValidationError as exc:
        raise ModelOutputError(
            f"the {action_type} action was not well formed", detail=_first_error(exc)
        ) from exc


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


_GAP_ID = re.compile(r"^gap_[a-z0-9]{12}$")


def _gap_ids(value: Any) -> tuple[str, ...]:
    """Keep only references that could name a real gap; drop the rest.

    Gap IDs annotate *which* open question an ASK_USER would close. They are
    advisory: the question itself is the action. Live probing found a model
    facing a contradiction -- which is a conflict, not a gap, so no valid ID
    existed -- inventing ``condition_diagnosis_conflict`` to express the link.
    The strict pattern then rejected the whole action, discarding a correct and
    well-phrased question, three times over, and failing the run.

    Dropping unusable references costs nothing: the validator independently
    rejects any surviving ID that is not an open gap.
    """
    return tuple(item for item in _strings(value) if _GAP_ID.match(item))


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return str(exc)
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    return f"{location}: {first.get('msg', '')}".strip(": ")
