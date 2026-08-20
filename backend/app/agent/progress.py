"""Detecting when an agent is busy but getting nowhere.

Two mechanisms, both domain-agnostic.

**Fingerprints** identify an action by what it would *do*, not by how it was
phrased. Two searches for "Breast Cancer" and "breast cancer " are the same
search, and running the second one teaches nothing.

**Progress signals** measure whether a completed action changed anything that
matters. An action that runs, costs a model call, and moves no counter made no
progress -- which is exactly the loop this guards against. Counting steps
instead would be fooled by an agent diligently repeating itself.

Neither mechanism decides what to do about it. They report; the runtime acts.
"""

from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha256

from pydantic import Field

from app.agent.contracts import ProgressSignals, RuntimeModel


def fingerprint(*parts: str | Iterable[str]) -> str:
    """A stable identity for an action, insensitive to cosmetic differences.

    Iterables are sorted and de-duplicated, so inspecting trials in a different
    order is recognised as the same request.
    """
    pieces: list[str] = []
    for part in parts:
        if isinstance(part, str):
            pieces.append(part.strip().lower())
        else:
            pieces.append(",".join(sorted({item.strip().lower() for item in part})))
    return sha256("|".join(pieces).encode("utf-8")).hexdigest()[:16]


class ProgressTracker(RuntimeModel):
    """Remembers what has been tried, and whether it helped.

    The no-progress streak is the safety-critical number: it is what turns "the
    agent is exploring" into "the agent is stuck" without needing to understand
    the domain.
    """

    seen_fingerprints: dict[str, int] = Field(default_factory=dict)
    """Action fingerprint to the step that first performed it."""

    no_progress_streak: int = Field(default=0, ge=0)
    total_progress_actions: int = Field(default=0, ge=0)
    duplicates_blocked: int = Field(default=0, ge=0)

    def has_seen(self, action_fingerprint: str) -> bool:
        return action_fingerprint in self.seen_fingerprints

    def first_seen_at(self, action_fingerprint: str) -> int | None:
        return self.seen_fingerprints.get(action_fingerprint)

    def remember(self, action_fingerprint: str, *, step: int) -> None:
        self.seen_fingerprints = {
            **self.seen_fingerprints,
            action_fingerprint: self.seen_fingerprints.get(action_fingerprint, step),
        }

    def record_block(self) -> None:
        """A duplicate was refused. That is not progress, and it is not free."""
        self.duplicates_blocked += 1
        self.no_progress_streak += 1

    def record(self, signals: ProgressSignals) -> bool:
        """Fold in one action's outcome. Returns whether it made progress."""
        made_progress = signals.made_progress
        if made_progress:
            self.total_progress_actions += 1
            self.no_progress_streak = 0
        else:
            self.no_progress_streak += 1
        return made_progress

    def is_stalling(self, *, threshold: int) -> bool:
        """Enough consecutive dead ends to be worth telling the agent about."""
        return self.no_progress_streak >= threshold
