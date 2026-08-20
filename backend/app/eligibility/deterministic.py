"""Deterministic screening: the checks that arithmetic can settle.

This module owns everything verifiable from structured data -- age bounds, sex,
healthy-volunteer policy, recruitment status, and travel admissibility. It reads
no free text. Stage, biomarkers and treatment history are semantic questions and
belong to the evaluator in Phase 5.

Four rules shape every check here:

**Unknown never becomes pass.** A check that cannot be decided returns
``UNKNOWN``, which is distinct from ``PASS``, from ``FAIL``, and from
``NOT_APPLICABLE`` ("the trial imposes no such restriction"). The dangerous
mistake in this file would be a missing value quietly reading as satisfied.

**A hard FAIL is final.** Any ``FAIL`` makes the whole screening ``FAIL``, which
sets ``requires_semantic_evaluation`` to false. That is the bypass signal: the
candidate is settled, and the expensive model call never happens.

**Unconfirmed patient facts do not cause rejections.** A patient who says "I
think I'm about 60" has told us something worth acting on, but not something
worth rejecting a trial over. Facts marked ``requires_confirmation`` are left
out of the screening projection entirely, so the check returns ``UNKNOWN`` and
the agent can ask.

**Geography is not a clinical judgement.** It can eliminate a trial, but it says
nothing about the patient, and the result keeps it separable so the interface
never phrases a travel problem as a medical one.
"""

from __future__ import annotations

from enum import StrEnum

from app.domain import concepts
from app.domain.common import FrozenDomainModel
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintResult,
    ConstraintType,
    DeterministicScreeningResult,
    EligibilityField,
    GeographyMatch,
    NormalizedEligibility,
    TrialSex,
)
from app.domain.patient import PatientFact, PatientProfile
from app.domain.trial import RecruitmentStatus, TrialLocation
from app.trials.normalizer import NormalizedStudy

REGISTRY_SOURCE = "registry:eligibility"
REGISTRY_STATUS_SOURCE = "registry:overall_status"
REGISTRY_LOCATIONS_SOURCE = "registry:locations"


class PatientSex(StrEnum):
    """Sex as recorded for the patient, in registry-comparable terms.

    Only the two values the registry can be compared against. Anything the
    patient reports that does not map cleanly leaves this unset, which yields
    ``UNKNOWN`` rather than a rejection -- the study team resolves it, not us.
    """

    FEMALE = "FEMALE"
    MALE = "MALE"


_SEX_WORDS: dict[str, PatientSex] = {
    "female": PatientSex.FEMALE,
    "f": PatientSex.FEMALE,
    "woman": PatientSex.FEMALE,
    "male": PatientSex.MALE,
    "m": PatientSex.MALE,
    "man": PatientSex.MALE,
}

# Country names the registry and a patient may spell differently. A small,
# explicit table -- deterministic, not inference. Without it, a patient who
# writes "USA" against sites recorded as "United States" would be told no trial
# is reachable, which is a far worse error than leaving one unmatched.
_COUNTRY_ALIASES: dict[str, str] = {
    "usa": "united states",
    "us": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "america": "united states",
    "united states of america": "united states",
    "uk": "united kingdom",
    "u.k.": "united kingdom",
    "great britain": "united kingdom",
    "britain": "united kingdom",
    "england": "united kingdom",
    "scotland": "united kingdom",
    "wales": "united kingdom",
    "holland": "netherlands",
    "deutschland": "germany",
    "danmark": "denmark",
}


def canonical_country(name: str | None) -> str | None:
    """Fold a country name to a comparable form."""
    if name is None:
        return None
    folded = " ".join(name.strip().lower().split())
    if folded.startswith("the "):
        folded = folded[4:]
    if not folded:
        return None
    return _COUNTRY_ALIASES.get(folded, folded)


# --------------------------------------------------------------------------
# Patient projection
# --------------------------------------------------------------------------


