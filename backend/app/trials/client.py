"""Async ClinicalTrials.gov v2 adapter.

Two operations, deliberately: :meth:`ClinicalTrialsClient.search_studies` for
discovery and :meth:`ClinicalTrialsClient.get_study` for inspection. They
request different field sets, so the separation is enforced by what is on the
wire rather than by discipline. Discovery physically cannot return eligibility
criteria.

**Recruiting-only is not a parameter.** The status filter is fixed on every
search request and the client drops any non-recruiting record the API returns
anyway. There is no argument that turns it off.

The client raises typed errors carrying a :class:`FailureCategory` rather than
returning a ``ToolOutcome``. It knows nothing about state versions or progress
signals, so building that envelope is the runtime executor's job in Phase 6 --
this keeps the adapter a transport concern.

**Observed constraint: the live API rate-limits bursts of detail requests.**
Roughly a dozen back-to-back ``get_study`` calls drew HTTP 429, and the default
backoff (0.5s, then 1.0s) did not clear it. The failure is classified correctly
as transient and degrades gracefully, so nothing here is broken. But an
inspection batch of six is within spec and would sit close to that threshold.
Pacing is a runtime policy decision and belongs to Phase 6, not to this
adapter; ``backoff_seconds`` and ``max_attempts`` are the knobs it will use.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Any, Protocol

import httpx
from pydantic import Field

from app.agent.contracts import FailureCategory
from app.domain.common import FrozenDomainModel, NonEmptyStr
from app.domain.trial import RecruitmentStatus, SearchParameters
from app.trials.normalizer import (
    NormalizationIssue,
    NormalizedStudy,
    StudyNormalization,
    normalize_study,
)

# Field paths mirror the response shape, so what we ask for and what we read
# stay obviously in step.
_IDENTITY_FIELDS = (
    "protocolSection.identificationModule.nctId",
    "protocolSection.identificationModule.briefTitle",
    "protocolSection.statusModule.overallStatus",
    "protocolSection.designModule.phases",
    "protocolSection.conditionsModule.conditions",
    "protocolSection.contactsLocationsModule.locations",
)

SEARCH_FIELDS: tuple[str, ...] = (
    *_IDENTITY_FIELDS,
    "protocolSection.descriptionModule.briefSummary",
)
"""Discovery payload. Enough to judge what is worth reading closely, no more."""

DETAIL_FIELDS: tuple[str, ...] = (
    *SEARCH_FIELDS,
    "protocolSection.eligibilityModule.minimumAge",
    "protocolSection.eligibilityModule.maximumAge",
    "protocolSection.eligibilityModule.sex",
    "protocolSection.eligibilityModule.healthyVolunteers",
    "protocolSection.eligibilityModule.eligibilityCriteria",
)
"""Inspection payload. Adds exactly what eligibility reasoning needs."""

RECRUITING_FILTER = "RECRUITING"


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class RegistryError(Exception):
    """Base for registry failures, tagged with a runtime failure category."""

    category: FailureCategory = FailureCategory.PERMANENT_TOOL_ERROR

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    @property
    def is_retryable(self) -> bool:
        return self.category is FailureCategory.TRANSIENT_TOOL_ERROR


class TransientRegistryError(RegistryError):
    """Timeout, connection failure, rate limit, or server error. Worth retrying."""

    category = FailureCategory.TRANSIENT_TOOL_ERROR


class PermanentRegistryError(RegistryError):
    """A bad request or an unusable response. Retrying will not help."""

    category = FailureCategory.PERMANENT_TOOL_ERROR


class StudyNotFoundError(PermanentRegistryError):
    """The registry has no study with that identifier."""


class RegistryDataError(PermanentRegistryError):
    """The response parsed as JSON but could not be normalized."""

    def __init__(
        self,
        message: str,
        *,
        issues: tuple[NormalizationIssue, ...] = (),
        detail: str | None = None,
    ) -> None:
        super().__init__(message, detail=detail)
        self.issues = issues


# --------------------------------------------------------------------------
# Configuration and results
# --------------------------------------------------------------------------


class RegistryClientConfig(FrozenDomainModel):
    """Transport policy. Injected rather than read from the environment here.

    Wiring configuration to env vars belongs to the composition root in Phase 8;
    keeping it out of the adapter is what makes the adapter testable.
    """

    base_url: NonEmptyStr = "https://clinicaltrials.gov/api/v2"
    connect_timeout_seconds: float = Field(default=5.0, gt=0)
    read_timeout_seconds: float = Field(default=15.0, gt=0)
    max_attempts: int = Field(default=3, ge=1, le=5)
    """Total attempts, not retries. Bounded so a failing registry cannot stall a run."""

    backoff_seconds: float = Field(default=0.5, ge=0)
    page_size: int = Field(default=50, ge=1, le=200)


class SearchPage(FrozenDomainModel):
    """One page of discovery results, with what went wrong alongside what worked."""

    studies: tuple[NormalizedStudy, ...] = ()
    total_count: int = Field(default=0, ge=0)
    """Total matches the registry reports, which normally exceeds this page."""

    next_page_token: str | None = None
    issues: tuple[NormalizationIssue, ...] = ()
    excluded_non_recruiting: int = Field(default=0, ge=0)
    """Records dropped by the defensive recruiting check. Should stay zero."""

    skipped_unusable: int = Field(default=0, ge=0)

    @property
    def is_empty(self) -> bool:
        """Zero results is a domain outcome, not an error."""
        return not self.studies

    @property
    def returned_nct_ids(self) -> tuple[str, ...]:
        return tuple(study.nct_id for study in self.studies)


class TrialRegistry(Protocol):
    """The registry boundary.

    A protocol so the runtime depends on the capability rather than on httpx --
    and so a fixture-backed implementation can stand in for demos (Phase 10)
    without the agent noticing.
    """

    async def search_studies(
        self, parameters: SearchParameters, *, page_size: int | None = None
    ) -> SearchPage: ...

    async def get_study(self, nct_id: str) -> StudyNormalization: ...


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------


class ClinicalTrialsClient:
    """Narrow async adapter over the public registry API."""

    def __init__(
        self,
        config: RegistryClientConfig | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.config = config or RegistryClientConfig()
        self._sleep = sleep
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(
                self.config.read_timeout_seconds,
                connect=self.config.connect_timeout_seconds,
            ),
        )

    async def __aenter__(self) -> ClinicalTrialsClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP client, but only if we created it."""
        if self._owns_client:
            await self._http.aclose()

    # -- public operations -------------------------------------------------

    async def search_studies(
        self, parameters: SearchParameters, *, page_size: int | None = None
    ) -> SearchPage:
        """Discovery. Summary fields only, recruiting trials only."""
        query = self._search_query(parameters, page_size=page_size)
        payload = await self._get_json("/studies", query)

        raw_studies = payload.get("studies")
        if raw_studies is None:
            raw_studies = []
        if not isinstance(raw_studies, list):
            raise RegistryDataError(
                "registry returned a studies field that is not a list",
                detail=f"got {type(raw_studies).__name__}",
            )

        studies: list[NormalizedStudy] = []
        issues: list[NormalizationIssue] = []
        excluded = 0
        skipped = 0

        for raw in raw_studies:
            if not isinstance(raw, dict):
                skipped += 1
                issues.append(
                    NormalizationIssue(
                        field="studies[]",
                        detail=f"ignored a non-object entry: {type(raw).__name__}",
                    )
                )
                continue

            normalization = normalize_study(raw, include_eligibility=False)
            issues.extend(normalization.issues)

            study = normalization.study
            if study is None:
                skipped += 1
                continue

            # Defence in depth: the request already filters on status, so this
            # should never fire. If it does, the filter contract changed and we
            # want the count visible rather than a non-recruiting trial shown
            # to a patient.
            if study.summary.status is not RecruitmentStatus.RECRUITING:
                excluded += 1
                issues.append(
                    NormalizationIssue(
                        nct_id=study.nct_id,
                        field="overallStatus",
                        detail=(
                            f"dropped a {study.summary.status} study returned under a "
                            "recruiting-only filter"
                        ),
                    )
                )
                continue

            studies.append(study)

        total = payload.get("totalCount")
        total_count = total if isinstance(total, int) and total >= 0 else len(studies)

        return SearchPage(
            studies=tuple(studies),
            total_count=max(total_count, len(studies)),
            next_page_token=payload.get("nextPageToken") or None,
            issues=tuple(issues),
            excluded_non_recruiting=excluded,
            skipped_unusable=skipped,
        )

    async def get_study(self, nct_id: str) -> StudyNormalization:
        """Inspection. Full eligibility detail for one trial.

        Returns the record's true current status rather than re-applying the
        recruiting filter: a trial that stopped recruiting between discovery and
        inspection is a fact screening should see, not one the adapter hides.
        """
        payload = await self._get_json(
            f"/studies/{nct_id}", {"fields": ",".join(DETAIL_FIELDS), "format": "json"}
        )

        normalization = normalize_study(payload, include_eligibility=True)
        if normalization.study is None:
            raise RegistryDataError(
                f"registry record for {nct_id} could not be normalized",
                issues=normalization.issues,
                detail="; ".join(str(issue) for issue in normalization.issues) or None,
            )
        return normalization

    # -- request construction ---------------------------------------------

    def _search_query(
        self, parameters: SearchParameters, *, page_size: int | None
    ) -> dict[str, str]:
        """Build the query string.

        Condition terms are joined with OR because the agent supplies them as
        alternative ways to name one disease; additional terms are joined with
        AND because they are meant to narrow. Both choices are assumptions about
        intent, recorded here rather than buried in a format string.
        """
        query: dict[str, str] = {
            "query.cond": " OR ".join(parameters.condition_terms),
            "filter.overallStatus": RECRUITING_FILTER,
            "fields": ",".join(SEARCH_FIELDS),
            "pageSize": str(page_size or self.config.page_size),
            "countTotal": "true",
            "format": "json",
        }
        if parameters.location:
            query["query.locn"] = parameters.location
        if parameters.additional_terms:
            query["query.term"] = " AND ".join(parameters.additional_terms)
        return query

    # -- transport ---------------------------------------------------------

    async def _get_json(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        url = f"{self.config.base_url.rstrip('/')}{path}"
        last_error: RegistryError | None = None

        for attempt in range(1, self.config.max_attempts + 1):
            try:
                response = await self._http.get(url, params=query)
            except httpx.TimeoutException as exc:
                last_error = TransientRegistryError(
                    "registry request timed out", detail=str(exc)
                )
            except httpx.TransportError as exc:
                last_error = TransientRegistryError(
                    "could not reach the registry", detail=str(exc)
                )
            else:
                error = self._error_for(response)
                if error is None:
                    return self._decode(response)
                last_error = error

            if not last_error.is_retryable or attempt == self.config.max_attempts:
                raise last_error

            await self._sleep(self.config.backoff_seconds * attempt)

        raise last_error or TransientRegistryError("registry request failed")

    @staticmethod
    def _error_for(response: httpx.Response) -> RegistryError | None:
        """Map an HTTP status onto the failure taxonomy."""
        status = response.status_code
        if status < 400:
            return None
        if status == 404:
            return StudyNotFoundError("registry has no such study", detail=f"HTTP {status}")
        if status == 429:
            return TransientRegistryError("registry rate limit reached", detail="HTTP 429")
        if status >= 500:
            return TransientRegistryError("registry server error", detail=f"HTTP {status}")
        return PermanentRegistryError("registry rejected the request", detail=f"HTTP {status}")

    @staticmethod
    def _decode(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise RegistryDataError(
                "registry response was not valid JSON", detail=str(exc)
            ) from exc
        if not isinstance(payload, dict):
            raise RegistryDataError(
                "registry response was not a JSON object",
                detail=f"got {type(payload).__name__}",
            )
        return payload
