"""Shared value types for the CTE domain.

Identifier types are constrained strings with a prefix, so passing a trial ID
where a fact ID belongs fails at validation rather than three layers later.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, StringConstraints

# --------------------------------------------------------------------------
# Base models
# --------------------------------------------------------------------------


class DomainModel(BaseModel):
    """Base for mutable domain aggregates.

    ``extra="forbid"`` means an unexpected key is an error, not a silent
    passenger. ``validate_assignment`` keeps invariants true after mutation,
    not merely at construction.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class FrozenDomainModel(DomainModel):
    """Base for immutable records: facts, evidence, criteria, screening results.

    Evidence that can be edited in place is not evidence. Changing one of these
    means constructing a new, fully validated instance.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


def strip_computed_fields(data: Any, *names: str) -> Any:
    """Drop derived keys from input so a serialised model can be re-validated.

    ``computed_field`` values appear in ``model_dump()`` but are not accepted as
    input, which under ``extra="forbid"`` means a model cannot parse its own
    output -- and run snapshots depend on exactly that round trip.

    Dropping rather than accepting is the point: a supplied value is discarded
    and the field is recomputed, so no caller can make a derived field disagree
    with the data it is derived from.
    """
    if isinstance(data, dict) and any(name in data for name in names):
        return {key: value for key, value in data.items() if key not in names}
    return data


# --------------------------------------------------------------------------
# Scalars
# --------------------------------------------------------------------------

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
"""A string that carries meaning. Whitespace-only is rejected."""

NctId = Annotated[str, StringConstraints(pattern=r"^NCT\d{8}$")]
"""ClinicalTrials.gov registry identifier, e.g. ``NCT01234567``."""

FactId = Annotated[str, StringConstraints(pattern=r"^fact_[a-z0-9]{12}$")]
ConflictId = Annotated[str, StringConstraints(pattern=r"^conflict_[a-z0-9]{12}$")]
GapId = Annotated[str, StringConstraints(pattern=r"^gap_[a-z0-9]{12}$")]
CriterionId = Annotated[str, StringConstraints(pattern=r"^criterion_[a-z0-9]{12}$")]
SearchId = Annotated[str, StringConstraints(pattern=r"^search_[a-z0-9]{12}$")]
TurnId = Annotated[str, StringConstraints(pattern=r"^turn_[a-z0-9]{12}$")]
SessionId = Annotated[str, StringConstraints(pattern=r"^session_[a-z0-9]{12}$")]

StepIndex = Annotated[int, "zero-based orchestrator control-cycle index"]


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def new_fact_id() -> str:
    return _new_id("fact")


def new_conflict_id() -> str:
    return _new_id("conflict")


def new_gap_id() -> str:
    return _new_id("gap")


def new_criterion_id() -> str:
    return _new_id("criterion")


def new_search_id() -> str:
    return _new_id("search")


def new_turn_id() -> str:
    return _new_id("turn")


def new_session_id() -> str:
    return _new_id("session")


# --------------------------------------------------------------------------
# Coarse scales
# --------------------------------------------------------------------------


class ConfidenceLevel(StrEnum):
    """Coarse, honest confidence. Deliberately not a probability.

    A model that reports 0.73 confidence in a medical judgement is inventing
    precision it does not have, and a patient-facing UI would be tempted to
    display it.
    """

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Impact(StrEnum):
    """How much resolving something would change the outcome."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ResolutionStatus(StrEnum):
    """Lifecycle shared by knowledge gaps and fact conflicts."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
