"""The composition root: the one place that knows how the parts fit together.

Every dependency is constructed here and injected downward. Domain modules take
what they need as arguments and read no environment; that is what has let the
reconciler, evaluator and runtime be tested for six phases without a `.env`
file existing.

**Long-lived clients are built once.** One ``httpx.AsyncClient`` for the
registry and one provider client for the models, created at startup and closed
at shutdown. Building an HTTP client per action would leak sockets and defeat
connection reuse; sharing one across event loops would be worse.

**Per-session runtimes, shared clients.** An ``AgentRuntime`` owns mutable state
so each session needs its own, but the expensive transport underneath is shared.
:meth:`ApplicationContext.build_runtime` is that split.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from app.agent.contracts import Budget
from app.agent.executor import CteActionExecutor, ExecutionPolicy
from app.agent.model import ModelConfig, OpenAIStructuredModel, StructuredModel
from app.agent.orchestrator import Orchestrator
from app.agent.runtime import AgentRuntime, RuntimePolicy
from app.config import RegistryMode, Settings, get_settings
from app.domain.common import new_fact_id
from app.domain.state import AgentResourceBudget, AgentState
from app.eligibility.evaluator import EligibilityEvaluator
from app.patient.reconciler import ProfileReconciler
from app.repositories.session_store import SessionStore
from app.trials.client import ClinicalTrialsClient, RegistryClientConfig, TrialRegistry


@dataclass(frozen=True)
class ModelSet:
    """The three model roles, supplied together.

    Injecting these skips provider-client construction entirely, which is what
    lets the transport suite run with no credentials and no socket setup.
    """

    orchestrator: StructuredModel
    profile: StructuredModel
    eligibility: StructuredModel


logger = logging.getLogger("cte.composition")


async def _close_quietly(closing: Awaitable[None], what: str) -> None:
    """Await a close, downgrading a torn-down loop to a log line."""
    try:
        await closing
    except RuntimeError as exc:  # pragma: no cover - platform-dependent teardown
        logger.debug("%s could not be closed cleanly: %s", what, exc)


class MissingCredentialsError(RuntimeError):
    """The configured provider has no API key.

    Raised at startup rather than on the first patient message, so a
    misconfigured deployment fails where an operator will see it.
    """


@dataclass
class ApplicationContext:
    """Everything the transport layer needs, already wired."""

    settings: Settings
    sessions: SessionStore
    registry: TrialRegistry
    orchestrator_model: StructuredModel
    profile_model: StructuredModel
    eligibility_model: StructuredModel
    runtime_policy: RuntimePolicy
    execution_policy: ExecutionPolicy
    fact_id_factory: Callable[[], str] = field(default=new_fact_id)
    """Injectable so tests can assert on specific facts by identifier."""

    _http_client: httpx.AsyncClient | None = None
    _provider_client: object | None = None

    def build_runtime(self, state: AgentState | None = None) -> AgentRuntime:
        """A fresh runtime for one session, over the shared clients."""
        return AgentRuntime(
            orchestrator=Orchestrator(self.orchestrator_model),
            executor=CteActionExecutor(
                registry=self.registry,
                evaluator=EligibilityEvaluator(self.eligibility_model),
                policy=self.execution_policy,
            ),
            reconciler=ProfileReconciler(self.profile_model),
            state=state if state is not None else AgentState(resource_budget=self.budget()),
            policy=self.runtime_policy,
            fact_id_factory=self.fact_id_factory,
        )

    def budget(self) -> AgentResourceBudget:
        """Budgets from configuration, so they can be tuned without a code change."""
        settings = self.settings
        return AgentResourceBudget(
            steps=Budget(name="steps", limit=settings.agent_max_steps),
            searches=Budget(name="searches", limit=settings.agent_max_searches),
            inspections=Budget(name="inspections", limit=settings.agent_max_inspections),
            clarifications=Budget(
                name="clarifications", limit=settings.agent_max_clarifications
            ),
            max_trials_per_inspection=settings.agent_max_trials_per_inspection,
        )

    async def aclose(self) -> None:
        """Release what we created, best effort, in the order we created it.

        Each client is closed independently: one failing must not leave the
        other open. Shutdown is also the one moment when the event loop may be
        torn down beneath us -- a socket the loop has already reclaimed raises
        ``RuntimeError`` on close, which is noise, not something to act on. We
        record it and carry on rather than turning process shutdown into a
        crash.
        """
        if self._http_client is not None:
            await _close_quietly(self._http_client.aclose(), "registry client")
            self._http_client = None

        client = self._provider_client
        if client is not None and hasattr(client, "close"):
            await _close_quietly(client.close(), "provider client")
        self._provider_client = None


def build_context(
    settings: Settings | None = None,
    *,
    registry: TrialRegistry | None = None,
    models: ModelSet | None = None,
    fact_id_factory: Callable[[], str] = new_fact_id,
) -> ApplicationContext:
    """Wire the application.

    ``registry`` and ``models`` may be supplied to run against fixtures and
    scripted models instead of live services. Supplying ``models`` also means
    no credentials are needed, because no provider client is built.
    """
    settings = settings or get_settings()

    if models is None and not settings.has_credentials:
        raise MissingCredentialsError(
            f"no API key configured for provider '{settings.provider.value}'"
        )

    http_client: httpx.AsyncClient | None = None
    if registry is None and settings.registry_mode is RegistryMode.FIXTURE:
        # One line of selection, in the one place that wires the application.
        # Nothing downstream -- least of all the orchestrator -- knows which
        # implementation it is talking to.
        from pathlib import Path

        from app.trials.fixture_registry import FixtureTrialRegistry

        registry = FixtureTrialRegistry.from_directory(
            Path(settings.fixture_dir) if settings.fixture_dir else None
        )

    if registry is None:
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                settings.registry_read_timeout_seconds,
                connect=settings.registry_connect_timeout_seconds,
            )
        )
        registry = ClinicalTrialsClient(
            RegistryClientConfig(
                base_url=settings.clinical_trials_base_url,
                connect_timeout_seconds=settings.registry_connect_timeout_seconds,
                read_timeout_seconds=settings.registry_read_timeout_seconds,
                max_attempts=settings.registry_max_attempts,
                backoff_seconds=settings.registry_backoff_seconds,
                page_size=settings.registry_page_size,
            ),
            http_client=http_client,
        )

    provider_client: object | None = None
    if models is None:
        provider_client = _provider_client(settings)

        def model(name: str, effort: str) -> StructuredModel:
            return OpenAIStructuredModel(
                ModelConfig(
                    model=name,
                    reasoning_effort=effort,
                    timeout_seconds=settings.model_timeout_seconds,
                ),
                client=provider_client,
            )

        models = ModelSet(
            orchestrator=model(settings.orchestrator_model, settings.orchestrator_reasoning),
            profile=model(settings.profile_model, settings.profile_reasoning),
            eligibility=model(settings.eligibility_model, settings.eligibility_reasoning),
        )

    return ApplicationContext(
        settings=settings,
        sessions=SessionStore(),
        registry=registry,
        orchestrator_model=models.orchestrator,
        profile_model=models.profile,
        eligibility_model=models.eligibility,
        runtime_policy=RuntimePolicy(steps_per_message=settings.agent_steps_per_message),
        execution_policy=ExecutionPolicy(
            inspection_delay_seconds=settings.inspection_delay_seconds,
            search_page_size=settings.registry_page_size,
        ),
        fact_id_factory=fact_id_factory,
        _http_client=http_client,
        _provider_client=provider_client,
    )


def _provider_client(settings: Settings) -> object | None:
    """One provider client, shared by all three model roles.

    xAI speaks the OpenAI wire format, so the same SDK serves both and only the
    base URL changes. That is interoperability, not failover: nothing here
    switches providers on error.
    """
    if not settings.has_credentials:
        return None

    from openai import AsyncOpenAI

    key = settings.api_key
    assert key is not None
    return AsyncOpenAI(
        api_key=key.get_secret_value(),
        base_url=settings.base_url,
        timeout=settings.model_timeout_seconds,
    )
