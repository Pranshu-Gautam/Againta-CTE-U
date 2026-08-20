"""Helpers for driving the registry adapter deterministically.

HTTP is stubbed with ``httpx.MockTransport`` rather than a mocking library, so
the deterministic suite needs nothing beyond pytest, pydantic and httpx -- and
so tests can assert on the exact request the client built, which is how
field-limited search and recruiting-only enforcement are actually verified.

Coroutines run through :func:`run_async` rather than pytest-asyncio for the
same reason: one fewer plugin between the test and the code.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, TypeVar

import httpx
from app.trials.client import ClinicalTrialsClient, RegistryClientConfig

REGISTRY_FIXTURES = Path(__file__).parent / "registry"

T = TypeVar("T")


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Drive one coroutine to completion."""
    return asyncio.run(coro)


def load_fixture(name: str) -> dict[str, Any]:
    """Read a stored registry payload. All fixture data is synthetic."""
    path = REGISTRY_FIXTURES / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


class RecordingTransport:
    """A mock transport that remembers every request it served."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)

    @property
    def last_request(self) -> httpx.Request:
        if not self.requests:
            raise AssertionError("no request was made")
        return self.requests[-1]

    @property
    def call_count(self) -> int:
        return len(self.requests)


def json_responder(
    payload: dict[str, Any], *, status_code: int = 200
) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(status_code, json=payload)


def status_responder(
    status_code: int, *, body: str = ""
) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(status_code, text=body)


def sequence_responder(
    *responses: httpx.Response | Exception,
) -> Callable[[httpx.Request], httpx.Response]:
    """Serve responses in order, raising any exception placed in the sequence.

    Used to model a registry that fails and then recovers.
    """
    remaining = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        if not remaining:
            raise AssertionError("more requests were made than responses provided")
        item = remaining.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


def build_client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    config: RegistryClientConfig | None = None,
) -> tuple[ClinicalTrialsClient, RecordingTransport]:
    """A client wired to a stub transport, with sleeping disabled.

    Backoff is replaced with a no-op so retry behaviour is tested without the
    suite paying for it in wall-clock time.
    """
    recorder = RecordingTransport(handler)
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(recorder))

    async def no_sleep(_seconds: float) -> None:
        return None

    client = ClinicalTrialsClient(
        config or RegistryClientConfig(backoff_seconds=0.0),
        http_client=http_client,
        sleep=no_sleep,
    )
    return client, recorder


def query_params(request: httpx.Request) -> dict[str, str]:
    return dict(request.url.params)