class PatientScreeningProfile(FrozenDomainModel):
    """The slice of patient state deterministic screening needs.

    A projection rather than the whole profile: this code has no business
    seeing biomarkers or treatment history, and building the narrow view makes
    what it does read obvious.
    """

    age_years: float | None = None
    age_fact_ids: tuple[str, ...] = ()
    sex: PatientSex | None = None
    sex_fact_ids: tuple[str, ...] = ()
    allowed_countries: tuple[str, ...] = ()
    """Canonicalised country names the patient can travel to."""

    travel_fact_ids: tuple[str, ...] = ()
    has_diagnosed_condition: bool | None = None
    condition_fact_ids: tuple[str, ...] = ()
    unconfirmed_concepts: tuple[str, ...] = ()
    """Concepts the patient mentioned but has not confirmed.

    Held back from screening deliberately, and named here so an UNKNOWN can
    explain itself: "you mentioned this but were not certain" is a different
    message from "you have not told us".
    """

    @classmethod
    def from_profile(cls, profile: PatientProfile) -> PatientScreeningProfile:
        """Project a patient profile, using only confirmed active facts.

        Superseded and conflicting facts are excluded because they are not
        current. Facts requiring confirmation are excluded because a hard
        rejection should never rest on something the patient was unsure of.
        """
        usable: dict[str, list[PatientFact]] = {}
        unconfirmed: list[str] = []

        for fact in profile.active_facts():
            if fact.concept not in concepts.SCREENING_CONCEPTS:
                continue
            if fact.requires_confirmation:
                if fact.concept not in unconfirmed:
                    unconfirmed.append(fact.concept)
                continue
            usable.setdefault(fact.concept, []).append(fact)

        age_fact = _most_recent(usable.get(concepts.AGE, []))
        age_years = _as_number(age_fact)
        sex_fact = _most_recent(usable.get(concepts.SEX, []))
        sex = _as_sex(sex_fact)
        travel_facts = usable.get(concepts.TRAVEL_COUNTRIES, [])
        condition_facts = usable.get(concepts.CONDITION, [])

        countries = []
        for fact in travel_facts:
            country = canonical_country(_as_text(fact))
            if country is not None and country not in countries:
                countries.append(country)

        return cls(
            age_years=age_years,
            age_fact_ids=(age_fact.id,) if age_fact and age_years is not None else (),
            sex=sex,
            sex_fact_ids=(sex_fact.id,) if sex_fact and sex is not None else (),
            allowed_countries=tuple(countries),
            travel_fact_ids=tuple(fact.id for fact in travel_facts),
            has_diagnosed_condition=True if condition_facts else None,
            condition_fact_ids=tuple(fact.id for fact in condition_facts),
            unconfirmed_concepts=tuple(unconfirmed),
        )

    def was_left_unconfirmed(self, concept: str) -> bool:
        return concept in self.unconfirmed_concepts


def _most_recent(facts: list[PatientFact]) -> PatientFact | None:
    if not facts:
        return None
    return max(facts, key=lambda fact: fact.created_at_step)


def _as_text(fact: PatientFact | None) -> str | None:
    if fact is None:
        return None
    if isinstance(fact.normalized_value, str) and fact.normalized_value.strip():
        return fact.normalized_value
    return fact.value


def _as_number(fact: PatientFact | None) -> float | None:
    if fact is None:
        return None
    value = fact.normalized_value
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(str(fact.value).strip())
    except (TypeError, ValueError):
        return None


def _as_sex(fact: PatientFact | None) -> PatientSex | None:
    text = _as_text(fact)
    if text is None:
        return None
    return _SEX_WORDS.get(text.strip().lower())


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------


def _unknown(
    constraint: ConstraintType,
    *,
    requirement: str | None,
    source: str,
    explanation: str,
) -> ConstraintResult:
    """An undecidable check.

    ``patient_value`` stays unset: a check that claims to know the patient's
    value while returning UNKNOWN is contradicting itself, and the model
    rejects it.
    """
    return ConstraintResult(
        type=constraint,
        patient_value=None,
        trial_requirement=requirement,
        result=ConstraintOutcome.UNKNOWN,
        evidence_source=source,
        explanation=explanation,
    )


def _age_requirement(eligibility: NormalizedEligibility) -> str:
    low, high = eligibility.minimum_age_years, eligibility.maximum_age_years
    if low is not None and high is not None:
        return f"{_years(low)}-{_years(high)} years"
    if low is not None:
        return f"{_years(low)} years and older"
    if high is not None:
        return f"up to {_years(high)} years"
    return "no age limits stated"


