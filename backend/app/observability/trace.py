"""The developer-visible action trace.

What a reviewer reads to answer "did this thing actually decide anything?".
Each entry is the action taken, the agent's own one-line reason for taking it,
and what it produced.

**No private reasoning is stored here or anywhere else.** ``decision_summary``
is written deliberately by the agent for this record. It is an output, not a
window into hidden deliberation, and nothing in this module has access to the
latter.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.agent.contracts import ActionRecord, RuntimeModel


class ActionTrace(RuntimeModel):
    """An ordered, safe record of what the agent did."""

    records: list[ActionRecord[Any]] = Field(default_factory=list)

    def append(self, record: ActionRecord[Any]) -> None:
        self.records = [*self.records, record]

    def __len__(self) -> int:
        return len(self.records)

    @property
    def trajectory(self) -> tuple[str, ...]:
        """Just the action sequence.

        The single most useful artefact for proving the system is not a fixed
        pipeline: different patient states must produce different sequences.
        """
        return tuple(record.action_type for record in self.records)

    def render(self) -> str:
        """Human-readable timeline, as shown in developer mode."""
        lines: list[str] = []
        for record in self.records:
            lines.append(f"{record.step:02d} {record.action_type}")
            lines.append(f"   Reason: {record.decision_summary}")
            if record.result_summary:
                lines.append(f"   Outcome: {record.result_summary}")
        return "\n".join(lines)
