"""When a semantic assessment survives a patient correction, and when it does not."""

from __future__ import annotations

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    CriterionOutcome,
    CriterionType,
    EligibilityAssessment,
    EligibilityClassification,
    EligibilityEvidence,
    Materiality,
    ReasoningType,
)
from app.eligibility.invalidation import (
    StaleReason,
    assess_staleness,
    is_reusable,
    stale_assessments,
)

from tests.fixtures.builders import criterion_id

pytestmark = pytest.mark.unit


def evidence(*fact_ids: str, criterion: int = 1) -> EligibilityEvidence:
    return EligibilityEvidence(
        criterion_id=criterion_id(criterion),
        criterion_type=CriterionType.INCLUSION,
        trial_evidence="Histologically confirmed HER2-positive breast cancer",
        patient_fact_ids=fact_ids,
        outcome=CriterionOutcome.MATCH,
        reasoning_type=ReasoningType.SEMANTIC,
        confidence=ConfidenceLevel.HIGH,
        materiality=Materiality.MATERIAL,
        explanation="HER2 status on file matches the requirement",
    )


def assessment(
    *fact_ids: str,
    profile_version: int = 3,
    evaluator: str = "test-model/medium",
    nct_id: str = "NCT04512345",
) -> EligibilityAssessment:
    return EligibilityAssessment(
        classification=EligibilityClassification.LIKELY_ELIGIBLE,
        supporting_evidence=(evidence(*fact_ids),) if fact_ids else (),
        rationale="all criteria consistent",
        confidence=ConfidenceLevel.HIGH,
        nct_id=nct_id,
        evaluated_against_profile_version=profile_version,
        evaluator_model_config_version=evaluator,
    )


class TestUnchangedProfile:
    def test_the_same_version_is_current(self) -> None:
        verdict = assess_staleness(assessment("fact_000000000001"), profile_version=3)
        assert verdict.reason is StaleReason.CURRENT
        assert not verdict.is_stale

    def test_current_assessments_are_reusable(self) -> None:
        assert is_reusable(assessment("fact_000000000001"), profile_version=3)


class TestRelevantChange:
    def test_a_cited_fact_changing_makes_it_stale(self) -> None:
        """A HER2 correction invalidates every conclusion that read HER2."""
        verdict = assess_staleness(
            assessment("fact_000000000001"),
            profile_version=4,
            changed_fact_ids={"fact_000000000001"},
        )
        assert verdict.reason is StaleReason.DEPENDENT_FACT_CHANGED
        assert verdict.is_stale
        assert "fact_000000000001" in verdict.detail

    def test_a_stale_assessment_is_not_reusable(self) -> None:
        assert not is_reusable(
            assessment("fact_000000000001"),
            profile_version=4,
            changed_fact_ids={"fact_000000000001"},
        )

    def test_one_cited_fact_among_several_changes_is_enough(self) -> None:
        verdict = assess_staleness(
            assessment("fact_000000000001", "fact_000000000002"),
            profile_version=4,
            changed_fact_ids={"fact_000000000002", "fact_00000000000a"},
        )
        assert verdict.reason is StaleReason.DEPENDENT_FACT_CHANGED


class TestIrrelevantChange:
    def test_an_unrelated_change_leaves_the_assessment_usable(self) -> None:
        """The whole point of dependency tracking: avoid re-paying for nothing.

        The patient corrected their travel scope. This assessment only ever
        read their HER2 status.
        """
        verdict = assess_staleness(
            assessment("fact_000000000001"),
            profile_version=9,
            changed_fact_ids={"fact_0000000000ff"},
        )
        assert verdict.reason is StaleReason.CURRENT
        assert not verdict.is_stale

    def test_it_survives_many_unrelated_versions(self) -> None:
        assert is_reusable(
            assessment("fact_000000000001", profile_version=1),
            profile_version=25,
            changed_fact_ids={"fact_0000000000aa", "fact_0000000000bb"},
        )


class TestUnverifiableChanges:
    def test_a_version_bump_with_no_dependency_signal_forces_a_recheck(self) -> None:
        """Told nothing about what moved, the safe answer is to look again."""
        verdict = assess_staleness(assessment("fact_000000000001"), profile_version=4)
        assert verdict.reason is StaleReason.UNVERIFIABLE
        assert verdict.is_stale

    def test_an_assessment_citing_nothing_cannot_be_cleared(self) -> None:
        """With no dependencies recorded, there is nothing to rule out."""
        verdict = assess_staleness(
            assessment(), profile_version=4, changed_fact_ids={"fact_0000000000ff"}
        )
        assert verdict.reason is StaleReason.UNVERIFIABLE


class TestEvaluatorChange:
    def test_a_different_evaluator_invalidates_regardless_of_facts(self) -> None:
        verdict = assess_staleness(
            assessment("fact_000000000001"),
            profile_version=3,
            evaluator_version="other-model/high",
        )
        assert verdict.reason is StaleReason.EVALUATOR_CHANGED
        assert "other-model/high" in verdict.detail

    def test_the_same_evaluator_is_fine(self) -> None:
        verdict = assess_staleness(
            assessment("fact_000000000001"),
            profile_version=3,
            evaluator_version="test-model/medium",
        )
        assert verdict.reason is StaleReason.CURRENT


