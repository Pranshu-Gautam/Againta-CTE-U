"""A registry backed by frozen synthetic records.

Presentation resilience without a fake demo. This swaps out one dependency --
the live registry -- and nothing else: the reconciler, orchestrator, screener,
evaluator, renderer, API and interface all run exactly as they do in live mode.
The agent makes real decisions against real model calls; only the trial data is
held still.

Selection happens in the composition root through :class:`RegistryMode`. Nothing
downstream branches on it, and the orchestrator cannot tell which registry it is
talking to -- that is the point of the :class:`TrialRegistry` protocol.

**Synthetic records are labelled as synthetic**, all the way to the trial card.
Their identifiers are NCT-shaped because the domain requires it, but they name no
real study, so the interface must not offer a registry link that would 404 or,
worse, land a patient on someone else's trial.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.domain.trial import RecruitmentStatus, SearchParameters
from app.trials.client import SearchPage
from app.trials.normalizer import NormalizedStudy, StudyNormalization, normalize_study

DEFAULT_FIXTURE_DIR = Path(__file__).resolve().parents[2].parent / "demo" / "fixtures"


class FixtureRegistryError(RuntimeError):
    """The fixture set could not be loaded. A setup problem, not a domain one."""


class FixtureTrialRegistry:
    """Serves stored studies through the same two operations as the live client.

    Matching is deliberately simple and deterministic: a study matches when a
    condition term appears in its conditions or title, and when the location (if
    given) appears among its sites. That is enough to make refinement and
    geographic mismatch behave realistically without reimplementing a search
    engine -- and simple enough that a demo's behaviour is explainable.
    """

    def __init__(self, studies: tuple[NormalizedStudy, ...]) -> None:
        if not studies:
            raise FixtureRegistryError("the fixture registry was given no studies")
        self._studies = studies
        self._by_id = {study.nct_id: study for study in studies}
        self.searches: list[SearchParameters] = []
        self.details: list[str] = []

    # -- loading -----------------------------------------------------------

    @classmethod
    def from_directory(cls, directory: Path | None = None) -> FixtureTrialRegistry:
        """Load every ``*.json`` study in a directory."""
        path = directory or DEFAULT_FIXTURE_DIR
        if not path.is_dir():
            raise FixtureRegistryError(f"no fixture directory at {path}")

        studies: list[NormalizedStudy] = []
        for file in sorted(path.glob("*.json")):
            payload = json.loads(file.read_text(encoding="utf-8"))
            for record in payload if isinstance(payload, list) else [payload]:
                studies.append(cls._normalize(record, file.name))

        if not studies:
            raise FixtureRegistryError(f"no study fixtures found in {path}")
        return cls(tuple(studies))

    @staticmethod
    def _normalize(record: dict[str, Any], source: str) -> NormalizedStudy:
        """Run fixtures through the real normalizer.

        Deliberately not hand-built domain objects: fixtures go through exactly
        the cleaning path live records do, so a demo exercises the parser and a
        malformed fixture fails here rather than halfway through a presentation.
        """
        result = normalize_study(record, include_eligibility=True)
        if result.study is None:
            raise FixtureRegistryError(
                f"fixture in {source} could not be normalized: "
                + "; ".join(str(issue) for issue in result.issues)
            )
        study = result.study
        return study.model_copy(
            update={"summary": study.summary.model_copy(update={"synthetic": True})}
        )

    # -- registry operations ------------------------------------------------

    async def search_studies(
        self, parameters: SearchParameters, *, page_size: int | None = None
    ) -> SearchPage:
        self.searches.append(parameters)

        matches = [
            study
            for study in self._studies
            if study.summary.status is RecruitmentStatus.RECRUITING
            and _matches_condition(study, parameters)
            and _matches_location(study, parameters)
        ]
        limited = matches[: page_size or len(matches)]

        # Discovery returns summary fields only, exactly as the live adapter
        # does -- a fixture must not hand the agent eligibility criteria it
        # would have had to inspect for.
        summaries = tuple(
            NormalizedStudy(summary=study.summary, locations=study.locations)
            for study in limited
        )
        return SearchPage(studies=summaries, total_count=len(matches))

    async def get_study(self, nct_id: str) -> StudyNormalization:
        self.details.append(nct_id)
        study = self._by_id.get(nct_id)
        if study is None:
            from app.trials.client import StudyNotFoundError

            raise StudyNotFoundError(f"no fixture study {nct_id}")
        return StudyNormalization(study=study)

    # -- introspection ------------------------------------------------------

    @property
    def study_count(self) -> int:
        return len(self._studies)

    def ids(self) -> tuple[str, ...]:
        return tuple(self._by_id)


GENERIC_TOKENS = frozenset(
    {"cancer", "carcinoma", "tumour", "tumor", "disease", "study", "trial", "the", "and"}
)
"""Words that match everything and therefore distinguish nothing.

Without this a search for "pancreatic cancer" matched every breast-cancer
fixture on the word "cancer" -- harmless for the agent, which declined to
inspect them, but it made the honest-empty demo look like a near miss."""


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in text.lower().replace(",", " ").replace("-", " ").split()
        if len(token) > 2 and token not in GENERIC_TOKENS
    }


def _matches_condition(study: NormalizedStudy, parameters: SearchParameters) -> bool:
    haystack = _tokens(
        " ".join((study.summary.title, *study.summary.conditions))
    )
    return any(
        _tokens(term) & haystack or term.lower() in study.summary.title.lower()
        for term in parameters.condition_terms
    )


def _matches_location(study: NormalizedStudy, parameters: SearchParameters) -> bool:
    if not parameters.location:
        return True
    wanted = parameters.location.strip().lower()
    return any(
        wanted in (location.country or "").lower()
        or wanted in (location.city or "").lower()
        for location in study.locations
    )
