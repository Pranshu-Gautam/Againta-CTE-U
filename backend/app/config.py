"""Typed configuration, read from the environment exactly once.

The only module in the backend that touches ``os.environ``. Domain code takes
its configuration as constructor arguments, which is what lets every component
be built in a test without a `.env` file in sight.

Credentials are never defaulted and never logged. :meth:`Settings.redacted`
exists so a startup line can say what was configured without saying what the
key is.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class RegistryMode(StrEnum):
    """Which trial registry the runtime reads from.

    ``fixture`` swaps the data source and nothing else: the agent still makes
    real decisions against real model calls. It exists so a presentation does
    not depend on a third party being fast, up, and returning what it did
    yesterday.
    """

    LIVE = "live"
    FIXTURE = "fixture"


class Provider(StrEnum):
    """Which provider the runtime calls.

    Selection is closed: Terra is primary, Grok 4.5 is the validated
    cross-provider alternative, Sol the validated OpenAI control. There is no
    automatic failover -- a provider outage is reported, not silently papered
    over with a different model's answer.
    """

    OPENAI = "openai"
    XAI = "xai"


XAI_BASE_URL = "https://api.x.ai/v1"

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_ENV_FILES = (_BACKEND_DIR.parent / ".env", _BACKEND_DIR / ".env", Path(".env"))
"""Where to look for a `.env`, nearest-wins last.

The documented command is ``cd backend && uvicorn app.main:app``, which makes
the working directory ``backend/`` while the file lives at the project root.
Searching both means the instructions work as written instead of failing with a
missing-credential error that looks like a configuration mistake."""


class Settings(BaseSettings):
    """Everything the composition root needs to build the application."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES, env_file_encoding="utf-8", extra="ignore", frozen=True
    )

    # -- provider ---------------------------------------------------------
    provider: Provider = Provider.OPENAI
    openai_api_key: SecretStr | None = None
    xai_api_key: SecretStr | None = None

    orchestrator_model: str = "gpt-5.6-terra"
    profile_model: str = "gpt-5.6-terra"
    eligibility_model: str = "gpt-5.6-terra"

    orchestrator_reasoning: str = "medium"
    profile_reasoning: str = "medium"
    eligibility_reasoning: str = "medium"

    model_timeout_seconds: float = Field(default=90.0, gt=0)

    # -- registry ---------------------------------------------------------
    registry_mode: RegistryMode = RegistryMode.LIVE
    fixture_dir: str | None = None
    clinical_trials_base_url: str = "https://clinicaltrials.gov/api/v2"
    registry_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    registry_read_timeout_seconds: float = Field(default=30.0, gt=0)
    registry_max_attempts: int = Field(default=3, ge=1, le=5)
    registry_backoff_seconds: float = Field(default=2.0, ge=0)
    registry_page_size: int = Field(default=40, ge=1, le=200)

    # -- runtime policy ---------------------------------------------------
    agent_max_steps: int = Field(default=12, ge=1)
    agent_max_searches: int = Field(default=4, ge=1)
    agent_max_inspections: int = Field(default=12, ge=1)
    agent_max_clarifications: int = Field(default=4, ge=1)
    agent_max_trials_per_inspection: int = Field(default=6, ge=1, le=6)
    agent_steps_per_message: int = Field(default=6, ge=1)
    """Extra steps granted when a patient sends a further message.

    Searches, inspections and clarifications stay capped for the whole session;
    only the loop-iteration budget is topped up, so a correction can actually be
    acted on without reopening the expensive budgets.
    """

    inspection_delay_seconds: float = Field(default=1.0, ge=0)
    """Pacing between registry detail fetches. Measured need, not guesswork."""

    # -- transport --------------------------------------------------------
    cors_allow_origins: Annotated[tuple[str, ...], NoDecode] = ("http://localhost:3000",)
    """Comma-separated in the environment, e.g. ``http://localhost:3000``.

    ``NoDecode`` is load-bearing. pydantic-settings JSON-decodes complex types
    from environment variables *before* field validators run, so a plain
    comma-separated string raised a parse error and the process refused to
    start. Only the container path set this variable, so nothing caught it
    until the first `docker compose up`.
    """

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(item.strip() for item in value.split(",") if item.strip())
        return value

    # -- derived ----------------------------------------------------------

    @property
    def api_key(self) -> SecretStr | None:
        return self.openai_api_key if self.provider is Provider.OPENAI else self.xai_api_key

    @property
    def base_url(self) -> str | None:
        """xAI speaks the OpenAI wire format, so only the base URL differs."""
        return None if self.provider is Provider.OPENAI else XAI_BASE_URL

    @property
    def has_credentials(self) -> bool:
        key = self.api_key
        return key is not None and bool(key.get_secret_value())

    def redacted(self) -> dict[str, object]:
        """A startup-safe view. Names what was configured, never the secret."""
        return {
            "provider": self.provider.value,
            "credentials_present": self.has_credentials,
            "orchestrator_model": self.orchestrator_model,
            "profile_model": self.profile_model,
            "eligibility_model": self.eligibility_model,
            "registry_mode": self.registry_mode.value,
            "registry": (
                self.clinical_trials_base_url
                if self.registry_mode is RegistryMode.LIVE
                else "fixtures"
            ),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Cached so the environment is read once."""
    return Settings()
