"""The ASGI application.

Assembles the app, owns the async lifecycle of the shared clients, and turns
unexpected exceptions into responses that say nothing they should not.

The composition root is built once at startup and closed at shutdown, so there
is exactly one HTTP client for the registry and one provider client for the
models across the process.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.schemas import ErrorResponse, HealthResponse
from app.api.sessions import router as sessions_router
from app.composition import ApplicationContext, build_context
from app.config import Settings, get_settings

logger = logging.getLogger("cte.api")


def create_app(
    settings: Settings | None = None, *, context: ApplicationContext | None = None
) -> FastAPI:
    """Build the application.

    ``context`` is injectable so tests can wire scripted models and a fixture
    registry without a key, a network, or a monkeypatch.
    """
    settings = settings or (context.settings if context else get_settings())
    provided = context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        active = provided or build_context(settings)
        app.state.context = active
        logger.info("cte-agent starting", extra={"config": active.settings.redacted()})
        try:
            yield
        finally:
            # Only close what we opened. An injected context belongs to its owner.
            if provided is None:
                await active.aclose()
            app.state.context = None

    app = FastAPI(
        title="Clinical Trial Eligibility Agent",
        version="0.1.0",
        summary="Find recruiting clinical trials that may fit a patient's situation.",
        lifespan=lifespan,
    )

    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_allow_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type"],
        )

    app.include_router(sessions_router)

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    async def health(request: Request) -> HealthResponse:
        """Process liveness. Touches neither the model nor the registry."""
        context = getattr(request.app.state, "context", None)
        current = context.settings if context else settings
        return HealthResponse(
            sessions=context.sessions.count if context else 0,
            provider=current.provider.value,
            credentials_configured=current.has_credentials,
            registry_mode=current.registry_mode.value,
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        """Last resort. The detail goes to the log, never to the client.

        An unexpected exception is a bug in this system, not information a
        patient should receive -- and a stack trace in a response body is how
        internals and occasionally secrets escape.
        """
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=ErrorResponse(
                error="internal_error",
                detail="Something went wrong on our side. Please try again.",
            ).model_dump(),
        )

    return app


app = create_app()
