"""What an empty search tells the agent.

Measured against the live registry: 33 recruiting breast-cancer trials in
Denmark drop to 0 when the single extra term "postmenopausal" is added, because
`additional_terms` become the registry's `query.term` and every one of them must
appear in a study's text. Reported as a bare "no trials matched", that looks
exactly like a registry holding nothing -- and a run that returns an honest
empty result for the wrong reason is worse than one that fails loudly.
"""

from __future__ import annotations

import pytest
from app.agent.executor import _empty_search_summary
from app.domain.trial import SearchParameters

pytestmark = pytest.mark.unit


def params(*extra: str) -> SearchParameters:
    return SearchParameters.normalized(
        condition_terms=("breast cancer",), location="denmark", additional_terms=extra
    )


class TestEmptySearchReporting:
    def test_a_plain_empty_search_says_so_plainly(self) -> None:
        assert _empty_search_summary(params()) == "no recruiting trials matched"

    def test_a_narrowed_empty_search_names_the_narrowing(self) -> None:
        summary = _empty_search_summary(params("postmenopausal"))
        assert "postmenopausal" in summary
        assert "without them may return results" in summary

    def test_every_narrowing_term_is_named(self) -> None:
        summary = _empty_search_summary(params("postmenopausal", "adjuvant"))
        assert "postmenopausal" in summary
        assert "adjuvant" in summary

    def test_the_agent_is_not_told_what_to_do_next(self) -> None:
        """An observation, not an instruction. The next action is the agent's."""
        summary = _empty_search_summary(params("adjuvant"))
        assert "may return results" in summary
        assert "you must" not in summary.lower()


class TestSearchHistoryTheAgentReadsBack:
    """Two different searches must not describe themselves identically.

    Observed live: an agent narrowed on five terms, got nothing, narrowed on a
    different four, got nothing again. Its own history rendered both as the
    same query returning no matches, so the one variable it was actually
    changing was invisible to it.
    """

    def test_narrowing_terms_appear_in_the_history(self) -> None:
        from app.agent.projector import SearchView

        view = SearchView(
            intent="find adjuvant options",
            terms="breast cancer",
            narrowed_by="postmenopausal, adjuvant",
            location="denmark",
            total_found=0,
            returned=0,
            novel=0,
            step=1,
        )
        rendered = view.render()
        assert "narrowed by postmenopausal, adjuvant" in rendered
        assert "0 matches" in rendered

    def test_an_unnarrowed_search_says_nothing_extra(self) -> None:
        from app.agent.projector import SearchView

        view = SearchView(
            intent="broad sweep",
            terms="breast cancer",
            location="denmark",
            total_found=33,
            returned=33,
            novel=33,
            step=2,
        )
        assert "narrowed by" not in view.render()


class TestSettingsFromTheEnvironment:
    """Configuration paths only containers exercise.

    Both of these were found by the first `docker compose up`, not by any test:
    the local development path never sets these variables, so nothing had ever
    parsed them.
    """

    def test_cors_origins_parse_from_a_comma_separated_string(
        self, monkeypatch: object
    ) -> None:
        """pydantic-settings JSON-decodes complex types before validators run.

        Without `NoDecode` the process refuses to start with a parse error, and
        the message names the field rather than the cause.
        """
        from app.config import Settings

        monkeypatch.setenv(  # type: ignore[attr-defined]
            "CORS_ALLOW_ORIGINS", "http://localhost:3000,http://example.test"
        )
        assert Settings().cors_allow_origins == (
            "http://localhost:3000",
            "http://example.test",
        )

    def test_a_single_origin_still_works(self, monkeypatch: object) -> None:
        from app.config import Settings

        monkeypatch.setenv("CORS_ALLOW_ORIGINS", "http://localhost:3000")  # type: ignore[attr-defined]
        assert Settings().cors_allow_origins == ("http://localhost:3000",)

    def test_registry_mode_parses_from_the_environment(self, monkeypatch: object) -> None:
        from app.config import RegistryMode, Settings

        monkeypatch.setenv("REGISTRY_MODE", "fixture")  # type: ignore[attr-defined]
        assert Settings().registry_mode is RegistryMode.FIXTURE
