"""Harness for driving the runtime without a network or a provider.

A fixture-backed registry and scripted models let the whole control loop be
tested deterministically: trajectories, duplicate blocking, budget exhaustion,
invalidation, graceful termination. What a real model *chooses* is a separate
question, answered by the live suite.
"""

from __future__ import annotations

import itertools
from typing import Any

from app.agent.executor import CteActionExecutor, ExecutionPolicy
from app.agent.model import ModelError
from app.agent.orchestrator import Orchestrator
from app.agent.runtime import AgentRuntime, RuntimePolicy
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    CriterionType,
    EligibilityCriterion,
    ExtractionMethod,
    NormalizedEligibility,
    TrialSex,
)
from app.domain.state import AgentState
from app.domain.trial import (
    RecruitmentStatus,
    SearchParameters,
    TrialLocation,
    TrialPhase,
    TrialSummary,
)
from app.eligibility.evaluator import EligibilityEvaluator
from app.patient.reconciler import ProfileReconciler
from app.trials.client import RegistryError, SearchPage
from app.trials.normalizer import NormalizedStudy, StudyNormalization

from tests.fixtures.builders import criterion_id
from tests.fixtures.model_support import ScriptedModel

# --------------------------------------------------------------------------
# Synthetic trials
# --------------------------------------------------------------------------


def criterion(  # type: ignore[no-untyped-def]
    index: int, text: str, kind: CriterionType = CriterionType.INCLUSION
):
    return EligibilityCriterion(
        id=criterion_id(index),
        original_text=text,
        criterion_type=kind,
        extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
        confidence=ConfidenceLevel.HIGH,
    )


def study(
    nct_id: str,
    *,
    title: str = "A synthetic breast cancer study",
    status: RecruitmentStatus = RecruitmentStatus.RECRUITING,
    country: str = "Denmark",
    city: str = "Copenhagen",
    conditions: tuple[str, ...] = ("Breast Cancer",),
    minimum_age: float | None = 18.0,
    maximum_age: float | None = 75.0,
    sex: TrialSex | None = TrialSex.ALL,
    criteria: tuple[EligibilityCriterion, ...] | None = None,
) -> NormalizedStudy:
    """One synthetic registry record, already normalized."""
    return NormalizedStudy(
        summary=TrialSummary(
            nct_id=nct_id,
            title=title,
            status=status,
            phase=TrialPhase.PHASE2,
            conditions=conditions,
        ),
        locations=(TrialLocation(city=city, country=country, status=status),),
        eligibility=NormalizedEligibility(
            minimum_age_years=minimum_age,
            maximum_age_years=maximum_age,
            sex=sex,
            healthy_volunteers=False,
            criteria=criteria
            if criteria is not None
            else (criterion(1, "Confirmed breast cancer"),),
            original_text="Inclusion Criteria: ...",
        ),
    )


class FixtureRegistry:
    """A TrialRegistry backed by in-memory studies.

    ``responses`` maps a search fingerprint to the studies it returns, so a
    test can make one search fruitful and another barren. ``default`` covers
    anything unmapped.
    """

    def __init__(
        self,
        *,
        default: tuple[NormalizedStudy, ...] = (),
        by_fingerprint: dict[str, tuple[NormalizedStudy, ...]] | None = None,
        detail_errors: dict[str, RegistryError] | None = None,
        search_error: RegistryError | None = None,
    ) -> None:
        self._default = default
        self._by_fingerprint = by_fingerprint or {}
        self._detail_errors = detail_errors or {}
        self._search_error = search_error
        self.searches: list[SearchParameters] = []
        self.details: list[str] = []

    def _all(self) -> dict[str, NormalizedStudy]:
        found = {item.nct_id: item for item in self._default}
        for group in self._by_fingerprint.values():
            found.update({item.nct_id: item for item in group})
        return found

    async def search_studies(
        self, parameters: SearchParameters, *, page_size: int | None = None
    ) -> SearchPage:
        self.searches.append(parameters)
        if self._search_error is not None:
            raise self._search_error

        studies = self._by_fingerprint.get(parameters.fingerprint, self._default)
        summaries = tuple(
            NormalizedStudy(summary=item.summary, locations=item.locations)
            for item in studies
        )
        return SearchPage(studies=summaries, total_count=len(summaries))

    async def get_study(self, nct_id: str) -> StudyNormalization:
        self.details.append(nct_id)
        error = self._detail_errors.get(nct_id)
        if error is not None:
            raise error
        found = self._all().get(nct_id)
        if found is None:
            raise KeyError(nct_id)
        return StudyNormalization(study=found)


