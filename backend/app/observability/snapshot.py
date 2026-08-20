"""Exportable evidence of what a run did.

A run snapshot answers "what happened, and what did it cost?" without carrying
anything a patient told us. It exists so a golden scenario can be re-checked
later, and so a presentation can cite figures that were actually recorded rather
than remembered.

**What is deliberately absent** matters more than what is present: no patient
messages, no fact values, no evidence text, no prompts, no provider output, no
reasoning, no credentials, no canonical state. What remains is counts, action
types, the agent's own one-line decision summaries, and trial identifiers.

Trial titles are included only for synthetic records. A real NCT ID plus a real
title, alongside a run that began with someone's medical history, is more
identifying together than either alone -- so live runs export identifiers only.

One honest limitation: a decision summary says what the agent searched for, and
that necessarily names the condition. A snapshot therefore reveals the subject
of the search even though it carries none of the patient's words. Snapshots are
for synthetic demo runs; exporting one from a real patient session would need a
further redaction pass.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field

from app.agent.contracts import RuntimeModel
from app.agent.runtime import RunOutcome
from app.domain.trial import CandidateLifecycle


class SnapshotAction(RuntimeModel):
    """One action, as evidence rather than as a log line."""

    step: int
    action: str
    decision_summary: str
    result_summary: str | None = None
    duration_ms: float | None = None
    blocked: bool = False


class SnapshotTrial(RuntimeModel):
    nct_id: str
    classification: str
    title: str | None = None
    """Present only for synthetic records; see the module docstring."""

    synthetic: bool = False


class RunSnapshot(RuntimeModel):
    """A complete, safe record of one run."""

    scenario: str
    captured_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    registry_mode: str = "unknown"
    model: str = "unknown"

    status: str
    trajectory: tuple[str, ...] = ()
    actions: tuple[SnapshotAction, ...] = ()

    searches: int = 0
    clarifications: int = 0
    trials_discovered: int = 0
    trials_inspected: int = 0
    hard_rejects: int = 0
    semantic_evaluations: int = 0
    avoided_model_calls: int = 0
    duplicates_blocked: int = 0
    assessments_invalidated: int = 0
    failures: int = 0

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_ms: float = 0.0

    shortlist: tuple[SnapshotTrial, ...] = ()

    @property
    def inspection_rate(self) -> float | None:
        if not self.trials_discovered:
            return None
        return self.trials_inspected / self.trials_discovered

    def render(self) -> str:
        """A few lines a human can read out during a presentation."""
        rate = self.inspection_rate
        selectivity = (
            f"{self.trials_inspected}/{self.trials_discovered} inspected"
            f" ({rate:.0%})" if rate is not None else "nothing discovered"
        )
        return "\n".join(
            (
                f"{self.scenario}: {self.status}",
                "  " + " -> ".join(self.trajectory or ("(no actions)",)),
                f"  {selectivity}, {self.hard_rejects} ruled out by screening, "
                f"{self.avoided_model_calls} model calls avoided",
                f"  {len(self.shortlist)} shortlisted, {self.model_calls} model calls, "
                f"{self.elapsed_ms / 1000:.1f}s",
            )
        )

    def write(self, directory: Path, *, name: str | None = None) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name or self.scenario}.json"
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return path


def capture(
    outcome: RunOutcome, *, scenario: str, registry_mode: str = "unknown", model: str = "unknown"
) -> RunSnapshot:
    """Build a snapshot from a finished (or paused) run."""
    state = outcome.state
    metrics = outcome.metrics

    hard_rejects = sum(
        1
        for candidate in state.candidates.values()
        if candidate.inspection_status is CandidateLifecycle.REJECTED
    )
    evaluations = sum(
        1
        for candidate in state.candidates.values()
        if candidate.semantic_assessment is not None
    )

    shortlist: list[SnapshotTrial] = []
    for nct_id in state.completion.ranked_trial_ids:
        candidate = state.candidates.get(nct_id)
        if candidate is None or candidate.semantic_assessment is None:
            continue
        synthetic = candidate.summary.synthetic
        shortlist.append(
            SnapshotTrial(
                nct_id=nct_id,
                classification=candidate.semantic_assessment.classification.value,
                title=candidate.summary.title if synthetic else None,
                synthetic=synthetic,
            )
        )

    return RunSnapshot(
        scenario=scenario,
        registry_mode=registry_mode,
        model=model,
        status=state.completion.status.value,
        trajectory=outcome.trajectory,
        actions=tuple(
            SnapshotAction(
                step=record.step,
                action=record.action_type,
                decision_summary=record.decision_summary,
                result_summary=record.result_summary,
                duration_ms=record.duration_ms,
                blocked=(record.result_summary or "").startswith("That action was rejected"),
            )
            for record in outcome.trace.records
        ),
        searches=metrics.searches,
        clarifications=metrics.clarifications,
        trials_discovered=state.discovered_count,
        trials_inspected=state.inspected_count,
        hard_rejects=hard_rejects,
        semantic_evaluations=evaluations,
        avoided_model_calls=metrics.avoided_model_calls,
        duplicates_blocked=metrics.duplicates_blocked,
        assessments_invalidated=metrics.assessments_invalidated,
        failures=metrics.failures,
        model_calls=metrics.model_calls,
        input_tokens=metrics.input_tokens,
        output_tokens=metrics.output_tokens,
        elapsed_ms=metrics.elapsed_ms,
        shortlist=tuple(shortlist),
    )


VERBATIM_RUN = 6
"""How many consecutive patient words count as a quotation rather than a
coincidence. Six is long enough that clinical phrasing does not trip it."""

UNSAFE_MARKERS = (
    "chain_of_thought",
    "reasoning_content",
    "instructions",
    "sk-proj",
    "xai-",
    "api_key",
    "patient_profile",
    "evidence_text",
)


def is_safe_to_export(snapshot: RunSnapshot, *, patient_message: str = "") -> tuple[bool, str]:
    """Check a snapshot before it is written anywhere.

    Cheap and blunt on purpose. The guarantee comes from what `capture` puts in,
    not from this -- but a scan that would catch a future field carrying patient
    text is worth the few lines.
    """
    serialised = snapshot.model_dump_json().lower()

    for marker in UNSAFE_MARKERS:
        if marker in serialised:
            return False, f"snapshot contains {marker!r}"

    # Phrases, not words. A decision summary legitimately names the disease it
    # searched for -- "searched Denmark for pancreatic cancer trials" is
    # operational text, not copied patient prose. What must never appear is a
    # run of the patient's own words.
    if patient_message:
        words = patient_message.split()
        for start in range(len(words) - VERBATIM_RUN + 1):
            phrase = " ".join(words[start : start + VERBATIM_RUN]).lower()
            if phrase in serialised:
                return False, f"snapshot quotes the patient: {phrase!r}"

    return True, "safe"


def load(path: Path) -> RunSnapshot:
    return RunSnapshot.model_validate(json.loads(path.read_text(encoding="utf-8")))
