"""Deciding when a semantic assessment has gone stale.

Semantic evaluation is the expensive step, so re-running it after every patient
message would be both slow and wasteful. Re-using a conclusion that no longer
holds would be worse. These helpers separate the two cases.

The coarse signal is the profile version: any change bumps it, and any
assessment evaluated against an older version *might* be out of date. The fine
signal is the dependency set: an assessment cites the patient fact IDs it
actually used, so a change that touched none of them cannot have invalidated it.

A correction to the patient's HER2 status invalidates every assessment that read
HER2. It does not invalidate an assessment that only ever looked at their age.

These are pure predicates. Acting on them -- deciding what to re-evaluate, and
when -- belongs to the orchestrator.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from app.domain.common import FrozenDomainModel
from app.domain.eligibility import EligibilityAssessment


class StaleReason(StrEnum):
    """Why an assessment can no longer be trusted as it stands."""

    CURRENT = "CURRENT"
    """Still valid. Either nothing changed, or nothing it depended on did."""

    DEPENDENT_FACT_CHANGED = "DEPENDENT_FACT_CHANGED"
    """A fact this conclusion cited was corrected, superseded, or disputed."""

    EVALUATOR_CHANGED = "EVALUATOR_CHANGED"
    """A different evaluator configuration produced it; results are not comparable."""

    OPEN_UNKNOWN_MAY_BE_ANSWERED = "OPEN_UNKNOWN_MAY_BE_ANSWERED"
    """New facts arrived and this conclusion still has a material unknown.

    The subtle case, and the one that was wrong first time round. An UNKNOWN
    criterion cites *no* patient fact -- there was none to cite, which is
    exactly why it is unknown. So it depends on the **absence** of a fact, and
    a check that only looks at cited ids can never see it become answerable.

    Live consequence: the agent asked whether the patient had taken an
    aromatase inhibitor, she answered that she had not, and the trial card went
    on listing it under "what still needs confirming". The system asked a
    question and then ignored the answer.
    """

    UNVERIFIABLE = "UNVERIFIABLE"
    """The profile moved on and we cannot tell what it depended on.

    Only arises when an assessment cites no facts at all. Treated as stale
    because the safe default when dependencies are unknown is to re-check.
    """


class StalenessVerdict(FrozenDomainModel):
    reason: StaleReason
    detail: str = ""

    @property
    def is_stale(self) -> bool:
        return self.reason is not StaleReason.CURRENT


def assess_staleness(
    assessment: EligibilityAssessment,
    *,
    profile_version: int,
    changed_fact_ids: Iterable[str] = (),
    open_question_answered: bool = False,
    evaluator_version: str | None = None,
) -> StalenessVerdict:
    """Decide whether one assessment still stands.

    ``changed_fact_ids`` is what makes selective re-evaluation possible. When
    the caller can say which facts moved, an assessment that cited none of them
    survives a version bump untouched.

    ``open_question_answered`` covers the opposite direction. An UNKNOWN
    criterion cites no fact, so it depends on the *absence* of one and no id
    comparison can ever see it become answerable. The caller sets this when the
    patient has just answered a question raised for this trial --
    :attr:`StaleReason.OPEN_UNKNOWN_MAY_BE_ANSWERED`.
    """
    if evaluator_version is not None and (
        assessment.evaluator_model_config_version != evaluator_version
    ):
        return StalenessVerdict(
            reason=StaleReason.EVALUATOR_CHANGED,
            detail=(
                f"evaluated by {assessment.evaluator_model_config_version}, "
                f"now running {evaluator_version}"
            ),
        )

    if assessment.evaluated_against_profile_version == profile_version:
        return StalenessVerdict(reason=StaleReason.CURRENT)

    # Only material unknowns, so an incidental one does not buy a model call.
    # A minor unknown that is now answerable simply stays listed until
    # something else prompts a re-check.
    if open_question_answered and assessment.material_unknowns:
        concepts = [
            evidence.missing_information or evidence.criterion_id or "an open criterion"
            for evidence in assessment.material_unknowns[:2]
        ]
        return StalenessVerdict(
            reason=StaleReason.OPEN_UNKNOWN_MAY_BE_ANSWERED,
            detail="; ".join(concepts),
        )

    changed = frozenset(changed_fact_ids)
    if not changed:
        # The profile moved and we were told nothing about how. Without a
        # dependency signal there is nothing to rule out, so re-check.
        return StalenessVerdict(
            reason=StaleReason.UNVERIFIABLE,
            detail=f"profile is at version {profile_version}",
        )

    if assessment.depends_on(changed):
        overlap = sorted(assessment.cited_patient_fact_ids & changed)
        return StalenessVerdict(
            reason=StaleReason.DEPENDENT_FACT_CHANGED,
            detail=", ".join(overlap[:3]),
        )

    if not assessment.cited_patient_fact_ids:
        return StalenessVerdict(
            reason=StaleReason.UNVERIFIABLE, detail="assessment cites no patient facts"
        )

    return StalenessVerdict(reason=StaleReason.CURRENT)


def is_reusable(
    assessment: EligibilityAssessment,
    *,
    profile_version: int,
    changed_fact_ids: Iterable[str] = (),
    open_question_answered: bool = False,
    evaluator_version: str | None = None,
) -> bool:
    """Convenience predicate over :func:`assess_staleness`."""
    return not assess_staleness(
        assessment,
        profile_version=profile_version,
        changed_fact_ids=changed_fact_ids,
        open_question_answered=open_question_answered,
        evaluator_version=evaluator_version,
    ).is_stale


def stale_assessments(
    assessments: Iterable[EligibilityAssessment],
    *,
    profile_version: int,
    changed_fact_ids: Iterable[str] = (),
    open_question_answered: bool = False,
    evaluator_version: str | None = None,
) -> tuple[tuple[EligibilityAssessment, StalenessVerdict], ...]:
    """Every assessment needing re-evaluation, with the reason attached."""
    changed = frozenset(changed_fact_ids)
    results: list[tuple[EligibilityAssessment, StalenessVerdict]] = []
    for assessment in assessments:
        verdict = assess_staleness(
            assessment,
            profile_version=profile_version,
            changed_fact_ids=changed,
            open_question_answered=open_question_answered,
            evaluator_version=evaluator_version,
        )
        if verdict.is_stale:
            results.append((assessment, verdict))
    return tuple(results)
