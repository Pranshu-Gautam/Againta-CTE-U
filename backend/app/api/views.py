"""Building public responses from canonical state.

Pure translation: canonical state in, DTOs out. No decisions are made here --
if this module ever needs to work out what a trial means, the logic is in the
wrong layer.

The interesting part is what it drops. Fact IDs, provenance enums, evidence
structures, screening internals and raw registry fields all stop here unless the
developer view explicitly asks for the safe subset.
"""

from __future__ import annotations

from app.agent.runtime import RunOutcome
from app.api.schemas import (
    ClarificationView,
    ConflictView,
    EvidenceView,
    FailureView,
    MetricsView,
    SessionResponse,
    TraceEntryView,
    TrialResultView,
    UnderstandingItem,
    to_transport_status,
)
from app.domain.patient import FactSource, PatientFact
from app.domain.state import AgentState, RunStatus
from app.rendering.result_renderer import render_other_reviewed, render_shortlist
from app.repositories.session_store import Session

_SOURCE_NOTES: dict[FactSource, str | None] = {
    FactSource.PATIENT_EXPLICIT: None,
    FactSource.PATIENT_CORRECTION: "you corrected this",
    FactSource.MODEL_NORMALIZATION: None,
    FactSource.PATIENT_UNCERTAIN: "you weren't sure",
    FactSource.PATIENT_UNKNOWN: "you didn't know",
    FactSource.MODEL_INFERENCE: "we assumed this from what you said",
}

_FAILURE_MESSAGES: dict[RunStatus, tuple[str, str]] = {
    RunStatus.FAILED: (
        "SERVICE_UNAVAILABLE",
        "The search could not be completed because a service it depends on was "
        "unavailable. Your answers have been kept -- please try again.",
    ),
    RunStatus.TERMINATED_BUDGET_EXHAUSTED: (
        "SEARCH_LIMIT_REACHED",
        "The search reached its limit before finishing. Anything already found is "
        "shown below.",
    ),
    RunStatus.TERMINATED_NO_PROGRESS: (
        "NO_FURTHER_PROGRESS",
        "Further searching stopped producing new information, so the search was "
        "concluded. Anything already found is shown below.",
    ),
}


def build_session_response(
    session: Session, *, developer: bool = False
) -> SessionResponse:
    """Render a session for a client."""
    state = session.runtime.state
    completion = state.completion

    return SessionResponse(
        session_id=session.session_id,
        status=to_transport_status(completion.status),
        clarification=_clarification(state),
        understanding=_understanding(state),
        conflicts=_conflicts(state, developer=developer),
        in_progress=state.current_action,
        completed_actions=tuple(record.action_type for record in state.actions),
        results=tuple(
            TrialResultView.of(item, _evidence(state, item.nct_id, developer))
            for item in render_shortlist(state)
        ),
        other_reviewed=tuple(
            TrialResultView.of(item, _evidence(state, item.nct_id, developer))
            for item in render_other_reviewed(state)
        ),
        summary=completion.summary if not completion.is_awaiting_user else None,
        failure=_failure(state),
        message_count=session.message_count,
        trace=_trace(session) if developer else (),
        metrics=_metrics(session) if developer else None,
    )


def _conflicts(state: AgentState, *, developer: bool) -> tuple[ConflictView, ...]:
    """Surface contradictions without resolving them.

    The candidate values are withheld from patient mode: showing "breast cancer
    vs ovarian cancer" back to someone who just told us they are unsure is
    unhelpful, and the agent is about to ask anyway.
    """
    profile = state.patient_profile
    views: list[ConflictView] = []

    for conflict in profile.open_conflicts():
        values: tuple[str, ...] = ()
        if developer:
            found: list[str] = []
            for fact_id in conflict.fact_ids:
                try:
                    found.append(str(profile.fact_by_id(fact_id).value))
                except KeyError:  # pragma: no cover - ids come from the profile
                    continue
            values = tuple(found)
        views.append(
            ConflictView(
                concept=_readable_concept(conflict.concept),
                description=conflict.description,
                values=values,
            )
        )
    return tuple(views)


