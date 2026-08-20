"""Canonical patient-fact concept names.

``PatientFact.concept`` is an open string, because the vocabulary of things a
patient can tell us is open-ended and a closed enum would force the reconciler
to discard what it cannot name.

But the handful of concepts that *deterministic* code reads are not open-ended.
If the reconciler writes ``patient_age`` and the screener looks for ``age``, no
error is raised anywhere -- the fact simply never matches, screening silently
returns UNKNOWN, and nothing points at the cause. These constants exist so both
sides import the same string.

Anything not listed here is free-form and belongs to semantic reasoning:
biomarkers, stage, treatment history, performance status. Deterministic code
must not read those.
"""

from __future__ import annotations

from typing import Final

AGE: Final = "age"
"""Years. ``normalized_value`` should be a number."""

SEX: Final = "sex"
"""Registry-comparable sex. ``normalized_value`` should be ``female``/``male``."""

CONDITION: Final = "condition"
"""The diagnosis being searched on. Presence signals a non-healthy-volunteer."""

TRAVEL_COUNTRIES: Final = "travel:countries"
"""Countries the patient can reach, one fact per country.

``normalized_value`` should be a country name as the registry writes it
("Denmark"), matched case-insensitively.
"""

HOME_CITY: Final = "home:city"
HOME_COUNTRY: Final = "home:country"

SCREENING_CONCEPTS: Final = frozenset(
    {AGE, SEX, CONDITION, TRAVEL_COUNTRIES, HOME_CITY, HOME_COUNTRY}
)
"""Every concept deterministic screening reads.

Phase 4's reconciler must emit these exact names for screening to see the
facts. A test asserts the screener reads nothing outside this set.
"""