class TestBatchSelection:
    def test_only_affected_assessments_are_returned(self) -> None:
        affected = assessment("fact_000000000001", nct_id="NCT00000001")
        unaffected = assessment("fact_000000000002", nct_id="NCT00000002")

        stale = stale_assessments(
            [affected, unaffected],
            profile_version=4,
            changed_fact_ids={"fact_000000000001"},
        )
        assert [item[0].nct_id for item in stale] == ["NCT00000001"]

    def test_each_result_carries_its_reason(self) -> None:
        stale = stale_assessments(
            [assessment("fact_000000000001")],
            profile_version=4,
            changed_fact_ids={"fact_000000000001"},
        )
        assert stale[0][1].reason is StaleReason.DEPENDENT_FACT_CHANGED

    def test_nothing_stale_returns_empty(self) -> None:
        assert (
            stale_assessments(
                [assessment("fact_000000000001")],
                profile_version=4,
                changed_fact_ids={"fact_0000000000ff"},
            )
            == ()
        )


class TestHooksOnly:
    def test_invalidation_makes_no_decisions_of_its_own(self) -> None:
        """Pure predicates. What to re-evaluate is the orchestrator's call."""
        import ast
        from pathlib import Path

        from app.eligibility import invalidation

        tree = ast.parse(Path(invalidation.__file__).read_text(encoding="utf-8"))
        called = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        assert "evaluate" not in called
        assert "complete" not in called


class TestAnswersToOurOwnQuestions:
    """The negative-dependency case.

    An UNKNOWN criterion cites no patient fact, because none existed -- which
    is precisely why it is unknown. So it depends on the *absence* of a fact,
    and a staleness check that only compares cited ids can never notice it
    becoming answerable.

    Live consequence before this was fixed: the agent asked whether the patient
    had ever taken an aromatase inhibitor, she answered that she had not, and
    the trial card went on listing it under "what still needs confirming". The
    system asked a question and then ignored the answer.
    """

    def unresolved(self, *, profile_version: int = 3) -> EligibilityAssessment:
        unknown = EligibilityEvidence(
            criterion_id=criterion_id(2),
            criterion_type=CriterionType.INCLUSION,
            trial_evidence="No prior aromatase inhibitor",
            patient_fact_ids=(),
            outcome=CriterionOutcome.UNKNOWN,
            reasoning_type=ReasoningType.SEMANTIC,
            confidence=ConfidenceLevel.LOW,
            materiality=Materiality.MATERIAL,
            explanation="nothing on file establishes prior endocrine therapy",
            missing_information="whether an aromatase inhibitor was ever taken",
        )
        return EligibilityAssessment(
            classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
            supporting_evidence=(evidence("fact_aaaaaaaaaaaa"),),
            unknowns=(unknown,),
            rationale="one material criterion is unresolved",
            confidence=ConfidenceLevel.MEDIUM,
            nct_id="NCT09000001",
            evaluated_against_profile_version=profile_version,
            evaluator_model_config_version="test-model/medium",
        )

    def test_a_new_fact_reopens_an_assessment_with_a_material_unknown(self) -> None:
        verdict = assess_staleness(
            self.unresolved(),
            profile_version=4,
            open_question_answered=True,
        )
        assert verdict.is_stale
        assert verdict.reason is StaleReason.OPEN_UNKNOWN_MAY_BE_ANSWERED
        assert "aromatase" in verdict.detail

    def test_a_new_fact_leaves_a_fully_resolved_assessment_alone(self) -> None:
        """Nothing is open, so a new fact cannot answer anything here."""
        verdict = assess_staleness(
            assessment("fact_aaaaaaaaaaaa"),
            profile_version=4,
            changed_fact_ids={"fact_aaaaaaaaaaaa", "fact_bbbbbbbbbbbb"},
            open_question_answered=True,
        )
        assert verdict.reason is StaleReason.DEPENDENT_FACT_CHANGED

    def test_an_unchanged_profile_still_short_circuits(self) -> None:
        """Selectivity survives: no version bump, no re-evaluation."""
        verdict = assess_staleness(
            self.unresolved(profile_version=4),
            profile_version=4,
            open_question_answered=True,
        )
        assert not verdict.is_stale

    def test_another_trials_answer_leaves_this_one_alone(self) -> None:
        """Targeting, not a blanket reopen.

        Reopening every assessment that had *any* open unknown whenever *any*
        fact arrived spent the inspection budget re-reading trials nothing had
        been asked about -- and, observed live, dropped a well-matched trial
        off the shortlist because its re-read never got a turn. Only the trials
        that were waiting on the resolved gap are reopened.
        """
        verdict = assess_staleness(
            self.unresolved(),
            profile_version=4,
            changed_fact_ids={"fact_cccccccccccc"},
            open_question_answered=False,
        )
        assert verdict.reason is StaleReason.CURRENT
