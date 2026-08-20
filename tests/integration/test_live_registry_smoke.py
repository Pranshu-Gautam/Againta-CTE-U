"""Optional live smoke test against the real ClinicalTrials.gov API.

**Skipped by default.** The deterministic suite must never depend on a network,
an external service's availability, or data that changes underneath it. This
module exists to answer a question the stubs cannot: are our field paths and
query parameters still the ones the real API accepts?

Run it deliberately:

```bash
CTE_LIVE_REGISTRY=1 python -m pytest -m live
```

Assertions are kept to shape and contract, never to specific trials or counts --
the registry changes daily, and a test that breaks when a study closes is
noise rather than signal.
"""

from __future__ import annotations

import os

import pytest
from app.domain.trial import RecruitmentStatus, SearchParameters
from app.trials.client import ClinicalTrialsClient, RegistryClientConfig

from tests.fixtures.registry_support import run_async

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not os.getenv("CTE_LIVE_REGISTRY"),
        reason="live registry test; set CTE_LIVE_REGISTRY=1 to run",
    ),
]

CONFIG = RegistryClientConfig(read_timeout_seconds=30.0, page_size=5)


def test_search_contract_still_holds() -> None:
    """The API accepts our field selection and status filter, and returns studies."""

    async def run() -> None:
        async with ClinicalTrialsClient(CONFIG) as client:
            page = await client.search_studies(
                SearchParameters.normalized(
                    condition_terms=["breast cancer"], location="Denmark"
                )
            )
            assert page.studies, "expected at least one recruiting Danish breast-cancer trial"
            assert page.total_count >= len(page.studies)
            assert all(
                study.summary.status is RecruitmentStatus.RECRUITING for study in page.studies
            )
            assert all(study.eligibility is None for study in page.studies)
            assert page.excluded_non_recruiting == 0, (
                "the API honoured the recruiting filter"
            )

    run_async(run())


def test_detail_contract_still_holds() -> None:
    """A real record normalizes, including its eligibility section."""

    async def run() -> None:
        async with ClinicalTrialsClient(CONFIG) as client:
            page = await client.search_studies(
                SearchParameters.normalized(condition_terms=["breast cancer"])
            )
            assert page.studies

            result = await client.get_study(page.studies[0].nct_id)
            assert result.study is not None
            assert result.study.eligibility is not None
            assert result.study.eligibility.original_text, (
                "real records carry an eligibility blob"
            )

    run_async(run())


def test_real_records_normalize_without_fatal_issues() -> None:
    """Whatever the registry sends, we degrade rather than crash."""

    async def run() -> None:
        async with ClinicalTrialsClient(CONFIG) as client:
            page = await client.search_studies(
                SearchParameters.normalized(condition_terms=["breast cancer"])
            )
            assert page.skipped_unusable == 0, (
                f"real records should be usable; issues: {page.issues}"
            )

    run_async(run())
