"""Session endpoints.

Thin by construction. Each handler resolves a session, takes its lock, hands
the message to the runtime, and renders the result. There is no orchestration,
no eligibility logic, no ranking and no medical reasoning in this file -- if a
decision needs making, it belongs behind ``AgentRuntime``.

``runtime.submit`` absorbs the only branching that would otherwise live here:
a fresh session starts, a paused one resumes, a concluded one reopens. The
transport does not need to know which.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.schemas import (
    CreateSessionRequest,
    MessageRequest,
    SessionCreatedResponse,
    SessionResponse,
)
from app.api.views import build_session_response
from app.composition import ApplicationContext
from app.repositories.session_store import Session, SessionNotFoundError

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def get_context(request: Request) -> ApplicationContext:
    context = getattr(request.app.state, "context", None)
    if context is None:  # pragma: no cover - lifespan always sets it
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="the application is not ready",
        )
    assert isinstance(context, ApplicationContext)
    return context


def _resolve(context: ApplicationContext, session_id: str) -> Session:
    try:
        return context.sessions.get(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="session not found"
        ) from exc


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SessionCreatedResponse)
async def create_session(
    body: CreateSessionRequest | None = None,
    context: ApplicationContext = Depends(get_context),
) -> SessionCreatedResponse:
    """Open a session. An opening message may be sent separately."""
    runtime = context.build_runtime()
    session = context.sessions.create(runtime)
    return SessionCreatedResponse(session_id=session.session_id)


@router.post("/{session_id}/messages", response_model=SessionResponse)
async def post_message(
    session_id: str,
    body: MessageRequest,
    developer: bool = Query(default=False),
    context: ApplicationContext = Depends(get_context),
) -> SessionResponse:
    """Send a patient message and run until the agent pauses or concludes.

    Only the new message is reconciled. Prior turns are never replayed --
    canonical state is the memory, which is why a correction sent now still
    invalidates exactly the assessments that depended on what it changed.
    """
    session = _resolve(context, session_id)

    # Serialised per session: two concurrent writes to one AgentState would
    # interleave step counters and budget consumption.
    async with session.lock:
        await session.runtime.submit(body.message)
        session.touch()
        return build_session_response(session, developer=developer)


@router.get("/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: str,
    developer: bool = Query(default=False),
    context: ApplicationContext = Depends(get_context),
) -> SessionResponse:
    """Read the current state. Safe to poll while a message is being processed."""
    session = _resolve(context, session_id)
    return build_session_response(session, developer=developer)


@router.delete(
    "/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_session(
    session_id: str, context: ApplicationContext = Depends(get_context)
) -> Response:
    """Discard a session and everything it holds.

    Sessions are in memory, so this is the only way a patient's data leaves
    before the process does.
    """
    _resolve(context, session_id)
    context.sessions.delete(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
