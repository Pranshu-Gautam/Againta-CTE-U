"""Turning canonical state into what a patient is shown.

Deterministic. Every line comes from evidence already recorded by the screener
or the evaluator -- there is no second model call here, and no opportunity to
introduce a claim the evidence does not support.

Three rules govern the output:

**Invent no medical facts.** Reasons are drawn verbatim from evidence
explanations. If the evaluator did not say it, it does not appear.

**Never imply confirmed eligibility.** Every result carries
``requires_clinical_confirmation`` as a structural field, not as UI copy that a
redesign could drop.

**Say what still needs checking.** Unknowns are surfaced as things to confirm
with the study team, not quietly omitted to make a card look cleaner.
"""

from __future__ import annotations

from app.domain.common import FrozenDomainModel
from app.domain.eligibility import (
    CriterionOutcome,
    EligibilityClassification,
)
from app.domain.state import AgentState
from app.domain.trial import CandidateTrial, TrialLocation
from app.eligibility.deterministic import PatientScreeningProfile, canonical_country

SAFETY_NOTICE = (
    "These are candidate matches, not confirmed eligibility. Final eligibility is "
    "decided by the study team. Please discuss any trial with your doctor."
)

MAX_REASONS = 3
MAX_CONFIRMATIONS = 3
MAX_MISMATCHES = 3


class PatientTrialResult(FrozenDomainModel):
    """One trial as the patient sees it."""

    nct_id: str
    title: str
    phase: str
    status: str
    nearest_location: str | None = None
    classification: EligibilityClassification
    why_it_may_fit: tuple[str, ...] = ()
    why_it_may_not_fit: tuple[str, ...] = ()
    """What counts against this trial.

    Without it a card marked "likely not eligible" showed three reasons it
    might fit and nothing at all about what ruled it out -- which reads as an
    unexplained rejection, and hides the very thing the patient would want to
    check with their doctor. Deterministic hard failures come first: those are
    arithmetic, not judgment.
    """

    needs_confirmation: tuple[str, ...] = ()
    registry_url: str | None = None
    synthetic: bool = False
    requires_clinical_confirmation: bool = True
    """Always true. A prototype reading public registry text cannot decide
    eligibility, and the field is structural so nothing can quietly drop it."""

    confirmation_reasons: tuple[str, ...] = ()


class PatientGeography(FrozenDomainModel):
    """Where the patient is and where they said they can go.

    Only what choosing a site needs. Derived from the same confirmed facts the
    deterministic screener uses, so the location a patient is shown and the
    geography they were screened on cannot disagree.
    """

    home_city: str | None = None
    reachable_countries: tuple[str, ...] = ()

    @classmethod
    def from_state(cls, state: AgentState) -> PatientGeography:
        screening = PatientScreeningProfile.from_profile(state.patient_profile)
        city: str | None = None
        for fact in state.patient_profile.active_facts():
            if fact.concept.strip().lower() in {"home:city", "home city", "city"} and fact.value:
                city = fact.value
                break
        return cls(home_city=city, reachable_countries=screening.allowed_countries)


def render_candidate(
    candidate: CandidateTrial, geography: PatientGeography | None = None
) -> PatientTrialResult | None:
    """Render one assessed candidate. ``None`` if it was never assessed."""
    assessment = candidate.semantic_assessment
    if assessment is None:
        return None

    reasons = tuple(
        evidence.explanation
        for evidence in assessment.supporting_evidence
        if evidence.outcome is CriterionOutcome.MATCH
    )[:MAX_REASONS]

    unknowns = tuple(
        evidence.missing_information or evidence.explanation
        for evidence in assessment.unknowns
        if evidence.is_material
    )[:MAX_CONFIRMATIONS]

    mismatches = tuple(
        failure.explanation for failure in assessment.hard_failures
    ) + tuple(
        evidence.explanation
        for evidence in assessment.conflicting_evidence
        if evidence.is_material
    )

    confirmation_reasons = unknowns or (
        "The study team confirms who can take part.",
    )

    return PatientTrialResult(
        nct_id=candidate.nct_id,
        title=candidate.summary.title,
        phase=_readable_phase(candidate.summary.phase.value),
        status=candidate.summary.status.value.replace("_", " ").lower(),
        nearest_location=_nearest(
            candidate.recruiting_locations,
            home_city=geography.home_city if geography else None,
            reachable_countries=geography.reachable_countries if geography else (),
        ),
        classification=assessment.classification,
        why_it_may_fit=reasons,
        why_it_may_not_fit=mismatches[:MAX_MISMATCHES],
        needs_confirmation=unknowns,
        registry_url=candidate.registry_url,
        synthetic=candidate.summary.synthetic,
        confirmation_reasons=confirmation_reasons,
    )


def render_shortlist(state: AgentState) -> tuple[PatientTrialResult, ...]:
    """The ranked shortlist, in the order the run concluded on."""
    geography = PatientGeography.from_state(state)
    results: list[PatientTrialResult] = []
    for nct_id in state.completion.ranked_trial_ids:
        candidate = state.candidates.get(nct_id)
        if candidate is None:
            continue
        rendered = render_candidate(candidate, geography)
        if rendered is not None:
            results.append(rendered)
    return tuple(results)


def render_other_reviewed(state: AgentState) -> tuple[PatientTrialResult, ...]:
    """Trials that were assessed but did not make the shortlist.

    Shown separately rather than hidden: a patient deserves to see that a trial
    was considered and why it was set aside.
    """
    shortlisted = set(state.completion.ranked_trial_ids)
    geography = PatientGeography.from_state(state)
    results: list[PatientTrialResult] = []

    for nct_id, candidate in sorted(state.candidates.items()):
        if nct_id in shortlisted or candidate.semantic_assessment is None:
            continue
        rendered = render_candidate(candidate, geography)
        if rendered is not None:
            results.append(rendered)
    return tuple(results)


def _nearest(
    locations: tuple[TrialLocation, ...],
    *,
    home_city: str | None = None,
    reachable_countries: tuple[str, ...] = (),
) -> str | None:
    """The most relevant site the patient could actually get to.

    **Not a distance calculation.** The registry does supply coordinates, but
    the patient has none -- we know a city name at best -- so "nearest" is
    honoured at the granularity we honestly have: their own city first, then
    any country they said they can travel to, then whatever is locatable.

    Ordering matters more than it sounds. The registry returns sites in its own
    order, which for large international trials is neither near nor meaningful:
    measured against the live API, 6 of the first 12 recruiting Denmark
    breast-cancer trials listed a US or Austrian site first while running one
    in the patient's own city. Showing a patient who said "Denmark only" a site
    in Arizona is worse than showing no location at all.
    """
    locatable = [location for location in locations if location.is_locatable]
    if not locatable:
        return None

    if home_city:
        target = home_city.strip().lower()
        for location in locatable:
            if location.city and location.city.strip().lower() == target:
                return location.label

    if reachable_countries:
        # Both sides folded. The screening profile already stores canonical
        # names, but a caller passing "Denmark" instead of "denmark" should not
        # silently get the wrong site back.
        allowed = {canonical_country(name) for name in reachable_countries}
        for location in locatable:
            if canonical_country(location.country) in allowed:
                return location.label

    return locatable[0].label


def _readable_phase(phase: str) -> str:
    if phase == "NA":
        return "Not applicable"
    if phase == "UNKNOWN":
        return "Not stated"
    return phase.replace("_", "/").replace("PHASE", "Phase ").replace("EARLY/", "Early ")
