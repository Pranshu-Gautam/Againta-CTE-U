"""Public request and response shapes.

Dedicated types, not domain models. The privacy boundary is easier to hold when
it is a boundary you can read: everything a client sees is declared here, so
"what does the API expose?" is answered by one file rather than by tracing what
happens to leak through a serializer.

Never crosses this line: hidden reasoning, prompts, raw provider output, raw
registry JSON, internal exception detail, credentials, or a dump of canonical
state. Patient fact IDs appear only in the developer view.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.eligibility import EligibilityClassification
from app.domain.state import RunStatus
from app.rendering.result_renderer import SAFETY_NOTICE, PatientTrialResult

MessageText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


class PublicModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


class TransportStatus(StrEnum):
    """What the client should do next.

    Deliberately distinguishes the ways a run can end. A completed run with no
    trials and a run that stopped because the registry was unreachable are very
    different messages to show a patient, and collapsing them would be the
    dishonesty this whole system is built to avoid.
    """

    RUNNING = "RUNNING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    FAILED = "FAILED"


_STATUS_MAP: dict[RunStatus, TransportStatus] = {
    RunStatus.RUNNING: TransportStatus.RUNNING,
    RunStatus.AWAITING_USER: TransportStatus.WAITING_FOR_USER,
    RunStatus.COMPLETED: TransportStatus.COMPLETED,
    RunStatus.TERMINATED_BUDGET_EXHAUSTED: TransportStatus.BUDGET_EXHAUSTED,
    RunStatus.TERMINATED_NO_PROGRESS: TransportStatus.PARTIAL,
    RunStatus.FAILED: TransportStatus.FAILED,
}


def to_transport_status(status: RunStatus) -> TransportStatus:
    return _STATUS_MAP[status]


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------


class CreateSessionRequest(PublicModel):
    """Optional opening message, so a UI can create and send in one call."""

    message: MessageText | None = None


class MessageRequest(PublicModel):
    message: MessageText


# --------------------------------------------------------------------------
# Patient-facing views
# --------------------------------------------------------------------------


class UnderstandingItem(PublicModel):
    """One thing we believe, in the patient's terms.

    Provenance is translated, not exposed: "you told us" and "we assumed" mean
    something to a patient; ``MODEL_NORMALIZATION`` does not.
    """

    concept: str
    value: str
    note: str | None = None
    needs_confirmation: bool = False


class ClarificationView(PublicModel):
    question: str
    why_it_matters: str | None = None


class ConflictView(PublicModel):
    """Contradictory information the patient has given.

    Patient mode shows ``concept`` and the prompt to clarify; the candidate
    values are for developer mode. Neither side is chosen for the patient.
    """

    concept: str
    description: str
    values: tuple[str, ...] = ()


class EvidenceView(PublicModel):
    """One criterion, read against the patient. Developer mode only."""

    criterion: str
    criterion_type: str
    outcome: str
    reasoning: str
    materiality: str
    explanation: str
    missing_information: str | None = None


class TrialResultView(PublicModel):
    nct_id: str
    title: str
    phase: str
    status: str
    nearest_location: str | None = None
    classification: EligibilityClassification
    why_it_may_fit: tuple[str, ...] = ()
    why_it_may_not_fit: tuple[str, ...] = ()
    needs_confirmation: tuple[str, ...] = ()
    registry_url: str | None = None
    synthetic: bool = False
    requires_clinical_confirmation: bool = True
    evidence: tuple[EvidenceView, ...] = ()
    """Populated in developer mode only."""

    @classmethod
    def of(
        cls, result: PatientTrialResult, evidence: tuple[EvidenceView, ...] = ()
    ) -> TrialResultView:
        return cls(
            nct_id=result.nct_id,
            title=result.title,
            phase=result.phase,
            status=result.status,
            nearest_location=result.nearest_location,
            classification=result.classification,
            why_it_may_fit=result.why_it_may_fit,
            why_it_may_not_fit=result.why_it_may_not_fit,
            needs_confirmation=result.needs_confirmation,
            registry_url=result.registry_url,
            synthetic=result.synthetic,
            requires_clinical_confirmation=result.requires_clinical_confirmation,
            evidence=evidence,
        )


# --------------------------------------------------------------------------
# Developer view
# --------------------------------------------------------------------------


class TraceEntryView(PublicModel):
    """One action, with the agent's own stated reason. Never its reasoning."""

    step: int
    action: str
    decision_summary: str
    result_summary: str | None = None
    duration_ms: float | None = None


class MetricsView(PublicModel):
    steps: int = 0
    searches: int = 0
    clarifications: int = 0
    trials_discovered: int = 0
    trials_inspected: int = 0
    model_calls: int = 0
    avoided_model_calls: int = 0
    duplicates_blocked: int = 0
    failures: int = 0
    assessments_invalidated: int = 0
    elapsed_ms: float = 0.0
    inspection_rate: float | None = None


class FailureView(PublicModel):
    """Sanitized. A category and a sentence a patient could read."""

    category: str
    message: str


# --------------------------------------------------------------------------
# Session response
# --------------------------------------------------------------------------


class SessionResponse(PublicModel):
    """Everything a client needs to render the current state of a session."""

    session_id: str
    status: TransportStatus
    safety_notice: str = SAFETY_NOTICE
    clarification: ClarificationView | None = None
    understanding: tuple[UnderstandingItem, ...] = ()
    conflicts: tuple[ConflictView, ...] = ()
    in_progress: str | None = None
    """The action running right now, when one is. Grounds live progress."""

    completed_actions: tuple[str, ...] = ()
    """Action types already carried out, oldest first.

    Action *types* only -- no reasons, no summaries. Patient mode needs to
    show honest progress ("Searched recruiting trials") without receiving the
    developer trace, and a bare list of verbs carries no patient data."""

    results: tuple[TrialResultView, ...] = ()
    other_reviewed: tuple[TrialResultView, ...] = ()
    summary: str | None = None
    failure: FailureView | None = None
    message_count: int = 0
    trace: tuple[TraceEntryView, ...] = ()
    metrics: MetricsView | None = None

    @property
    def is_waiting(self) -> bool:
        return self.status is TransportStatus.WAITING_FOR_USER


class SessionCreatedResponse(PublicModel):
    session_id: str
    status: TransportStatus = TransportStatus.RUNNING


class HealthResponse(PublicModel):
    """Process liveness only.

    Calls neither the model nor the registry: a health check that depends on
    third parties reports their outages as our own, and gets hammered.
    """

    status: str = "ok"
    version: str = "0.1.0"
    sessions: int = 0
    provider: str
    credentials_configured: bool
    registry_mode: str = "live"
    """Which registry is behind this process, ``live`` or ``fixture``.

    Reported because the alternative is an operator serving synthetic studies
    while believing they are real ones. The UI labels every synthetic record
    too, but a health check that cannot answer "which mode am I in" is the
    wrong place to be coy.
    """


class ErrorResponse(PublicModel):
    error: str
    detail: str | None = None
    session_id: str | None = None


DEVELOPER_QUERY_DESCRIPTION = (
    "Include the action trace and metrics. Safe to expose: no reasoning, "
    "prompts or provider output are recorded anywhere."
)
DeveloperFlag = Annotated[bool, Field(description=DEVELOPER_QUERY_DESCRIPTION)]