# --------------------------------------------------------------------------
# Scripted decisions
# --------------------------------------------------------------------------


def decision(
    action_type: str,
    *,
    summary: str = "next step",
    search_intent: str | None = None,
    condition_terms: list[str] | None = None,
    location: str | None = None,
    additional_terms: list[str] | None = None,
    question: str | None = None,
    knowledge_gap_ids: list[str] | None = None,
    trial_ids: list[str] | None = None,
    ranked_trial_ids: list[str] | None = None,
) -> dict[str, Any]:
    """One orchestrator response, in schema shape."""
    return {
        "action_type": action_type,
        "decision_summary": summary,
        "search_intent": search_intent,
        "condition_terms": condition_terms,
        "location": location,
        "additional_terms": additional_terms,
        "question": question,
        "knowledge_gap_ids": knowledge_gap_ids,
        "trial_ids": trial_ids,
        "ranked_trial_ids": ranked_trial_ids,
    }


def search_decision(
    *terms: str, location: str | None = None, summary: str = "look for trials"
) -> dict[str, Any]:
    return decision(
        "SEARCH_TRIALS",
        summary=summary,
        search_intent=summary,
        condition_terms=list(terms) or ["breast cancer"],
        location=location,
    )


def inspect_decision(*nct_ids: str, summary: str = "read the closest matches") -> dict[str, Any]:
    return decision("INSPECT_TRIALS", summary=summary, trial_ids=list(nct_ids))


def ask_decision(
    question: str, *gap_ids: str, summary: str = "one detail would help"
) -> dict[str, Any]:
    return decision(
        "ASK_USER", summary=summary, question=question, knowledge_gap_ids=list(gap_ids)
    )


def finish_decision(*nct_ids: str, summary: str = "enough to answer") -> dict[str, Any]:
    return decision("FINISH", summary=summary, ranked_trial_ids=list(nct_ids))


# --------------------------------------------------------------------------
# Assembly
# --------------------------------------------------------------------------


def build_runtime(
    *,
    decisions: list[dict[str, Any] | ModelError],
    registry: FixtureRegistry,
    evaluator_responses: list[dict[str, Any] | ModelError] | None = None,
    reconciler_responses: list[dict[str, Any] | ModelError] | None = None,
    state: AgentState | None = None,
    policy: RuntimePolicy | None = None,
) -> tuple[AgentRuntime, dict[str, ScriptedModel]]:
    """Wire a runtime from scripted models. Returns the runtime and the models."""
    orchestrator_model = ScriptedModel(*decisions)
    evaluator_model = ScriptedModel(*(evaluator_responses or []))
    reconciler_model = ScriptedModel(*(reconciler_responses or []))

    counter = itertools.count(1)

    runtime = AgentRuntime(
        fact_id_factory=lambda: f"fact_{next(counter):012x}",
        orchestrator=Orchestrator(orchestrator_model),
        executor=CteActionExecutor(
            registry=registry,
            evaluator=EligibilityEvaluator(evaluator_model),
            policy=ExecutionPolicy(inspection_delay_seconds=0.0),
            sleep=_no_sleep,
        ),
        reconciler=ProfileReconciler(reconciler_model),
        state=state,
        policy=policy,
    )
    return runtime, {
        "orchestrator": orchestrator_model,
        "evaluator": evaluator_model,
        "reconciler": reconciler_model,
    }


async def _no_sleep(_seconds: float) -> None:
    return None
