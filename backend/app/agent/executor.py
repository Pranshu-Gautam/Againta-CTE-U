"""Executing semantic actions against the real tools.

This is the one CTE-specific module inside ``agent/``: the seam where the
domain-agnostic runtime meets the registry, the screener and the evaluator. The
runtime depends on the :class:`ActionExecutor` protocol, not on this class, so
the loop itself stays free of clinical concepts.

Batching lives here, and it is mechanical, not semantic. Inspecting six trials
is *one* decision the agent made on the evidence it had; carrying it out is six
fetches, six screenings and up to six evaluations. The agent chose once.

**Pacing is policy and belongs here.** Phase 2 measured the live registry
rate-limiting bursts of detail requests. The adapter reports that honestly as a
transient failure; deciding to space requests out is an orchestration decision,
so the delay sits in this module rather than hidden inside the HTTP client.

Every action returns a :class:`ToolOutcome` carrying the state versions either
side and the progress it made, so the runtime can judge whether anything
actually happened without knowing what a trial is.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from pydantic import Field

from app.agent.contracts import (
    ActionMetrics,
    FailureCategory,
    OutcomeStatus,
    RuntimeModel,
    ToolError,
    ToolOutcome,
)
from app.agent.model import ModelError
from app.domain.actions import (
    AgentAction,
    AskUserAction,
    FinishAction,
    InspectTrialsAction,
    SearchTrialsAction,
)
from app.domain.common import new_gap_id, new_search_id
from app.domain.patient import KnowledgeGap
from app.domain.state import (
    AgentState,
    CompletionState,
    ConversationRole,
    CteProgressSignals,
    RunStatus,
)
from app.domain.trial import (
    CandidateLifecycle,
    SearchParameters,
    SearchRecord,
    SearchStatus,
    ShortlistStatus,
)
from app.eligibility.askability import suppression_reason
from app.eligibility.deterministic import PatientScreeningProfile, screen_candidate
from app.eligibility.evaluator import EligibilityEvaluator, KnowledgeGapCandidate
from app.trials.client import RegistryError, TrialRegistry

CteOutcome = ToolOutcome[str, CteProgressSignals]


class ActionExecutor(Protocol):
    """What the runtime needs from whatever carries its actions out."""

    async def execute(self, action: AgentAction, state: AgentState) -> CteOutcome: ...


class ExecutionPolicy(RuntimeModel):
    """Runtime knobs for carrying actions out."""

    inspection_delay_seconds: float = Field(default=1.0, ge=0)
    """Gap between detail fetches within one inspection batch.

    Set from the Phase 2 measurement: roughly a dozen back-to-back fetches drew
    HTTP 429. Spacing them keeps a legal six-trial batch clear of the limit.
    """

    search_page_size: int = Field(default=40, ge=1, le=200)
    """One page per search. Walking every page is not the agent's job, and
    depth beyond this has never been what a better answer needed."""


class CteActionExecutor:
    """Carries out the four actions against the clinical-trials tools."""

    def __init__(
        self,
        *,
        registry: TrialRegistry,
        evaluator: EligibilityEvaluator,
        policy: ExecutionPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._registry = registry
        self._evaluator = evaluator
        self._policy = policy or ExecutionPolicy()
        self._sleep = sleep

    async def execute(self, action: AgentAction, state: AgentState) -> CteOutcome:
        started = time.perf_counter()
        before = state.state_version

        if isinstance(action, SearchTrialsAction):
            outcome = await self._search(action, state, before)
        elif isinstance(action, InspectTrialsAction):
            outcome = await self._inspect(action, state, before)
        elif isinstance(action, AskUserAction):
            outcome = self._ask(action, state, before)
        else:
            outcome = self._finish(action, state, before)

        elapsed = (time.perf_counter() - started) * 1000
        return outcome.model_copy(
            update={"metrics": outcome.metrics.model_copy(update={"duration_ms": elapsed})}
        )

    # -- SEARCH ------------------------------------------------------------

    async def _search(
        self, action: SearchTrialsAction, state: AgentState, before: int
    ) -> CteOutcome:
        parameters = action.to_parameters()
        state.resource_budget.consume_search()

        try:
            page = await self._registry.search_studies(
                parameters, page_size=self._policy.search_page_size
            )
        except RegistryError as exc:
            # Canonical state is untouched apart from the consumed budget: a
            # failed search is a spent attempt, not a corrupted run.
            return _failed(
                before,
                state,
                exc.category,
                f"The trial registry could not be reached: {exc.message}.",
                exc.detail,
            )

        search_id = new_search_id()
        novel: list[str] = []
        duplicates: list[str] = []
        screening_profile = PatientScreeningProfile.from_profile(state.patient_profile)

        for study in page.studies:
            candidate, is_novel = state.register_discovery(
                study.summary, search_id=search_id, locations=study.locations
            )
            (novel if is_novel else duplicates).append(study.nct_id)
            if not is_novel:
                continue

            # Cheap screening on what discovery returned: recruitment status and
            # geography. The clinical checks need an inspected record.
            screening = screen_candidate(screening_profile, study, step=state.current_step)
            candidate.deterministic_screening = screening
            if screening.hard_failures:
                candidate.advance_to(
                    CandidateLifecycle.REJECTED, reason=screening.hard_failures[0].explanation
                )
            else:
                candidate.advance_to(CandidateLifecycle.SCREENED)

        status = SearchStatus.SUCCEEDED if page.studies else SearchStatus.EMPTY
        returned = tuple(page.returned_nct_ids)
        summary = (
            f"{page.total_count} matches, {len(returned)} returned, {len(novel)} new"
            if returned
            else _empty_search_summary(parameters)
        )

        state.record_search(
            SearchRecord(
                id=search_id,
                search_intent=action.search_intent,
                normalized_parameters=parameters,
                result_count=max(page.total_count, len(returned)),
                returned_trial_ids=returned,
                novel_trial_ids=tuple(novel),
                duplicate_trial_ids=tuple(duplicates),
                executed_at_step=state.current_step,
                status=status,
                result_summary=summary,
            )
        )

        return CteOutcome(
            status=OutcomeStatus.SUCCESS if novel else OutcomeStatus.EMPTY,
            data=summary,
            state_version_before=before,
            state_version_after=state.state_version,
            progress_signals=CteProgressSignals(novel_trials_found=len(novel)),
            metrics=ActionMetrics(tool_calls=1),
        )

    # -- INSPECT -----------------------------------------------------------

    async def _inspect(
        self, action: InspectTrialsAction, state: AgentState, before: int
    ) -> CteOutcome:
        screening_profile = PatientScreeningProfile.from_profile(state.patient_profile)
        inspected = 0
        evaluated = 0
        avoided = 0
        model_calls = 0
        input_tokens = 0
        output_tokens = 0
        gap_candidates: list[KnowledgeGapCandidate] = []
        failures: list[str] = []

        for index, nct_id in enumerate(action.trial_ids):
            candidate = state.candidate(nct_id)
            candidate.advance_to(CandidateLifecycle.SELECTED_FOR_INSPECTION)

            if index and self._policy.inspection_delay_seconds:
                await self._sleep(self._policy.inspection_delay_seconds)

            try:
                normalization = await self._registry.get_study(nct_id)
            except RegistryError as exc:
                # One unreachable trial must not lose the rest of the batch.
                failures.append(f"{nct_id}: {exc.message}")
                candidate.advance_to(
                    CandidateLifecycle.REJECTED, reason=f"could not be retrieved: {exc.message}"
                )
                continue

            study = normalization.study
            if study is None or study.eligibility is None:
                failures.append(f"{nct_id}: record could not be read")
                candidate.advance_to(
                    CandidateLifecycle.REJECTED, reason="registry record could not be read"
                )
                continue

            state.resource_budget.consume_inspection()
            candidate.recruiting_locations = study.locations
            candidate.normalized_eligibility = study.eligibility
            screening = screen_candidate(screening_profile, study, step=state.current_step)
            candidate.deterministic_screening = screening
            candidate.advance_to(CandidateLifecycle.INSPECTED)
            inspected += 1

            try:
                evaluation = await self._evaluator.evaluate(
                    nct_id=nct_id,
                    eligibility=study.eligibility,
                    screening=screening,
                    profile=state.patient_profile,
                )
            except ModelError as exc:
                # One trial the evaluator could not produce a usable reading
                # for. The registry-unreadable case a few lines up already
                # degrades this way; there is no reason an unreadable *model*
                # response should be the one thing that destroys a run which
                # has already assessed other trials. Observed live: a response
                # citing a criterion that was never supplied was correctly
                # rejected by validation, and the rejection propagated out of
                # the run.
                #
                # The candidate stays INSPECTED with no assessment: it cannot
                # be shortlisted, and it is not marked REJECTED either, because
                # failing to read something is not evidence against it.
                failures.append(f"{nct_id}: could not be assessed ({exc.message})")
                continue
            model_calls += evaluation.model_calls
            avoided += evaluation.avoided_model_calls
            input_tokens += evaluation.input_tokens
            output_tokens += evaluation.output_tokens

            candidate.semantic_assessment = evaluation.assessment
            candidate.evidence = evaluation.assessment.all_evidence
            candidate.evaluated_against_profile_version = (
                state.patient_profile.profile_version
            )

            if screening.hard_failures:
                candidate.advance_to(
                    CandidateLifecycle.REJECTED,
                    reason=screening.hard_failures[0].explanation,
                )
            else:
                candidate.advance_to(CandidateLifecycle.EVALUATED)
                evaluated += 1

            gap_candidates.extend(evaluation.gap_candidates)

        opened, withheld = _register_gaps(state, gap_candidates)
        state._bump()

        summary = f"{inspected} inspected, {evaluated} assessed"
        if avoided:
            summary += f", {avoided} model call{'s' if avoided > 1 else ''} avoided"
        if opened:
            summary += f", {opened} new question{'s' if opened > 1 else ''} raised"
        if withheld:
            # Visible on purpose: a withheld question is a decision, and a
            # silent one would be indistinguishable from a gap never found.
            summary += f", {len(withheld)} question{'s' if len(withheld) > 1 else ''} withheld"
        if failures:
            summary += f", {len(failures)} could not be retrieved"

        return CteOutcome(
            status=OutcomeStatus.SUCCESS if inspected else OutcomeStatus.EMPTY,
            data=summary,
            state_version_before=before,
            state_version_after=state.state_version,
            progress_signals=CteProgressSignals(
                trials_inspected=inspected, assessments_changed=evaluated
            ),
            metrics=ActionMetrics(
                model_calls=model_calls,
                tool_calls=len(action.trial_ids),
                avoided_model_calls=avoided,
            ),
        )

    # -- ASK_USER ----------------------------------------------------------

    def _ask(self, action: AskUserAction, state: AgentState, before: int) -> CteOutcome:
        """Pause cleanly. Nothing else happens until the patient answers."""
        state.resource_budget.consume_clarification()
        for gap_id in action.knowledge_gap_ids:
            state.mark_gap_asked(gap_id)

        state.record_turn(ConversationRole.AGENT, action.question)
        state.set_completion(
            CompletionState(status=RunStatus.AWAITING_USER, summary=action.question)
        )
        return CteOutcome(
            status=OutcomeStatus.SUCCESS,
            data=action.question,
            state_version_before=before,
            state_version_after=state.state_version,
            progress_signals=CteProgressSignals(),
        )

    # -- FINISH ------------------------------------------------------------

    def _finish(self, action: FinishAction, state: AgentState, before: int) -> CteOutcome:
        for candidate in state.candidates.values():
            candidate.shortlist_status = ShortlistStatus.EXCLUDED

        for nct_id in action.ranked_trial_ids:
            candidate = state.candidate(nct_id)
            if candidate.inspection_status is CandidateLifecycle.EVALUATED:
                candidate.advance_to(CandidateLifecycle.SHORTLISTED)
            candidate.shortlist_status = ShortlistStatus.SHORTLISTED

        summary = (
            f"{len(action.ranked_trial_ids)} candidate trials to discuss with your doctor"
            if action.ranked_trial_ids
            else "no suitable recruiting trials were found"
        )
        state.set_completion(
            CompletionState(
                status=RunStatus.COMPLETED,
                finished_at_step=state.current_step,
                ranked_trial_ids=action.ranked_trial_ids,
                summary=summary,
            )
        )
        return CteOutcome(
            status=OutcomeStatus.SUCCESS,
            data=summary,
            state_version_before=before,
            state_version_after=state.state_version,
            progress_signals=CteProgressSignals(
                shortlist_changed=len(action.ranked_trial_ids) or 1
            ),
        )



def _empty_search_summary(parameters: SearchParameters) -> str:
    """Say *why* a search came back empty, when the query itself is a suspect.

    ``additional_terms`` become the registry's ``query.term``, which is a much
    harsher filter than "narrowing" suggests: measured against the live API,
    33 recruiting breast-cancer trials in Denmark drop to 0 on the single extra
    term "postmenopausal". Reported as a plain "no trials matched", that is
    indistinguishable from a registry that genuinely holds nothing, and the
    agent has no way to tell which it is.

    This is an observation, not a retry. The runtime does not quietly re-run a
    different query on the agent's behalf -- it tells it what happened and lets
    it decide, which is where that decision belongs.
    """
    if parameters.additional_terms:
        terms = ", ".join(parameters.additional_terms)
        return (
            "no recruiting trials matched. The query narrowed on "
            f"{terms} -- every one of those must appear in a study's text, so "
            "a search without them may return results."
        )
    return "no recruiting trials matched"


def _register_gaps(
    state: AgentState, candidates: list[KnowledgeGapCandidate]
) -> tuple[int, list[str]]:
    """Merge gap candidates into open questions, one per concept.

    Three trials all needing HER2 status is one question, not three -- and the
    number of trials it would unblock is exactly what makes it worth asking.
    """
    existing = {gap.concept.lower(): gap for gap in state.open_gaps()}
    suppressed: list[str] = []
    merged: dict[str, list[KnowledgeGapCandidate]] = {}
    for candidate in candidates:
        merged.setdefault(candidate.concept.lower(), []).append(candidate)

    opened = 0
    for concept, group in merged.items():
        trials = tuple(dict.fromkeys(item.related_trial_id for item in group))

        # Some gaps are real and still must never be put to the patient,
        # because their own answers already settle them. The criterion stays
        # UNKNOWN either way; only the question is withheld.
        withheld = suppression_reason(
            concept, group[0].candidate_question, state.patient_profile
        )
        if withheld is not None:
            suppressed.append(f"{concept} ({withheld})")
            continue

        if concept in existing:
            gap = existing[concept]
            combined = tuple(dict.fromkeys((*gap.related_trial_ids, *trials)))
            if combined != gap.related_trial_ids:
                state.replace_gap(
                    gap.id, gap.model_copy(update={"related_trial_ids": combined})
                )
            continue

        first = group[0]
        state.open_gap(
            KnowledgeGap(
                id=new_gap_id(),
                concept=first.concept,
                reason=(
                    f"Required by {len(trials)} trial{'s' if len(trials) > 1 else ''} "
                    "under consideration."
                ),
                related_trial_ids=trials,
                impact=first.impact,
                candidate_question=first.candidate_question,
                created_at_step=state.current_step,
            )
        )
        opened += 1
    return opened, suppressed


def _failed(
    before: int,
    state: AgentState,
    category: FailureCategory,
    message: str,
    detail: str | None,
) -> CteOutcome:
    return CteOutcome(
        status=OutcomeStatus.FAILURE,
        error=ToolError(category=category, message=message, detail=detail),
        state_version_before=before,
        state_version_after=state.state_version,
        progress_signals=CteProgressSignals(),
    )