def _evidence(
    state: AgentState, nct_id: str, developer: bool
) -> tuple[EvidenceView, ...]:
    """Per-criterion evidence, developer mode only."""
    if not developer:
        return ()
    candidate = state.candidates.get(nct_id)
    if candidate is None or candidate.semantic_assessment is None:
        return ()

    assessment = candidate.semantic_assessment
    views = [
        EvidenceView(
            criterion=item.trial_evidence,
            criterion_type=item.criterion_type.value,
            outcome=item.outcome.value,
            reasoning=item.reasoning_type.value,
            materiality=item.materiality.value,
            explanation=item.explanation,
            missing_information=item.missing_information,
        )
        for item in assessment.all_evidence
    ]
    # Deterministic checks first: they are the ones that cannot be argued with.
    views.extend(
        EvidenceView(
            criterion=check.trial_requirement or check.type.value,
            criterion_type=check.type.value,
            outcome=check.result.value,
            reasoning="DETERMINISTIC",
            materiality="MATERIAL",
            explanation=check.explanation,
        )
        for check in assessment.hard_failures
    )
    return tuple(views)


def _clarification(state: AgentState) -> ClarificationView | None:
    if not state.completion.is_awaiting_user:
        return None
    question = state.completion.summary
    if not question:
        return None

    gaps = [gap for gap in state.open_gaps() if gap.asked_before]
    why = None
    if gaps:
        affected = len(gaps[0].related_trial_ids)
        if affected:
            why = (
                f"This affects {affected} of the trials found so far."
                if affected > 1
                else "This affects one of the trials found so far."
            )
    return ClarificationView(question=question, why_it_matters=why)


def _understanding(state: AgentState) -> tuple[UnderstandingItem, ...]:
    """The profile in plain language, with provenance translated not exposed."""
    items: list[UnderstandingItem] = []
    for fact in state.patient_profile.active_facts():
        items.append(
            UnderstandingItem(
                concept=_readable_concept(fact.concept),
                value=_readable_value(fact),
                note=_SOURCE_NOTES.get(fact.source_type),
                needs_confirmation=fact.requires_confirmation,
            )
        )
    return tuple(items)


def _readable_concept(concept: str) -> str:
    label = concept.replace("_", " ").replace(":", ": ")
    return label[:1].upper() + label[1:]


def _readable_value(fact: PatientFact) -> str:
    if fact.is_unknown:
        return "not known"
    return str(fact.value)


def _failure(state: AgentState) -> FailureView | None:
    """A dependency failure must never read as "no trials matched"."""
    entry = _FAILURE_MESSAGES.get(state.completion.status)
    if entry is None:
        return None
    category, message = entry
    return FailureView(category=category, message=message)


def _trace(session: Session) -> tuple[TraceEntryView, ...]:
    return tuple(
        TraceEntryView(
            step=record.step,
            action=record.action_type,
            decision_summary=record.decision_summary,
            result_summary=record.result_summary,
            duration_ms=record.duration_ms,
        )
        for record in session.runtime.trace.records
    )


def _metrics(session: Session) -> MetricsView:
    metrics = session.runtime.metrics
    state = session.runtime.state
    return MetricsView(
        steps=metrics.steps,
        searches=metrics.searches,
        clarifications=metrics.clarifications,
        trials_discovered=state.discovered_count,
        trials_inspected=state.inspected_count,
        model_calls=metrics.model_calls,
        avoided_model_calls=metrics.avoided_model_calls,
        duplicates_blocked=metrics.duplicates_blocked,
        failures=metrics.failures,
        assessments_invalidated=metrics.assessments_invalidated,
        elapsed_ms=metrics.elapsed_ms,
        inspection_rate=state.inspection_rate,
    )


def outcome_status_is_failure(outcome: RunOutcome) -> bool:
    return outcome.status is RunStatus.FAILED
