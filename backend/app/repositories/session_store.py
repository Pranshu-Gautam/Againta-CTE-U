"""In-memory sessions.

One session owns one :class:`AgentRuntime`, which owns one canonical
``AgentState``. Sessions are fully isolated: nothing is shared between them
except the long-lived HTTP and provider clients, which are stateless.

**Why the lock matters.** A patient can double-submit, or a UI can retry. Two
requests mutating one ``AgentState`` concurrently would interleave step
counters, budget consumption and fact application -- corrupting the one thing
the whole design treats as authoritative. Each session therefore has its own
``asyncio.Lock``, so requests to the *same* session serialise while requests to
*different* sessions stay fully concurrent.

No database. Sessions live for the process and are gone on restart; that is a
documented limitation, not an oversight.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.agent.runtime import AgentRuntime


class SessionNotFoundError(LookupError):
    """No session with that identifier. Distinct from an empty result."""

    def __init__(self, session_id: str) -> None:
        super().__init__(session_id)
        self.session_id = session_id


@dataclass
class Session:
    """One patient conversation and the runtime carrying it."""

    session_id: str
    runtime: AgentRuntime
    created_at: datetime
    updated_at: datetime
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    message_count: int = 0

    def touch(self) -> None:
        self.updated_at = datetime.now(UTC)
        self.message_count += 1


class SessionStore:
    """A dictionary with a lock discipline. Deliberately no more than that."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def create(self, runtime: AgentRuntime) -> Session:
        now = datetime.now(UTC)
        session = Session(
            session_id=runtime.state.session_id,
            runtime=runtime,
            created_at=now,
            updated_at=now,
        )
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> Session:
        try:
            return self._sessions[session_id]
        except KeyError as exc:
            raise SessionNotFoundError(session_id) from exc

    def exists(self, session_id: str) -> bool:
        return session_id in self._sessions

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def clear(self) -> None:
        self._sessions.clear()

    @property
    def count(self) -> int:
        return len(self._sessions)
