"""Canonical state to decision context.

The orchestrator does not get `AgentState`. It gets a projection: the facts and
summaries a next-action decision actually turns on, deterministically derived,
with everything else left behind.

What is deliberately excluded, and why:

- **Raw registry records.** A candidate summary says what it is and where it
  stands. The criteria blob belongs to the evaluator, which reads one trial at
  a time.
- **Full conversation history.** Canonical state is the memory. Re-deriving
  truth from chat transcripts is the failure mode the whole design avoids.
- **Superseded and conflicting facts.** Except as a conflict count -- the agent
  needs to know a contradiction exists, not to relitigate it.
- **Assessment internals.** Counts of material unknowns, not every evidence item.

Being a projection is what makes the context small enough to reason over and
cheap enough to send every cycle. Data minimisation and decision quality point
the same way here.
"""

from __future__ import annotations

from pydantic import Field

from app.agent.contracts import RuntimeModel
from app.domain.actions import ActionType
from app.domain.eligibility import EligibilityClassification
from app.domain.state import AgentState
from app.domain.trial import CandidateLifecycle

MAX_TITLE_LENGTH = 110
MAX_RECENT_ACTIONS = 6
MAX_CANDIDATES_SHOWN = 25


class FactView(RuntimeModel):
    fact_id: str
    concept: str
    value: str
    qualifier: str = ""
    """Short note on standing: unconfirmed, uncertain, inferred."""

    def render(self) -> str:
        suffix = f" ({self.qualifier})" if self.qualifier else ""
        return f"- {self.concept}: {self.value}{suffix} [{self.fact_id}]"


class GapView(RuntimeModel):
    gap_id: str
    concept: str
    reason: str
    impact: str
    asked_before: bool
    affected_trials: int = 0

    def render(self) -> str:
        state = "already asked, unresolved" if self.asked_before else "not yet asked"
        affects = f", affects {self.affected_trials} trials" if self.affected_trials else ""
        return f"- {self.gap_id} [{self.impact}{affects}, {state}] {self.concept}: {self.reason}"


class SearchView(RuntimeModel):
    intent: str
    terms: str
    narrowed_by: str = ""
    """Additional terms this search carried, if any.

    Shown because they are the part most likely to have emptied the result and
    the part the agent cannot otherwise see. Without them two materially
    different searches render identically -- observed live, an agent issued one
    query narrowed on five terms and a second narrowed on four, and its own
    history described both as the same search returning nothing.
    """

    location: str | None
    total_found: int
    returned: int
    novel: int
    step: int

    def render(self) -> str:
        where = f" in {self.location}" if self.location else ""
        narrowed = f" narrowed by {self.narrowed_by}" if self.narrowed_by else ""
        return (
            f"- step {self.step}: {self.terms}{where}{narrowed} -> "
            f"{self.total_found} matches, {self.returned} returned, "
            f"{self.novel} new ({self.intent})"
        )


class CandidateView(RuntimeModel):
    nct_id: str
    title: str
    phase: str
    lifecycle: str
    screening: str | None = None
    classification: str | None = None
    material_unknowns: int = 0
    locations: str = ""

    def render(self) -> str:
        parts = [f"- {self.nct_id} [{self.lifecycle}]"]
        if self.classification:
            parts.append(self.classification)
        elif self.screening:
            parts.append(f"screening {self.screening}")
        if self.material_unknowns:
            parts.append(f"{self.material_unknowns} open questions")
        if self.locations:
            parts.append(self.locations)
        return f"{' | '.join(parts)}\n    {self.title}"


class BudgetView(RuntimeModel):
    steps_remaining: int
    searches_remaining: int
    inspections_remaining: int
    clarifications_remaining: int
    max_per_inspection: int

    def render(self) -> str:
        return (
            f"steps {self.steps_remaining} | searches {self.searches_remaining} | "
            f"inspections {self.inspections_remaining} "
            f"(max {self.max_per_inspection} per action) | "
            f"questions {self.clarifications_remaining}"
        )


