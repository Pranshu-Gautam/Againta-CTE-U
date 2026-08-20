"""The Profile Reconciler: an intelligent function, not an agent.

It answers one question -- *what did the latest patient message change about
what we know?* -- and returns a :class:`ProfilePatch`. It cannot search, choose
the next action, address the patient, or end the run. The orchestrator calls it;
it calls nothing.

**Data minimisation.** The model sees the new message, the active facts, open
conflicts, the question we asked, and the open gaps. It does not see trials,
search results, budgets, action history, or the rest of the conversation. That
is a privacy property and a quality property at once: a narrow input is a
narrow task.

**Untrusted output.** Everything coming back is validated -- against the schema,
against the provenance rules, and against the patient's actual words -- before
any of it is applied. Rejection is total: a patch either applies whole or not at
all, so a single fabricated quote can never leave the profile half-updated.

**Bounded retries.** Invalid output is retried with a concise correction, twice
at most, and then the call fails cleanly rather than looping.
"""

from __future__ import annotations

import json

from pydantic import Field, ValidationError

from app.agent.model import (
    ModelError,
    ModelOutputError,
    ModelResult,
    StructuredModel,
)
from app.agent.prompts.reconciler import (
    PATCH_SCHEMA_NAME,
    RECONCILER_INSTRUCTIONS,
    build_patch_schema,
)
from app.domain.common import FrozenDomainModel
from app.domain.patient import FactConflict, KnowledgeGap, PatientFact, PatientProfile
from app.patient.patch import ProfilePatch, ungrounded_evidence

MAX_ATTEMPTS = 3
"""Total attempts, not extra ones. Two corrections, then give up."""


class ReconcilerInput(FrozenDomainModel):
    """Exactly what the reconciler needs, and nothing else."""

    new_user_message: str
    active_facts: tuple[PatientFact, ...] = ()
    open_conflicts: tuple[FactConflict, ...] = ()
    pending_question: str | None = None
    open_gaps: tuple[KnowledgeGap, ...] = ()

    @classmethod
    def for_message(
        cls,
        message: str,
        profile: PatientProfile,
        *,
        pending_question: str | None = None,
        open_gaps: tuple[KnowledgeGap, ...] = (),
    ) -> ReconcilerInput:
        return cls(
            new_user_message=message,
            active_facts=profile.active_facts(),
            open_conflicts=profile.open_conflicts(),
            pending_question=pending_question,
            open_gaps=open_gaps,
        )

    def render(self) -> str:
        """Build the model input.

        Facts are rendered as compact lines rather than full JSON dumps: the
        model needs the id, the claim and its standing, not internal bookkeeping.
        """
        sections: list[str] = []

        if self.pending_question:
            sections.append(f"QUESTION WE ASKED\n{self.pending_question}")

        sections.append(f"PATIENT MESSAGE\n{self.new_user_message}")

        if self.active_facts:
            lines = [_render_fact(fact) for fact in self.active_facts]
            sections.append("CURRENTLY RECORDED\n" + "\n".join(lines))
        else:
            sections.append("CURRENTLY RECORDED\n(nothing recorded yet)")

        if self.open_conflicts:
            lines = [
                f"- {conflict.id} [{conflict.concept}] {conflict.description} "
                f"(facts: {', '.join(conflict.fact_ids)})"
                for conflict in self.open_conflicts
            ]
            sections.append("UNRESOLVED CONTRADICTIONS\n" + "\n".join(lines))

        if self.open_gaps:
            lines = [f"- {gap.id} [{gap.concept}] {gap.reason}" for gap in self.open_gaps]
            sections.append("OPEN QUESTIONS\n" + "\n".join(lines))

        return "\n\n".join(sections)


def _render_fact(fact: PatientFact) -> str:
    value = "unknown" if fact.value is None else fact.value
    flags = []
    if fact.requires_confirmation:
        flags.append("needs confirmation")
    suffix = f" ({', '.join(flags)})" if flags else ""
    return (
        f"- {fact.id} [{fact.concept}] {value} "
        f"<{fact.source_type}, {fact.certainty}>{suffix}"
    )


class ReconciliationResult(FrozenDomainModel):
    """A validated patch, plus what it cost to get it."""

    patch: ProfilePatch
    attempts: int = Field(ge=1)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    model_version: str = ""

    @property
    def changed_anything(self) -> bool:
        return not self.patch.is_empty


