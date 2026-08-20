"""Canonical agent state: the system's memory, versioned.

The model is not the memory. Everything the run knows lives here, and every
meaningful change increments ``state_version``. Mutation goes through methods
rather than direct field edits, because each change has invariants attached and
a version bump is not optional.

``candidates`` is keyed by NCT ID, so trial deduplication is structural rather
than a rule someone has to remember to apply.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from app.agent.contracts import ActionRecord, Budget, ProgressSignals
from app.domain.actions import AgentAction
from app.domain.common import (
    DomainModel,
    FrozenDomainModel,
    GapId,
    NctId,
    NonEmptyStr,
    SearchId,
    SessionId,
    TurnId,
    new_session_id,
    new_turn_id,
)
from app.domain.patient import (
    FactConflict,
    KnowledgeGap,
    PatientFact,
    PatientProfile,
)
from app.domain.trial import (
    CandidateLifecycle,
    CandidateTrial,
    DiscoveryMetadata,
    SearchRecord,
    ShortlistStatus,
    TrialLocation,
    TrialSummary,
)

DEFAULT_MAX_STEPS = 12
DEFAULT_MAX_SEARCHES = 4
DEFAULT_MAX_INSPECTIONS = 12
DEFAULT_MAX_CLARIFICATIONS = 4
DEFAULT_MAX_TRIALS_PER_INSPECTION = 6


# --------------------------------------------------------------------------
# Conversation
# --------------------------------------------------------------------------


class ConversationRole(StrEnum):
    PATIENT = "PATIENT"
    AGENT = "AGENT"


class ConversationTurn(FrozenDomainModel):
    """One message. Patient facts cite the turn they came from."""

    id: TurnId
    role: ConversationRole
    text: NonEmptyStr
    created_at_step: int = Field(ge=0)


# --------------------------------------------------------------------------
# Progress
# --------------------------------------------------------------------------


class CteProgressSignals(ProgressSignals):
    """What counts as getting somewhere in this domain.

    An action that runs, costs a model call, and moves none of these counters
    made no progress -- which is precisely the loop the no-progress guard
    exists to break.
    """

    patient_facts_added: int = Field(default=0, ge=0)
    conflicts_resolved: int = Field(default=0, ge=0)
    knowledge_gaps_resolved: int = Field(default=0, ge=0)
    novel_trials_found: int = Field(default=0, ge=0)
    trials_inspected: int = Field(default=0, ge=0)
    assessments_changed: int = Field(default=0, ge=0)
    shortlist_changed: int = Field(default=0, ge=0)


# --------------------------------------------------------------------------
# Budgets
# --------------------------------------------------------------------------


class AgentResourceBudget(DomainModel):
    """Bounded autonomy, made countable.

    Policy knobs rather than universal truths: these are starting values to be
    tuned against the behavioral suite. The agent can see what remains, which
    is part of how it decides whether to keep going.
    """

    steps: Budget = Budget(name="steps", limit=DEFAULT_MAX_STEPS)
    searches: Budget = Budget(name="searches", limit=DEFAULT_MAX_SEARCHES)
    inspections: Budget = Budget(name="inspections", limit=DEFAULT_MAX_INSPECTIONS)
    clarifications: Budget = Budget(name="clarifications", limit=DEFAULT_MAX_CLARIFICATIONS)
    max_trials_per_inspection: int = Field(default=DEFAULT_MAX_TRIALS_PER_INSPECTION, ge=1)
    """A per-action cap, not a running total -- so not a Budget."""

    def consume_step(self, amount: int = 1) -> None:
        self.steps = self.steps.consume(amount)

    def consume_search(self, amount: int = 1) -> None:
        self.searches = self.searches.consume(amount)

    def consume_inspection(self, amount: int = 1) -> None:
        self.inspections = self.inspections.consume(amount)

    def consume_clarification(self, amount: int = 1) -> None:
        self.clarifications = self.clarifications.consume(amount)

    def check_inspection_batch(self, size: int) -> None:
        """Reject a batch larger than policy allows, before any work happens."""
        if size > self.max_trials_per_inspection:
            raise ValueError(
                f"inspection batch of {size} exceeds the cap of "
                f"{self.max_trials_per_inspection}"
            )

    @property
    def any_exhausted(self) -> bool:
        return any(
            budget.is_exhausted
            for budget in (self.steps, self.searches, self.inspections, self.clarifications)
        )


# --------------------------------------------------------------------------
# Completion
# --------------------------------------------------------------------------


class RunStatus(StrEnum):
    """How the run is going, or how it ended.

    The three terminal states are distinguished because they mean different
    things to a reviewer: the agent judged it was done, or the runtime stopped
    it. Collapsing them would hide whether bounded autonomy was ever exercised.
    """

    RUNNING = "RUNNING"
    AWAITING_USER = "AWAITING_USER"
    COMPLETED = "COMPLETED"
    TERMINATED_BUDGET_EXHAUSTED = "TERMINATED_BUDGET_EXHAUSTED"
    TERMINATED_NO_PROGRESS = "TERMINATED_NO_PROGRESS"
    FAILED = "FAILED"


_TERMINAL_STATUSES = frozenset(
    {
        RunStatus.COMPLETED,
        RunStatus.TERMINATED_BUDGET_EXHAUSTED,
        RunStatus.TERMINATED_NO_PROGRESS,
        RunStatus.FAILED,
    }
)


class CompletionState(FrozenDomainModel):
    """The run's verdict, including the ranked shortlist when there is one.

    A shortlist requires a terminal status, but not necessarily ``COMPLETED``.
    A run cut short by its budget can still present what it found -- the status
    is what tells the reader the answer is partial. Withholding those trials
    because the agent never got to say "finished" would discard real work.
    """

    status: RunStatus = RunStatus.RUNNING
    finished_at_step: int | None = Field(default=None, ge=0)
    ranked_trial_ids: tuple[NctId, ...] = ()
    summary: str | None = None
    termination_reason: str | None = None

    @model_validator(mode="after")
    def _completion_invariants(self) -> CompletionState:
        if self.is_terminal and self.finished_at_step is None:
            raise ValueError("a finished run must record finished_at_step")
        if not self.is_terminal and self.finished_at_step is not None:
            raise ValueError("an unfinished run cannot record finished_at_step")
        if len(set(self.ranked_trial_ids)) != len(self.ranked_trial_ids):
            raise ValueError("a shortlist cannot list the same trial twice")
        if self.ranked_trial_ids and not self.is_terminal:
            raise ValueError("a run still in progress cannot present a shortlist")
        return self

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_STATUSES

    @property
    def is_awaiting_user(self) -> bool:
        return self.status is RunStatus.AWAITING_USER


# --------------------------------------------------------------------------
# AgentState
# --------------------------------------------------------------------------


class AgentState(DomainModel):
    """Everything one run knows, and the only thing that counts as true."""

    session_id: SessionId = Field(default_factory=new_session_id)
    state_version: int = Field(default=0, ge=0)
    current_step: int = Field(default=0, ge=0)
    patient_profile: PatientProfile = Field(default_factory=PatientProfile)
    searches: list[SearchRecord] = Field(default_factory=list)
    candidates: dict[NctId, CandidateTrial] = Field(default_factory=dict)
    knowledge_gaps: list[KnowledgeGap] = Field(default_factory=list)
    actions: list[ActionRecord[AgentAction]] = Field(default_factory=list)
    resource_budget: AgentResourceBudget = Field(default_factory=AgentResourceBudget)
    conversation: list[ConversationTurn] = Field(default_factory=list)
    completion: CompletionState = Field(default_factory=CompletionState)
    current_action: str | None = None
    """The action being executed right now, or ``None`` between actions.

    Exists so a client polling mid-run can say what is happening rather than
    inventing a loading message. Set before execution and cleared after, so it
    is always grounded in something the runtime is actually doing."""

    @model_validator(mode="after")
    def _candidate_keys_match(self) -> AgentState:
        for nct_id, candidate in self.candidates.items():
            if candidate.nct_id != nct_id:
                raise ValueError(f"candidate keyed as {nct_id} carries {candidate.nct_id}")
        return self

    # -- version ----------------------------------------------------------

    def _bump(self) -> int:
        self.state_version += 1
        return self.state_version

    # -- conversation -----------------------------------------------------

    def record_turn(self, role: ConversationRole, text: str) -> ConversationTurn:
        turn = ConversationTurn(
            id=new_turn_id(), role=role, text=text, created_at_step=self.current_step
        )
        self.conversation = [*self.conversation, turn]
        self._bump()
        return turn

    # -- patient profile --------------------------------------------------
    # Thin delegates so the state version cannot drift from the profile version.

    def add_patient_fact(self, fact: PatientFact) -> PatientFact:
        added = self.patient_profile.add_fact(fact)
        self._bump()
        return added

    def supersede_patient_fact(self, old_fact_id: str, replacement: PatientFact) -> PatientFact:
        superseded = self.patient_profile.supersede_fact(old_fact_id, replacement)
        self._bump()
        return superseded

    def record_fact_conflict(
        self, *, concept: str, fact_ids: tuple[str, ...], description: str
    ) -> FactConflict:
        conflict = self.patient_profile.record_conflict(
            concept=concept,
            fact_ids=fact_ids,
            description=description,
            step=self.current_step,
        )
        self._bump()
        return conflict

    def resolve_fact_conflict(self, conflict_id: str, *, note: str | None = None) -> FactConflict:
        resolved = self.patient_profile.resolve_conflict(
            conflict_id, step=self.current_step, note=note
        )
        self._bump()
        return resolved

    # -- knowledge gaps ---------------------------------------------------

    def open_gap(self, gap: KnowledgeGap) -> KnowledgeGap:
        if any(existing.id == gap.id for existing in self.knowledge_gaps):
            raise ValueError(f"duplicate gap id: {gap.id}")
        self.knowledge_gaps = [*self.knowledge_gaps, gap]
        self._bump()
        return gap

    def gap_by_id(self, gap_id: str) -> KnowledgeGap:
        for gap in self.knowledge_gaps:
            if gap.id == gap_id:
                return gap
        raise KeyError(f"unknown knowledge gap: {gap_id}")

    def _replace_gap(self, gap_id: str, replacement: KnowledgeGap) -> KnowledgeGap:
        for index, gap in enumerate(self.knowledge_gaps):
            if gap.id == gap_id:
                gaps = list(self.knowledge_gaps)
                gaps[index] = replacement
                self.knowledge_gaps = gaps
                self._bump()
                return replacement
        raise KeyError(f"unknown knowledge gap: {gap_id}")

    def replace_gap(self, gap_id: str, replacement: KnowledgeGap) -> KnowledgeGap:
        """Swap a gap for an updated copy, e.g. after another trial needs it too."""
        return self._replace_gap(gap_id, replacement)

    def mark_gap_asked(self, gap_id: str) -> KnowledgeGap:
        return self._replace_gap(gap_id, self.gap_by_id(gap_id).marked_asked())

    def resolve_gap(self, gap_id: str, *, fact_ids: tuple[str, ...] = ()) -> KnowledgeGap:
        gap = self.gap_by_id(gap_id)
        if not gap.is_open:
            raise ValueError(f"gap already resolved: {gap_id}")
        return self._replace_gap(gap_id, gap.resolved(self.current_step, fact_ids))

    def open_gaps(self) -> tuple[KnowledgeGap, ...]:
        return tuple(gap for gap in self.knowledge_gaps if gap.is_open)

    def unanswerable_gaps(self) -> tuple[KnowledgeGap, ...]:
        """Gaps we already asked about and still cannot close.

        The patient said "I don't know". Asking again is interrogation, not
        information gathering.
        """
        return tuple(gap for gap in self.open_gaps() if gap.asked_before)

    # -- searches and discovery -------------------------------------------

    def record_search(self, record: SearchRecord) -> SearchRecord:
        if any(existing.id == record.id for existing in self.searches):
            raise ValueError(f"duplicate search id: {record.id}")
        self.searches = [*self.searches, record]
        self._bump()
        return record

    def has_search_fingerprint(self, fingerprint: str) -> bool:
        """Whether this exact query has already run -- the duplicate-search check."""
        return any(search.fingerprint == fingerprint for search in self.searches)

    def register_discovery(
        self,
        summary: TrialSummary,
        *,
        search_id: SearchId,
        locations: tuple[TrialLocation, ...] = (),
    ) -> tuple[CandidateTrial, bool]:
        """Add a discovered trial. Returns the candidate and whether it is novel.

        Deduplication is structural: a second sighting of the same NCT ID
        returns the existing candidate untouched, so a trial found by three
        searches is still one candidate with one lifecycle.
        """
        existing = self.candidates.get(summary.nct_id)
        if existing is not None:
            return existing, False

        candidate = CandidateTrial(
            nct_id=summary.nct_id,
            discovery_metadata=DiscoveryMetadata(
                discovered_by_search_id=search_id,
                discovered_at_step=self.current_step,
            ),
            summary=summary,
            recruiting_locations=locations,
        )
        self.candidates = {**self.candidates, summary.nct_id: candidate}
        self._bump()
        return candidate, True

    def candidate(self, nct_id: str) -> CandidateTrial:
        try:
            return self.candidates[nct_id]
        except KeyError as exc:
            raise KeyError(f"unknown candidate: {nct_id}") from exc

    def candidates_in(self, *stages: CandidateLifecycle) -> tuple[CandidateTrial, ...]:
        wanted = frozenset(stages)
        return tuple(c for c in self.candidates.values() if c.inspection_status in wanted)

    def shortlisted_candidates(self) -> tuple[CandidateTrial, ...]:
        return tuple(
            c for c in self.candidates.values() if c.shortlist_status is ShortlistStatus.SHORTLISTED
        )

    def stale_candidates(self) -> tuple[CandidateTrial, ...]:
        """Candidates assessed against a patient profile that has since moved.

        The dependency information for narrowing this further -- which facts
        each assessment actually used -- is already carried on the evidence.
        """
        version = self.patient_profile.profile_version
        return tuple(c for c in self.candidates.values() if c.is_stale_against(version))

    # -- actions and stepping ---------------------------------------------

    def begin_step(self) -> int:
        """Open a control cycle, consuming the step budget.

        Raises when exhausted -- the runtime catches that and terminates
        gracefully rather than looping.
        """
        self.resource_budget.consume_step()
        self.current_step += 1
        self._bump()
        return self.current_step

    def begin_action(self, action_type: str) -> None:
        self.current_action = action_type
        self._bump()

    def end_action(self) -> None:
        self.current_action = None
        self._bump()

    def record_action(self, record: ActionRecord[AgentAction]) -> ActionRecord[AgentAction]:
        self.actions = [*self.actions, record]
        self._bump()
        return record

    def set_completion(self, completion: CompletionState) -> CompletionState:
        self.completion = completion
        self._bump()
        return completion

    # -- metrics ----------------------------------------------------------

    @property
    def discovered_count(self) -> int:
        return len(self.candidates)

    @property
    def inspected_count(self) -> int:
        """Trials whose full detail was actually fetched.

        Counts a candidate rejected *after* inspection on a hard failure -- the
        work was done -- but not one dropped at coarse screening, which never
        cost a fetch.
        """
        return sum(1 for c in self.candidates.values() if c.deep_inspected)

    @property
    def inspection_rate(self) -> float | None:
        """Selectivity, made visible. ``None`` when nothing has been discovered."""
        if not self.candidates:
            return None
        return self.inspected_count / len(self.candidates)

    def open_gap_ids(self) -> tuple[GapId, ...]:
        return tuple(gap.id for gap in self.open_gaps())