class OrchestratorContext(RuntimeModel):
    """Everything the next decision turns on, and nothing else."""

    step: int
    patient_facts: tuple[FactView, ...] = ()
    open_conflicts: tuple[str, ...] = ()
    unresolved_inferences: tuple[str, ...] = ()
    knowledge_gaps: tuple[GapView, ...] = ()
    searches: tuple[SearchView, ...] = ()
    candidates: tuple[CandidateView, ...] = ()
    candidates_hidden: int = 0
    budgets: BudgetView
    recent_actions: tuple[str, ...] = ()
    no_progress_streak: int = 0
    available_actions: tuple[ActionType, ...] = ()
    notes: tuple[str, ...] = ()
    """Runtime observations: rejections, failures, stall warnings."""

    counts: dict[str, int] = Field(default_factory=dict)

    def render(self) -> str:
        """Lay the context out for a model. Plain text, no JSON dumps."""
        sections: list[str] = [f"STEP {self.step}"]

        sections.append(
            "WHAT THE PATIENT HAS TOLD US\n"
            + (
                "\n".join(fact.render() for fact in self.patient_facts)
                if self.patient_facts
                else "(nothing recorded yet)"
            )
        )

        if self.open_conflicts:
            sections.append(
                "UNRESOLVED CONTRADICTIONS\n"
                + "\n".join(f"- {item}" for item in self.open_conflicts)
            )
        if self.unresolved_inferences:
            sections.append(
                "ASSUMPTIONS AWAITING CONFIRMATION\n"
                + "\n".join(f"- {item}" for item in self.unresolved_inferences)
            )

        sections.append(
            "OPEN QUESTIONS RAISED BY TRIALS\n"
            + (
                "\n".join(gap.render() for gap in self.knowledge_gaps)
                if self.knowledge_gaps
                else "(none)"
            )
        )

        sections.append(
            "SEARCHES SO FAR\n"
            + (
                "\n".join(search.render() for search in self.searches)
                if self.searches
                else "(none yet)"
            )
        )

        candidate_lines = (
            "\n".join(candidate.render() for candidate in self.candidates)
            if self.candidates
            else "(none yet)"
        )
        if self.candidates_hidden:
            candidate_lines += f"\n    ... and {self.candidates_hidden} more not shown"
        sections.append(f"TRIALS FOUND\n{candidate_lines}")

        summary = ", ".join(f"{key} {value}" for key, value in sorted(self.counts.items()))
        sections.append(f"PROGRESS\n{summary}")

        if self.recent_actions:
            sections.append(
                "RECENT ACTIONS\n" + "\n".join(f"- {item}" for item in self.recent_actions)
            )

        sections.append(f"REMAINING BUDGET\n{self.budgets.render()}")

        if self.notes:
            sections.append("RUNTIME NOTES\n" + "\n".join(f"- {note}" for note in self.notes))

        sections.append(
            "AVAILABLE ACTIONS\n" + ", ".join(self.available_actions)
        )
        return "\n\n".join(sections)