class ProfileReconciler:
    """Turns a patient message into a validated profile patch."""

    def __init__(self, model: StructuredModel, *, max_attempts: int = MAX_ATTEMPTS) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._model = model
        self._max_attempts = max_attempts

    @property
    def model_version(self) -> str:
        return self._model.config.version_tag

    async def reconcile(self, request: ReconcilerInput) -> ReconciliationResult:
        """Ask what changed, and refuse anything that does not hold up.

        Raises :class:`ModelOutputError` if the model cannot produce a valid,
        grounded patch within the attempt budget. Nothing is mutated here in any
        case -- applying the patch is a separate, explicit step.
        """
        schema = build_patch_schema()
        base_input = request.render()
        correction: str | None = None
        last_problem = "unknown"

        for attempt in range(1, self._max_attempts + 1):
            input_text = base_input if correction is None else f"{base_input}\n\n{correction}"

            result = await self._model.complete(
                instructions=RECONCILER_INSTRUCTIONS,
                input_text=input_text,
                schema_name=PATCH_SCHEMA_NAME,
                schema=schema,
            )

            try:
                patch = self._validate(result, request)
            except ModelOutputError as exc:
                last_problem = exc.message
                if attempt == self._max_attempts:
                    raise
                correction = (
                    "CORRECTION REQUIRED\n"
                    f"Your previous response was rejected: {exc.message}. "
                    "Return a corrected response. Quote the patient verbatim in "
                    "evidence_text, and record only what the message supports."
                )
                continue

            return ReconciliationResult(
                patch=patch,
                attempts=attempt,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                model_version=result.model_version or self.model_version,
            )

        raise ModelOutputError(  # pragma: no cover - loop always returns or raises
            "the model could not produce a valid patch", detail=last_problem
        )

    def _validate(self, result: ModelResult, request: ReconcilerInput) -> ProfilePatch:
        """Schema shape, provenance rules, references, and grounding."""
        try:
            patch = ProfilePatch.model_validate(result.payload)
        except ValidationError as exc:
            raise ModelOutputError(
                "the patch did not match the required shape",
                detail=_first_error(exc),
            ) from exc

        # Provenance rules live on PatientFact. Building throwaway facts here
        # surfaces a violation before anything is staged.
        for proposal in patch.proposed_facts:
            try:
                proposal.to_fact(
                    fact_id="fact_000000000000", turn_id="turn_000000000000", step=0
                )
            except ValidationError as exc:
                raise ModelOutputError(
                    f"fact '{proposal.concept}' violates the provenance rules",
                    detail=_first_error(exc),
                ) from exc

        known_ids = {fact.id for fact in request.active_facts}
        for item in patch.supersede_facts:
            if item.fact_id not in known_ids:
                raise ModelOutputError(
                    "the patch supersedes a fact that is not currently recorded",
                    detail=item.fact_id,
                )

        for conflict in patch.create_conflicts:
            for fact_id in conflict.existing_fact_ids:
                if fact_id not in known_ids:
                    raise ModelOutputError(
                        "a conflict references a fact that is not currently recorded",
                        detail=fact_id,
                    )
            for index in conflict.new_fact_indexes:
                if index >= len(patch.add_facts):
                    raise ModelOutputError(
                        "a conflict references a fact the patch does not add",
                        detail=f"index {index} of {len(patch.add_facts)}",
                    )

        open_conflict_ids = {conflict.id for conflict in request.open_conflicts}
        for resolution in patch.resolve_conflicts:
            if resolution.conflict_id not in open_conflict_ids:
                raise ModelOutputError(
                    "the patch resolves a contradiction that is not open",
                    detail=resolution.conflict_id,
                )

        open_gap_ids = {gap.id for gap in request.open_gaps}
        for gap_id in patch.resolved_gap_ids:
            if gap_id not in open_gap_ids:
                raise ModelOutputError(
                    "the patch closes a question that is not open", detail=gap_id
                )

        fabricated = ungrounded_evidence(patch, request.new_user_message)
        if fabricated:
            raise ModelOutputError(
                "evidence was not found in the patient's message",
                detail=json.dumps(fabricated[:3]),
            )

        return patch


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return str(exc)
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    return f"{location}: {first.get('msg', '')}".strip(": ")


__all__ = [
    "MAX_ATTEMPTS",
    "ModelError",
    "ProfileReconciler",
    "ReconcilerInput",
    "ReconciliationResult",
]
