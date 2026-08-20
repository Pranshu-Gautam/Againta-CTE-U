"""Turn ClinicalTrials.gov v2 JSON into typed domain models.

This module and :mod:`app.trials.client` are the only places that know the
registry's nested JSON shape. Nothing downstream indexes into
``protocolSection.eligibilityModule.minimumAge``.

The governing rule is that **a value we could not read becomes absent, never a
default**. An unparseable maximum age is ``None`` plus a recorded issue, not
999. A missing sex restriction is ``None``, not ``ALL``. Both of those
substitutions would look harmless and would quietly convert an unknown into a
pass during screening.

Normalization never raises on bad data. It degrades: it records a
:class:`NormalizationIssue`, drops the unreadable value, and keeps everything it
could read. It gives up on a record only when the record has no usable identity
or title, and then it says so.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from app.domain.common import (
    FrozenDomainModel,
    NonEmptyStr,
    new_criterion_id,
)
from app.domain.eligibility import EligibilityField, NormalizedEligibility, TrialSex
from app.domain.trial import (
    RecruitmentStatus,
    TrialLocation,
    TrialPhase,
    TrialSummary,
)
from app.trials.eligibility_parser import parse_eligibility_criteria

_NCT_PATTERN = re.compile(r"^NCT\d{8}$")

_DAYS_PER_YEAR = 365.25
_AGE_PATTERN = re.compile(
    r"^\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>year|month|week|day|hour|minute)s?\s*$",
    re.IGNORECASE,
)
_BARE_NUMBER = re.compile(r"^\s*(?P<value>\d+(?:\.\d+)?)\s*$")
_UNIT_IN_YEARS: dict[str, float] = {
    "year": 1.0,
    "month": 1.0 / 12.0,
    "week": 7.0 / _DAYS_PER_YEAR,
    "day": 1.0 / _DAYS_PER_YEAR,
    "hour": 1.0 / (_DAYS_PER_YEAR * 24),
    "minute": 1.0 / (_DAYS_PER_YEAR * 24 * 60),
}

# Registry values that mean "not stated" rather than a value we failed to read.
_NOT_STATED = {"", "n/a", "na", "none", "not specified", "not applicable"}

_PHASE_BY_KEY: dict[tuple[str, ...], TrialPhase] = {
    ("EARLY_PHASE1",): TrialPhase.EARLY_PHASE1,
    ("PHASE1",): TrialPhase.PHASE1,
    ("PHASE1", "PHASE2"): TrialPhase.PHASE1_PHASE2,
    ("PHASE2",): TrialPhase.PHASE2,
    ("PHASE2", "PHASE3"): TrialPhase.PHASE2_PHASE3,
    ("PHASE3",): TrialPhase.PHASE3,
    ("PHASE4",): TrialPhase.PHASE4,
    ("NA",): TrialPhase.NA,
}


class NormalizationIssue(FrozenDomainModel):
    """One thing the registry record got wrong, or left out unreadably.

    Carried alongside the normalized data rather than logged and forgotten:
    screening needs to know *why* a value is absent, and a reviewer needs to see
    that the system noticed.
    """

    nct_id: str | None = None
    field: NonEmptyStr
    detail: NonEmptyStr

    def __str__(self) -> str:
        return f"{self.nct_id or '<unidentified>'}: {self.field} -- {self.detail}"


class NormalizedStudy(FrozenDomainModel):
    """One registry record, typed.

    ``eligibility`` is ``None`` for a discovery result and populated for an
    inspected one. That is the search/inspection separation showing up in the
    return type rather than only in a docstring.
    """

    summary: TrialSummary
    locations: tuple[TrialLocation, ...] = ()
    eligibility: NormalizedEligibility | None = None

    @property
    def nct_id(self) -> str:
        return self.summary.nct_id

    @property
    def was_inspected(self) -> bool:
        return self.eligibility is not None


class StudyNormalization(FrozenDomainModel):
    """The outcome of reading one record: what we got, and what was wrong.

    ``study`` is ``None`` when the record could not be used at all. The issues
    say why in both cases.
    """

    study: NormalizedStudy | None = None
    issues: tuple[NormalizationIssue, ...] = ()

    @property
    def usable(self) -> bool:
        return self.study is not None


class _IssueLog:
    """Accumulates issues for one record."""

    def __init__(self, nct_id: str | None = None) -> None:
        self.nct_id = nct_id
        self.issues: list[NormalizationIssue] = []

    def add(self, field: str, detail: str) -> None:
        self.issues.append(
            NormalizationIssue(nct_id=self.nct_id, field=field, detail=detail)
        )

    def frozen(self) -> tuple[NormalizationIssue, ...]:
        return tuple(self.issues)


# --------------------------------------------------------------------------
# Scalar readers
# --------------------------------------------------------------------------


def _section(raw: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    """Walk a nested mapping, returning an empty mapping at the first miss."""
    node: Any = raw
    for key in path:
        if not isinstance(node, Mapping):
            return {}
        node = node.get(key)
    return node if isinstance(node, Mapping) else {}


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _string_list(value: Any, field: str, log: _IssueLog) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        log.add(field, f"expected a list, got {type(value).__name__}")
        return ()

    items: list[str] = []
    for entry in value:
        text = _text(entry)
        if text is None:
            log.add(field, f"ignored a non-text entry: {entry!r}")
            continue
        items.append(text)
    return tuple(items)


def parse_age_to_years(value: Any) -> tuple[float | None, str | None]:
    """Read a registry age string such as ``"18 Years"`` or ``"6 Months"``.

    Returns ``(years, problem)``. A missing or explicitly not-stated value gives
    ``(None, None)`` -- absence is not a defect. Anything present but unreadable
    gives ``(None, reason)`` so the caller can record it.
    """
    if value is None:
        return None, None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value), None
    if not isinstance(value, str):
        return None, f"expected a text age, got {type(value).__name__}"

    stripped = value.strip()
    if stripped.lower() in _NOT_STATED:
        return None, None

    match = _AGE_PATTERN.match(stripped)
    if match is not None:
        factor = _UNIT_IN_YEARS[match.group("unit").lower()]
        return float(match.group("value")) * factor, None

    bare = _BARE_NUMBER.match(stripped)
    if bare is not None:
        return float(bare.group("value")), f"no unit given in {value!r}; read as years"

    return None, f"could not read an age from {value!r}"


def _normalize_status(value: Any, log: _IssueLog) -> RecruitmentStatus:
    text = _text(value)
    if text is None:
        log.add("overallStatus", "missing recruitment status")
        return RecruitmentStatus.UNKNOWN
    try:
        return RecruitmentStatus(text.strip().upper())
    except ValueError:
        log.add("overallStatus", f"unrecognised status {text!r}")
        return RecruitmentStatus.UNKNOWN


def _normalize_phase(value: Any, log: _IssueLog) -> TrialPhase:
    if value is None:
        # Plenty of legitimate studies have no phase. Not an issue.
        return TrialPhase.UNKNOWN
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        log.add("phases", f"expected a list, got {type(value).__name__}")
        return TrialPhase.UNKNOWN

    key = tuple(sorted(str(entry).strip().upper() for entry in value if _text(entry)))
    if not key:
        return TrialPhase.UNKNOWN

    phase = _PHASE_BY_KEY.get(key)
    if phase is None:
        log.add("phases", f"unrecognised phase combination {list(key)}")
        return TrialPhase.UNKNOWN
    return phase


def _normalize_sex(
    value: Any, log: _IssueLog, unreadable: list[EligibilityField]
) -> TrialSex | None:
    text = _text(value)
    if text is None:
        # Absent, so unknown. Deliberately not ALL -- see NormalizedEligibility.
        return None
    try:
        return TrialSex(text.strip().upper())
    except ValueError:
        log.add("eligibilityModule.sex", f"unrecognised sex {text!r}")
        unreadable.append(EligibilityField.SEX)
        return None


def _normalize_healthy_volunteers(
    value: Any, log: _IssueLog, unreadable: list[EligibilityField]
) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = _text(value)
    if text is not None and text.lower() in {"true", "yes", "y"}:
        return True
    if text is not None and text.lower() in {"false", "no", "n"}:
        return False
    log.add("eligibilityModule.healthyVolunteers", f"unreadable value {value!r}")
    unreadable.append(EligibilityField.HEALTHY_VOLUNTEERS)
    return None


def _normalize_location(raw: Any, log: _IssueLog) -> TrialLocation | None:
    if not isinstance(raw, Mapping):
        log.add("locations", f"ignored a non-object entry: {type(raw).__name__}")
        return None

    status: RecruitmentStatus | None = None
    status_text = _text(raw.get("status"))
    if status_text is not None:
        try:
            status = RecruitmentStatus(status_text.strip().upper())
        except ValueError:
            log.add("locations[].status", f"unrecognised status {status_text!r}")

    latitude: float | None = None
    longitude: float | None = None
    geo = raw.get("geoPoint")
    if isinstance(geo, Mapping):
        lat, lon = geo.get("lat"), geo.get("lon")
        if isinstance(lat, int | float) and isinstance(lon, int | float):
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                latitude, longitude = float(lat), float(lon)
            else:
                log.add("locations[].geoPoint", f"coordinates out of range: {lat}, {lon}")
        elif lat is not None or lon is not None:
            log.add("locations[].geoPoint", f"unreadable coordinates: {lat!r}, {lon!r}")

    return TrialLocation(
        facility=_text(raw.get("facility")),
        city=_text(raw.get("city")),
        region=_text(raw.get("state")),
        country=_text(raw.get("country")),
        status=status,
        latitude=latitude,
        longitude=longitude,
    )


def _normalize_locations(value: Any, log: _IssueLog) -> tuple[TrialLocation, ...]:
    """Every site the registry lists, with its status exactly as given.

    No filtering happens here. Deciding which sites count as reachable is a
    screening question, and guessing that an unstated site status means "not
    recruiting" would silently hide options from the patient.
    """
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        log.add("locations", f"expected a list, got {type(value).__name__}")
        return ()

    locations = [_normalize_location(entry, log) for entry in value]
    return tuple(location for location in locations if location is not None)


# --------------------------------------------------------------------------
# Study normalization
# --------------------------------------------------------------------------


def normalize_study(
    raw: Mapping[str, Any],
    *,
    include_eligibility: bool,
    criterion_id_factory: Callable[[], str] = new_criterion_id,
) -> StudyNormalization:
    """Read one registry study record.

    ``include_eligibility`` distinguishes a discovery result from an inspected
    one. Discovery deliberately does not request or build the eligibility
    section, so a summary cannot accidentally carry inspection-weight data.
    """
    protocol = _section(raw, "protocolSection")
    identification = _section(protocol, "identificationModule")

    nct_id = _text(identification.get("nctId"))
    log = _IssueLog(nct_id)

    if nct_id is None or not _NCT_PATTERN.match(nct_id):
        log.nct_id = None
        log.add(
            "identificationModule.nctId",
            f"unusable registry identifier {identification.get('nctId')!r}; record skipped",
        )
        return StudyNormalization(study=None, issues=log.frozen())

    title = _text(identification.get("briefTitle"))
    if title is None:
        log.add(
            "identificationModule.briefTitle",
            "missing title; record skipped rather than shown to a patient unnamed",
        )
        return StudyNormalization(study=None, issues=log.frozen())

    status_module = _section(protocol, "statusModule")
    design = _section(protocol, "designModule")
    conditions_module = _section(protocol, "conditionsModule")
    description = _section(protocol, "descriptionModule")
    contacts = _section(protocol, "contactsLocationsModule")

    summary = TrialSummary(
        nct_id=nct_id,
        title=title,
        status=_normalize_status(status_module.get("overallStatus"), log),
        phase=_normalize_phase(design.get("phases"), log),
        conditions=_string_list(conditions_module.get("conditions"), "conditions", log),
        brief_summary=_text(description.get("briefSummary")),
    )

    locations = _normalize_locations(contacts.get("locations"), log)

    eligibility: NormalizedEligibility | None = None
    if include_eligibility:
        eligibility = _normalize_eligibility(
            _section(protocol, "eligibilityModule"),
            log,
            criterion_id_factory=criterion_id_factory,
        )

    return StudyNormalization(
        study=NormalizedStudy(summary=summary, locations=locations, eligibility=eligibility),
        issues=log.frozen(),
    )


def _normalize_eligibility(
    module: Mapping[str, Any],
    log: _IssueLog,
    *,
    criterion_id_factory: Callable[[], str],
) -> NormalizedEligibility:
    unreadable: list[EligibilityField] = []

    minimum, minimum_problem = parse_age_to_years(module.get("minimumAge"))
    if minimum_problem is not None:
        log.add("eligibilityModule.minimumAge", minimum_problem)
        if minimum is None:
            unreadable.append(EligibilityField.MINIMUM_AGE)

    maximum, maximum_problem = parse_age_to_years(module.get("maximumAge"))
    if maximum_problem is not None:
        log.add("eligibilityModule.maximumAge", maximum_problem)
        if maximum is None:
            unreadable.append(EligibilityField.MAXIMUM_AGE)

    if minimum is not None and maximum is not None and minimum > maximum:
        # The registry contradicts itself. Keeping either bound would mean
        # picking which contradiction to trust, so both are dropped and the
        # check becomes UNKNOWN downstream.
        log.add(
            "eligibilityModule",
            f"minimum age {minimum} exceeds maximum {maximum}; both bounds dropped",
        )
        minimum = maximum = None
        # Dropped because they contradict each other, not because they were
        # absent. Screening must read that as UNKNOWN, never as "no bound".
        unreadable.extend((EligibilityField.MINIMUM_AGE, EligibilityField.MAXIMUM_AGE))

    raw_criteria = module.get("eligibilityCriteria")
    criteria_text = raw_criteria if isinstance(raw_criteria, str) else ""
    if raw_criteria is not None and not isinstance(raw_criteria, str):
        log.add(
            "eligibilityModule.eligibilityCriteria",
            f"expected text, got {type(raw_criteria).__name__}",
        )

    criteria = parse_eligibility_criteria(criteria_text, id_factory=criterion_id_factory)
    if criteria_text.strip() and not criteria:
        log.add("eligibilityModule.eligibilityCriteria", "text present but no criteria parsed")

    return NormalizedEligibility(
        minimum_age_years=minimum,
        maximum_age_years=maximum,
        sex=_normalize_sex(module.get("sex"), log, unreadable),
        healthy_volunteers=_normalize_healthy_volunteers(
            module.get("healthyVolunteers"), log, unreadable
        ),
        criteria=criteria,
        original_text=criteria_text,
        unreadable_fields=tuple(unreadable),
    )