class StateProjector:
    """Builds the decision context. Deterministic and side-effect free."""

    def __init__(
        self,
        *,
        max_candidates: int = MAX_CANDIDATES_SHOWN,
        max_recent_actions: int = MAX_RECENT_ACTIONS,
    ) -> None:
        self._max_candidates = max_candidates
        self._max_recent_actions = max_recent_actions

    def project(
        self,
        state: AgentState,
        *,
        available: tuple[ActionType, ...],
        no_progress_streak: int = 0,
        notes: tuple[str, ...] = (),
    ) -> OrchestratorContext:
        candidates, hidden = self._candidates(state)
        return OrchestratorContext(
            step=state.current_step,
            patient_facts=self._facts(state),
            open_conflicts=self._conflicts(state),
            unresolved_inferences=self._inferences(state),
            knowledge_gaps=self._gaps(state),
            searches=self._searches(state),
            candidates=candidates,
            candidates_hidden=hidden,
            budgets=self._budgets(state),
            recent_actions=self._recent_actions(state),
            no_progress_streak=no_progress_streak,
            available_actions=available,
            notes=notes,
            counts=self._counts(state),
        )

    # -- sections ---------------------------------------------------------

    @staticmethod
    def _facts(state: AgentState) -> tuple[FactView, ...]:
        views: list[FactView] = []
        for fact in state.patient_profile.active_facts():
            if fact.is_unknown:
                qualifier = "patient does not know"
                value = "unknown"
            else:
                value = str(fact.value)
                qualifier = ""
                if fact.requires_confirmation:
                    qualifier = "unconfirmed"
                if fact.is_model_derived and fact.inference_reason:
                    qualifier = "inferred, unconfirmed"
            views.append(
                FactView(
                    fact_id=fact.id, concept=fact.concept, value=value, qualifier=qualifier
                )
            )
        return tuple(views)

    @staticmethod
    def _conflicts(state: AgentState) -> tuple[str, ...]:
        """Show a contradiction *and* the values it is between.

        Conflicting facts are excluded from ``active_facts``, which is correct
        -- neither side counts as known. But projecting only the description
        left the orchestrator able to see that something was disputed without
        seeing what the candidates were. It could then neither judge how much
        the contradiction mattered nor ask a question that would settle it.
        """
        profile = state.patient_profile
        lines: list[str] = []

        for conflict in profile.open_conflicts():
            candidates: list[str] = []
            for fact_id in conflict.fact_ids:
                try:
                    fact = profile.fact_by_id(fact_id)
                except KeyError:  # pragma: no cover - ids come from the profile
                    continue
                candidates.append(f"{fact.value or 'unknown'} [{fact.id}]")
            options = " vs ".join(candidates) if candidates else "unrecorded values"
            lines.append(f"{conflict.concept}: {options} — {conflict.description}")
        return tuple(lines)

    @staticmethod
    def _inferences(state: AgentState) -> tuple[str, ...]:
        profile = state.patient_profile
        return tuple(
            f"{profile.fact_by_id(fact_id).concept}: "
            f"{profile.fact_by_id(fact_id).inference_reason}"
            for fact_id in profile.unresolved_inferences
        )

    @staticmethod
    def _gaps(state: AgentState) -> tuple[GapView, ...]:
        return tuple(
            GapView(
                gap_id=gap.id,
                concept=gap.concept,
                reason=gap.reason,
                impact=gap.impact.value,
                asked_before=gap.asked_before,
                affected_trials=len(gap.related_trial_ids),
            )
            for gap in state.open_gaps()
        )

    @staticmethod
    def _searches(state: AgentState) -> tuple[SearchView, ...]:
        return tuple(
            SearchView(
                intent=record.search_intent,
                terms=" OR ".join(record.normalized_parameters.condition_terms),
                narrowed_by=", ".join(record.normalized_parameters.additional_terms),
                location=record.normalized_parameters.location,
                total_found=record.result_count,
                returned=len(record.returned_trial_ids),
                novel=record.novel_count,
                step=record.executed_at_step,
            )
            for record in state.searches
        )

    def _candidates(self, state: AgentState) -> tuple[tuple[CandidateView, ...], int]:
        """Most decision-relevant first, so a truncation loses the least."""
        ordered = sorted(state.candidates.values(), key=_candidate_sort_key)
        shown = ordered[: self._max_candidates]
        views: list[CandidateView] = []

        for candidate in shown:
            screening = candidate.deterministic_screening
            assessment = candidate.semantic_assessment
            title = candidate.summary.title
            if len(title) > MAX_TITLE_LENGTH:
                title = f"{title[:MAX_TITLE_LENGTH].rstrip()}..."

            countries = tuple(
                dict.fromkeys(
                    location.country
                    for location in candidate.recruiting_locations
                    if location.country
                )
            )
            views.append(
                CandidateView(
                    nct_id=candidate.nct_id,
                    title=title,
                    phase=candidate.summary.phase.value,
                    lifecycle=candidate.inspection_status.value,
                    screening=screening.overall.value if screening else None,
                    classification=(
                        assessment.classification.value if assessment else None
                    ),
                    material_unknowns=(
                        len(assessment.material_unknowns) if assessment else 0
                    ),
                    locations=", ".join(countries[:3]),
                )
            )
        return tuple(views), max(0, len(ordered) - len(shown))

    @staticmethod
    def _budgets(state: AgentState) -> BudgetView:
        budget = state.resource_budget
        return BudgetView(
            steps_remaining=budget.steps.remaining,
            searches_remaining=budget.searches.remaining,
            inspections_remaining=budget.inspections.remaining,
            clarifications_remaining=budget.clarifications.remaining,
            max_per_inspection=budget.max_trials_per_inspection,
        )

    def _recent_actions(self, state: AgentState) -> tuple[str, ...]:
        recent = state.actions[-self._max_recent_actions :]
        return tuple(
            f"step {record.step} {record.action_type}: "
            f"{record.result_summary or 'in progress'}"
            for record in recent
        )

    @staticmethod
    def _counts(state: AgentState) -> dict[str, int]:
        evaluated = [
            candidate
            for candidate in state.candidates.values()
            if candidate.semantic_assessment is not None
        ]
        return {
            "discovered": len(state.candidates),
            "inspected": state.inspected_count,
            "ruled_out": sum(
                1
                for candidate in state.candidates.values()
                if candidate.inspection_status is CandidateLifecycle.REJECTED
            ),
            "likely_eligible": sum(
                1
                for candidate in evaluated
                if candidate.semantic_assessment is not None
                and candidate.semantic_assessment.classification
                is EligibilityClassification.LIKELY_ELIGIBLE
            ),
            "possibly_eligible": sum(
                1
                for candidate in evaluated
                if candidate.semantic_assessment is not None
                and candidate.semantic_assessment.classification
                is EligibilityClassification.POSSIBLY_ELIGIBLE
            ),
        }