def _years(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def check_age(
    patient: PatientScreeningProfile, eligibility: NormalizedEligibility
) -> ConstraintResult:
    requirement = _age_requirement(eligibility)
    bounds_unreadable = eligibility.is_unreadable(
        EligibilityField.MINIMUM_AGE
    ) or eligibility.is_unreadable(EligibilityField.MAXIMUM_AGE)

    if bounds_unreadable:
        # The registry stated a bound we could not read. Treating that as "no
        # bound" is exactly how an unknown turns into a pass.
        return _unknown(
            ConstraintType.AGE,
            requirement=requirement,
            source=REGISTRY_SOURCE,
            explanation="The trial states an age limit that could not be read from the registry.",
        )

    if eligibility.minimum_age_years is None and eligibility.maximum_age_years is None:
        return ConstraintResult(
            type=ConstraintType.AGE,
            patient_value=_years(patient.age_years) if patient.age_years is not None else None,
            trial_requirement=requirement,
            result=ConstraintOutcome.NOT_APPLICABLE,
            evidence_source=REGISTRY_SOURCE,
            patient_fact_ids=patient.age_fact_ids,
            explanation="This trial does not restrict age.",
        )

    if patient.age_years is None:
        reason = (
            "Your age has not been confirmed yet."
            if patient.was_left_unconfirmed(concepts.AGE)
            else "Your age is not known yet."
        )
        return _unknown(
            ConstraintType.AGE,
            requirement=requirement,
            source=REGISTRY_SOURCE,
            explanation=f"{reason} This trial asks for {requirement}.",
        )

    age = patient.age_years
    below = eligibility.minimum_age_years is not None and age < eligibility.minimum_age_years
    above = eligibility.maximum_age_years is not None and age > eligibility.maximum_age_years

    if below or above:
        side = "below the minimum" if below else "above the maximum"
        return ConstraintResult(
            type=ConstraintType.AGE,
            patient_value=_years(age),
            trial_requirement=requirement,
            result=ConstraintOutcome.FAIL,
            evidence_source=REGISTRY_SOURCE,
            patient_fact_ids=patient.age_fact_ids,
            explanation=f"Age {_years(age)} is {side} for this trial ({requirement}).",
        )

    return ConstraintResult(
        type=ConstraintType.AGE,
        patient_value=_years(age),
        trial_requirement=requirement,
        result=ConstraintOutcome.PASS,
        evidence_source=REGISTRY_SOURCE,
        patient_fact_ids=patient.age_fact_ids,
        explanation=f"Age {_years(age)} is within the trial's range ({requirement}).",
    )


def check_sex(
    patient: PatientScreeningProfile, eligibility: NormalizedEligibility
) -> ConstraintResult:
    trial_sex = eligibility.sex

    if trial_sex is None:
        detail = (
            "could not be read from the registry"
            if eligibility.is_unreadable(EligibilityField.SEX)
            else "is not stated in the registry"
        )
        return _unknown(
            ConstraintType.SEX,
            requirement=None,
            source=REGISTRY_SOURCE,
            # Not defaulted to "all sexes": that would pass every patient.
            explanation=f"The trial's sex eligibility {detail}.",
        )

    if trial_sex is TrialSex.ALL:
        return ConstraintResult(
            type=ConstraintType.SEX,
            patient_value=patient.sex.value.lower() if patient.sex else None,
            trial_requirement="all sexes",
            result=ConstraintOutcome.NOT_APPLICABLE,
            evidence_source=REGISTRY_SOURCE,
            patient_fact_ids=patient.sex_fact_ids,
            explanation="This trial is open to all sexes.",
        )

    requirement = f"{trial_sex.value.lower()} participants only"

    if patient.sex is None:
        reason = (
            "Your sex has not been confirmed yet."
            if patient.was_left_unconfirmed(concepts.SEX)
            else "Your sex is not known yet."
        )
        return _unknown(
            ConstraintType.SEX,
            requirement=requirement,
            source=REGISTRY_SOURCE,
            explanation=f"{reason} This trial enrols {requirement}.",
        )

    if patient.sex.value == trial_sex.value:
        return ConstraintResult(
            type=ConstraintType.SEX,
            patient_value=patient.sex.value.lower(),
            trial_requirement=requirement,
            result=ConstraintOutcome.PASS,
            evidence_source=REGISTRY_SOURCE,
            patient_fact_ids=patient.sex_fact_ids,
            explanation=f"This trial enrols {requirement}.",
        )

    return ConstraintResult(
        type=ConstraintType.SEX,
        patient_value=patient.sex.value.lower(),
        trial_requirement=requirement,
        result=ConstraintOutcome.FAIL,
        evidence_source=REGISTRY_SOURCE,
        patient_fact_ids=patient.sex_fact_ids,
        explanation=f"This trial enrols {requirement}.",
    )


def check_healthy_volunteers(
    patient: PatientScreeningProfile, eligibility: NormalizedEligibility
) -> ConstraintResult:
    """Compare the trial's healthy-volunteer policy with the patient's situation.

    The registry field says whether a study accepts healthy volunteers. It does
    not say whether such a study *also* accepts people with the condition, so
    ``true`` is genuinely undecidable here rather than a pass.
    """
    accepts_healthy = eligibility.healthy_volunteers

    if accepts_healthy is None:
        detail = (
            "could not be read from the registry"
            if eligibility.is_unreadable(EligibilityField.HEALTHY_VOLUNTEERS)
            else "is not stated in the registry"
        )
        return _unknown(
            ConstraintType.HEALTHY_VOLUNTEERS,
            requirement=None,
            source=REGISTRY_SOURCE,
            explanation=f"Whether this trial accepts healthy volunteers {detail}.",
        )

    requirement = (
        "accepts healthy volunteers" if accepts_healthy else "participants with the condition only"
    )

    if patient.has_diagnosed_condition is None:
        return _unknown(
            ConstraintType.HEALTHY_VOLUNTEERS,
            requirement=requirement,
            source=REGISTRY_SOURCE,
            explanation=f"Your diagnosis is not recorded yet. This trial {requirement}.",
        )

    if patient.has_diagnosed_condition:
        if not accepts_healthy:
            return ConstraintResult(
                type=ConstraintType.HEALTHY_VOLUNTEERS,
                patient_value="diagnosed with the condition",
                trial_requirement=requirement,
                result=ConstraintOutcome.PASS,
                evidence_source=REGISTRY_SOURCE,
                patient_fact_ids=patient.condition_fact_ids,
                explanation="This trial enrols people who have the condition.",
            )
        return _unknown(
            ConstraintType.HEALTHY_VOLUNTEERS,
            requirement=requirement,
            source=REGISTRY_SOURCE,
            explanation=(
                "This trial accepts healthy volunteers. The registry does not say whether "
                "it also enrols people who already have the condition."
            ),
        )

    # A healthy volunteer facing a trial that takes only affected participants.
    if accepts_healthy:
        return ConstraintResult(
            type=ConstraintType.HEALTHY_VOLUNTEERS,
            patient_value="healthy volunteer",
            trial_requirement=requirement,
            result=ConstraintOutcome.PASS,
            evidence_source=REGISTRY_SOURCE,
            patient_fact_ids=patient.condition_fact_ids,
            explanation="This trial accepts healthy volunteers.",
        )

    return ConstraintResult(
        type=ConstraintType.HEALTHY_VOLUNTEERS,
        patient_value="healthy volunteer",
        trial_requirement=requirement,
        result=ConstraintOutcome.FAIL,
        evidence_source=REGISTRY_SOURCE,
        patient_fact_ids=patient.condition_fact_ids,
        explanation="This trial enrols only people who already have the condition.",
    )


def check_recruitment_status(status: RecruitmentStatus) -> ConstraintResult:
    """Enforce the recruiting-only rule at screening time.

    Discovery filters on status, but a trial can stop recruiting between being
    found and being inspected. The adapter reports the true current status
    rather than hiding the change, and this is where that change is acted on.
    """
    if status is RecruitmentStatus.RECRUITING:
        return ConstraintResult(
            type=ConstraintType.RECRUITMENT_STATUS,
            patient_value=None,
            trial_requirement="recruiting",
            result=ConstraintOutcome.PASS,
            evidence_source=REGISTRY_STATUS_SOURCE,
            explanation="This trial is currently recruiting.",
        )

    if status is RecruitmentStatus.UNKNOWN:
        return _unknown(
            ConstraintType.RECRUITMENT_STATUS,
            requirement="recruiting",
            source=REGISTRY_STATUS_SOURCE,
            explanation="The registry does not give a usable recruitment status for this trial.",
        )

    readable = status.value.replace("_", " ").lower()
    return ConstraintResult(
        type=ConstraintType.RECRUITMENT_STATUS,
        patient_value=None,
        trial_requirement="recruiting",
        result=ConstraintOutcome.FAIL,
        evidence_source=REGISTRY_STATUS_SOURCE,
        explanation=f"This trial is {readable}, so it is not accepting new participants.",
    )


def check_geography(
    patient: PatientScreeningProfile, locations: tuple[TrialLocation, ...]
) -> tuple[ConstraintResult, GeographyMatch]:
    """Decide whether the patient could reach a study site.

    Conservative throughout. A FAIL requires that every site has a country we
    could read and none of them is reachable; a single site of unknown country
    makes the answer UNKNOWN, because it might be the one that works.
    """
    if not patient.allowed_countries:
        reason = (
            "Where you can travel has not been confirmed yet."
            if patient.was_left_unconfirmed(concepts.TRAVEL_COUNTRIES)
            else "Where you can travel is not known yet."
        )
        return (
            _unknown(
                ConstraintType.GEOGRAPHY,
                requirement=_locations_summary(locations),
                source=REGISTRY_LOCATIONS_SOURCE,
                explanation=reason,
            ),
            GeographyMatch(outcome=ConstraintOutcome.UNKNOWN, explanation=reason),
        )

    if not locations:
        explanation = "The registry lists no study locations for this trial."
        return (
            _unknown(
                ConstraintType.GEOGRAPHY,
                requirement=None,
                source=REGISTRY_LOCATIONS_SOURCE,
                explanation=explanation,
            ),
            GeographyMatch(outcome=ConstraintOutcome.UNKNOWN, explanation=explanation),
        )

    allowed = set(patient.allowed_countries)
    reachable: TrialLocation | None = None
    unplaceable = 0

    for location in locations:
        country = canonical_country(location.country)
        if country is None:
            unplaceable += 1
            continue
        if country in allowed and reachable is None:
            reachable = location

    if reachable is not None:
        explanation = f"This trial has a study site in {reachable.label}."
        return (
            ConstraintResult(
                type=ConstraintType.GEOGRAPHY,
                patient_value=", ".join(sorted(allowed)),
                trial_requirement=_locations_summary(locations),
                result=ConstraintOutcome.PASS,
                evidence_source=REGISTRY_LOCATIONS_SOURCE,
                patient_fact_ids=patient.travel_fact_ids,
                explanation=explanation,
            ),
            GeographyMatch(
                outcome=ConstraintOutcome.PASS,
                nearest_city=reachable.city,
                nearest_country=reachable.country,
                explanation=explanation,
            ),
        )

    if unplaceable:
        explanation = (
            f"{unplaceable} of this trial's sites have no country recorded, "
            "so whether you could reach one cannot be determined."
        )
        return (
            _unknown(
                ConstraintType.GEOGRAPHY,
                requirement=_locations_summary(locations),
                source=REGISTRY_LOCATIONS_SOURCE,
                explanation=explanation,
            ),
            GeographyMatch(outcome=ConstraintOutcome.UNKNOWN, explanation=explanation),
        )

    countries = _country_list(locations)
    explanation = f"This trial recruits in {countries}, outside where you can travel."
    return (
        ConstraintResult(
            type=ConstraintType.GEOGRAPHY,
            patient_value=", ".join(sorted(allowed)),
            trial_requirement=_locations_summary(locations),
            result=ConstraintOutcome.FAIL,
            evidence_source=REGISTRY_LOCATIONS_SOURCE,
            patient_fact_ids=patient.travel_fact_ids,
            explanation=explanation,
        ),
        GeographyMatch(
            outcome=ConstraintOutcome.FAIL,
            nearest_country=locations[0].country,
            explanation=explanation,
        ),
    )


def _country_list(locations: tuple[TrialLocation, ...]) -> str:
    names: list[str] = []
    for location in locations:
        if location.country and location.country not in names:
            names.append(location.country)
    return ", ".join(names) if names else "locations with no country recorded"


def _locations_summary(locations: tuple[TrialLocation, ...]) -> str | None:
    if not locations:
        return None
    return f"sites in {_country_list(locations)}"


# --------------------------------------------------------------------------
# Screening
# --------------------------------------------------------------------------


def screen_candidate(
    patient: PatientScreeningProfile,
    study: NormalizedStudy,
    *,
    step: int,
) -> DeterministicScreeningResult:
    """Run every check the available data supports.

    Recruitment status and geography need only a discovery summary. The
    clinical checks need an inspected record, and when ``study.eligibility`` is
    absent they are **not emitted at all** -- reporting them as UNKNOWN would
    claim we tried and failed, when we simply have not looked yet.
    ``screened_constraint_types`` on the result shows the coverage.
    """
    checks: list[ConstraintResult] = [check_recruitment_status(study.summary.status)]

    geography_check, geography = check_geography(patient, study.locations)
    checks.append(geography_check)

    if study.eligibility is not None:
        checks.extend(
            (
                check_age(patient, study.eligibility),
                check_sex(patient, study.eligibility),
                check_healthy_volunteers(patient, study.eligibility),
            )
        )

    return DeterministicScreeningResult(
        checks=tuple(checks), geography=geography, screened_at_step=step
    )