_LIFECYCLE_ORDER = {
    CandidateLifecycle.EVALUATED: 0,
    CandidateLifecycle.SHORTLISTED: 1,
    CandidateLifecycle.INSPECTED: 2,
    CandidateLifecycle.SELECTED_FOR_INSPECTION: 3,
    CandidateLifecycle.SCREENED: 4,
    CandidateLifecycle.DISCOVERED: 5,
    CandidateLifecycle.REJECTED: 9,
}

_CLASSIFICATION_ORDER = {
    EligibilityClassification.LIKELY_ELIGIBLE: 0,
    EligibilityClassification.POSSIBLY_ELIGIBLE: 1,
    EligibilityClassification.LIKELY_NOT_ELIGIBLE: 2,
}


def _candidate_sort_key(candidate: object) -> tuple[int, int, str]:
    from app.domain.trial import CandidateTrial

    assert isinstance(candidate, CandidateTrial)
    assessment = candidate.semantic_assessment
    return (
        _LIFECYCLE_ORDER.get(candidate.inspection_status, 6),
        _CLASSIFICATION_ORDER.get(assessment.classification, 3) if assessment else 3,
        candidate.nct_id,
    )


def rank_candidates(state: AgentState) -> tuple[str, ...]:
    """Deterministic ranking, used for the partial result when a run is cut short.

    Interpretable ordering rather than a score: assessed and viable first,
    likely before possible, fewer open questions before more. No number is shown
    to anyone, because there is no number worth showing.
    """
    viable = [
        candidate
        for candidate in state.candidates.values()
        if candidate.semantic_assessment is not None
        and not candidate.has_hard_failure
        and candidate.semantic_assessment.classification
        is not EligibilityClassification.LIKELY_NOT_ELIGIBLE
    ]

    def key(candidate: object) -> tuple[int, int, str]:
        from app.domain.trial import CandidateTrial

        assert isinstance(candidate, CandidateTrial)
        assessment = candidate.semantic_assessment
        assert assessment is not None
        return (
            _CLASSIFICATION_ORDER.get(assessment.classification, 3),
            len(assessment.material_unknowns),
            candidate.nct_id,
        )

    return tuple(candidate.nct_id for candidate in sorted(viable, key=key))
