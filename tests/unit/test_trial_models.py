"""Candidate lifecycle, search normalization, and registry identity."""

from __future__ import annotations

import pytest
from app.domain.eligibility import ConstraintOutcome, EligibilityClassification
from app.domain.trial import (
    CandidateLifecycle,
    CandidateTrial,
    DiscoveryMetadata,
    RecruitmentStatus,
    SearchParameters,
    SearchRecord,
    SearchStatus,
    ShortlistStatus,
    TrialLocation,
    TrialSummary,
)
from pydantic import ValidationError

from tests.fixtures.builders import (
    make_constraint,
    make_screening,
    make_search_params,
    make_search_record,
    make_summary,
    nct_id,
    search_id,
)

pytestmark = pytest.mark.unit


def _candidate(**overrides: object) -> CandidateTrial:
    defaults: dict[str, object] = {
        "nct_id": nct_id(1),
        "discovery_metadata": DiscoveryMetadata(
            discovered_by_search_id=search_id(1), discovered_at_step=1
        ),
        "summary": make_summary(n=1),
    }
    return CandidateTrial(**{**defaults, **overrides})  # type: ignore[arg-type]


class TestRegistryIdentity:
    @pytest.mark.parametrize("bad", ["NCT1234567", "NCT123456789", "nct01234567", "01234567", ""])
    def test_malformed_nct_ids_are_rejected(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            TrialSummary(nct_id=bad, title="A study", status=RecruitmentStatus.RECRUITING)

    def test_registry_url_is_derived_not_stored(self) -> None:
        summary = make_summary(n=12345678)
        assert summary.registry_url == "https://clinicaltrials.gov/study/NCT12345678"

    def test_candidate_and_summary_ids_must_agree(self) -> None:
        with pytest.raises(ValidationError, match="must match the candidate NCT ID"):
            _candidate(nct_id=nct_id(1), summary=make_summary(n=2))


class TestCandidateLifecycle:
    def test_a_candidate_starts_discovered(self) -> None:
        assert _candidate().inspection_status is CandidateLifecycle.DISCOVERED

    @pytest.mark.parametrize(
        ("start", "target"),
        [
            (CandidateLifecycle.DISCOVERED, CandidateLifecycle.SCREENED),
            (CandidateLifecycle.SCREENED, CandidateLifecycle.SELECTED_FOR_INSPECTION),
            (CandidateLifecycle.SELECTED_FOR_INSPECTION, CandidateLifecycle.INSPECTED),
            (CandidateLifecycle.INSPECTED, CandidateLifecycle.EVALUATED),
            (CandidateLifecycle.EVALUATED, CandidateLifecycle.SHORTLISTED),
        ],
    )
    def test_legal_progressions(
        self, start: CandidateLifecycle, target: CandidateLifecycle
    ) -> None:
        candidate = _candidate(inspection_status=start)
        candidate.advance_to(target)
        assert candidate.inspection_status is target

    @pytest.mark.parametrize(
        ("start", "target"),
        [
            (CandidateLifecycle.DISCOVERED, CandidateLifecycle.EVALUATED),
            (CandidateLifecycle.DISCOVERED, CandidateLifecycle.SHORTLISTED),
            (CandidateLifecycle.SCREENED, CandidateLifecycle.INSPECTED),
            (CandidateLifecycle.INSPECTED, CandidateLifecycle.SHORTLISTED),
            (CandidateLifecycle.EVALUATED, CandidateLifecycle.DISCOVERED),
        ],
    )
    def test_illegal_jumps_are_refused(
        self, start: CandidateLifecycle, target: CandidateLifecycle
    ) -> None:
        candidate = _candidate(inspection_status=start)
        with pytest.raises(ValueError, match="illegal candidate transition"):
            candidate.advance_to(target)

    def test_inspected_can_be_rejected_without_evaluation(self) -> None:
        """The hard-failure bypass, expressed as a lifecycle edge."""
        candidate = _candidate(inspection_status=CandidateLifecycle.INSPECTED)
        candidate.advance_to(CandidateLifecycle.REJECTED, reason="Age above maximum")

        assert candidate.inspection_status is CandidateLifecycle.REJECTED
        assert candidate.rejection_reason == "Age above maximum"
        assert candidate.semantic_assessment is None, "the evaluator was never called"

    @pytest.mark.parametrize(
        "terminal", [CandidateLifecycle.SHORTLISTED, CandidateLifecycle.REJECTED]
    )
    def test_terminal_states_have_no_exits(self, terminal: CandidateLifecycle) -> None:
        candidate = _candidate(inspection_status=terminal)
        assert candidate.is_terminal
        for target in CandidateLifecycle:
            assert not candidate.can_advance_to(target)

    def test_candidates_progress_independently(self) -> None:
        first = _candidate()
        second = CandidateTrial(
            nct_id=nct_id(2),
            discovery_metadata=DiscoveryMetadata(
                discovered_by_search_id=search_id(1), discovered_at_step=1
            ),
            summary=make_summary(n=2),
        )
        first.advance_to(CandidateLifecycle.SCREENED)
        assert second.inspection_status is CandidateLifecycle.DISCOVERED


class TestShortlistGuards:
    def test_shortlisting_requires_reaching_the_shortlisted_state(self) -> None:
        with pytest.raises(ValidationError, match="must have reached the SHORTLISTED state"):
            _candidate(
                inspection_status=CandidateLifecycle.EVALUATED,
                shortlist_status=ShortlistStatus.SHORTLISTED,
            )

    def test_a_hard_failed_candidate_can_never_be_shortlisted(self) -> None:
        with pytest.raises(ValidationError, match="hard failure cannot be shortlisted"):
            _candidate(
                inspection_status=CandidateLifecycle.SHORTLISTED,
                shortlist_status=ShortlistStatus.SHORTLISTED,
                deterministic_screening=make_screening(
                    make_constraint(result=ConstraintOutcome.FAIL)
                ),
            )

    def test_shortlist_status_defaults_to_pending(self) -> None:
        assert _candidate().shortlist_status is ShortlistStatus.PENDING


class TestSemanticEvaluationGate:
    def test_uninspected_candidate_needs_no_evaluation(self) -> None:
        assert _candidate().needs_semantic_evaluation is False

    def test_inspected_and_passing_needs_evaluation(self) -> None:
        candidate = _candidate(
            inspection_status=CandidateLifecycle.INSPECTED,
            deterministic_screening=make_screening(make_constraint(result=ConstraintOutcome.PASS)),
        )
        assert candidate.needs_semantic_evaluation is True

    def test_inspected_and_hard_failed_needs_no_evaluation(self) -> None:
        candidate = _candidate(
            inspection_status=CandidateLifecycle.INSPECTED,
            deterministic_screening=make_screening(make_constraint(result=ConstraintOutcome.FAIL)),
        )
        assert candidate.needs_semantic_evaluation is False
        assert candidate.has_hard_failure


class TestStaleness:
    def test_an_unevaluated_candidate_is_never_stale(self) -> None:
        assert _candidate().is_stale_against(profile_version=5) is False

    def test_assessment_against_an_older_profile_is_stale(self) -> None:
        from app.domain.common import ConfidenceLevel
        from app.domain.eligibility import EligibilityAssessment

        candidate = _candidate(
            inspection_status=CandidateLifecycle.EVALUATED,
            evaluated_against_profile_version=3,
            semantic_assessment=EligibilityAssessment(
                classification=EligibilityClassification.POSSIBLY_ELIGIBLE,
                rationale="Condition matches",
                confidence=ConfidenceLevel.MEDIUM,
                evaluated_against_profile_version=3,
                evaluator_model_config_version="evaluator-v1",
            ),
        )
        assert candidate.is_stale_against(3) is False
        assert candidate.is_stale_against(4) is True


class TestTrialLocation:
    def test_sparse_registry_location_is_flagged_unlocatable(self) -> None:
        assert TrialLocation(facility="Some Hospital").is_locatable is False

    def test_country_alone_is_locatable(self) -> None:
        assert TrialLocation(country="Denmark").is_locatable is True

    def test_label_degrades_gracefully(self) -> None:
        assert TrialLocation().label == "Location not stated"
        assert TrialLocation(city="Copenhagen", country="Denmark").label == "Copenhagen, Denmark"

    def test_coordinates_are_range_checked(self) -> None:
        with pytest.raises(ValidationError):
            TrialLocation(latitude=120, longitude=0)


class TestSearchParameters:
    def test_normalization_is_canonical(self) -> None:
        params = SearchParameters.normalized(
            condition_terms=["  Breast Cancer ", "breast cancer", "HER2"],
            location="  Denmark ",
        )
        assert params.condition_terms == ("breast cancer", "her2")
        assert params.location == "denmark"

    def test_cosmetic_differences_produce_the_same_fingerprint(self) -> None:
        """Otherwise the agent can loop forever on 'different' repeats."""
        first = SearchParameters.normalized(
            condition_terms=["Breast Cancer", "HER2"], location="Denmark"
        )
        second = SearchParameters.normalized(
            condition_terms=["her2", "  breast cancer"], location="  denmark"
        )
        assert first.fingerprint == second.fingerprint

    def test_meaningfully_different_searches_differ(self) -> None:
        first = make_search_params(condition_terms=("breast cancer",))
        second = make_search_params(condition_terms=("breast cancer",), additional_terms=("her2",))
        assert first.fingerprint != second.fingerprint

    def test_location_changes_the_fingerprint(self) -> None:
        assert (
            make_search_params(location="denmark").fingerprint
            != make_search_params(location="sweden").fingerprint
        )

    def test_recruiting_only_cannot_be_disabled(self) -> None:
        with pytest.raises(ValidationError, match="cannot be disabled"):
            SearchParameters(condition_terms=("breast cancer",), recruiting_only=False)

    def test_a_search_needs_a_condition(self) -> None:
        with pytest.raises(ValidationError, match="at least one condition term"):
            SearchParameters(condition_terms=())

    def test_blank_terms_are_dropped_during_normalization(self) -> None:
        params = SearchParameters.normalized(condition_terms=["breast cancer", "  ", ""])
        assert params.condition_terms == ("breast cancer",)


class TestSearchRecord:
    def test_novel_and_duplicate_must_partition_returned(self) -> None:
        with pytest.raises(ValidationError, match="must partition"):
            make_search_record(returned=(nct_id(1), nct_id(2)), novel=(nct_id(1),))

    def test_a_trial_cannot_be_both_novel_and_duplicate(self) -> None:
        with pytest.raises(ValidationError, match="both novel and a duplicate"):
            make_search_record(
                returned=(nct_id(1),), novel=(nct_id(1),), duplicates=(nct_id(1),)
            )

    def test_returned_ids_cannot_repeat(self) -> None:
        with pytest.raises(ValidationError, match="contains duplicates"):
            make_search_record(returned=(nct_id(1), nct_id(1)))

    def test_result_count_cannot_undercount_the_page(self) -> None:
        with pytest.raises(ValidationError, match="cannot be smaller"):
            make_search_record(returned=(nct_id(1), nct_id(2)), result_count=1)

    def test_result_count_may_exceed_the_page_returned(self) -> None:
        record = make_search_record(returned=(nct_id(1),), result_count=250)
        assert record.result_count == 250

    def test_zero_results_is_an_empty_search_not_a_failure(self) -> None:
        record = make_search_record(returned=())
        assert record.status is SearchStatus.EMPTY

    def test_a_succeeded_search_must_have_returned_something(self) -> None:
        with pytest.raises(ValidationError, match="must have returned something"):
            make_search_record(returned=(), status=SearchStatus.SUCCEEDED)

    def test_an_empty_search_cannot_carry_trials(self) -> None:
        with pytest.raises(ValidationError, match="cannot have returned trials"):
            make_search_record(returned=(nct_id(1),), status=SearchStatus.EMPTY)

    def test_a_failed_search_reports_no_count(self) -> None:
        with pytest.raises(ValidationError, match="cannot report a result count"):
            SearchRecord(
                id=search_id(1),
                search_intent="broaden the condition terms",
                normalized_parameters=make_search_params(),
                result_count=5,
                executed_at_step=1,
                status=SearchStatus.FAILED,
                result_summary="registry unavailable",
            )

    def test_diminishing_returns_are_visible(self) -> None:
        """28 novel, then 4, then 0 -- the signal the agent acts on."""
        first = make_search_record(n=1, returned=tuple(nct_id(i) for i in range(1, 29)))
        second = make_search_record(
            n=2,
            returned=tuple(nct_id(i) for i in range(25, 33)),
            novel=tuple(nct_id(i) for i in range(29, 33)),
            duplicates=tuple(nct_id(i) for i in range(25, 29)),
        )
        third = make_search_record(
            n=3,
            returned=tuple(nct_id(i) for i in range(1, 5)),
            novel=(),
            duplicates=tuple(nct_id(i) for i in range(1, 5)),
        )
        assert (first.novel_count, second.novel_count, third.novel_count) == (28, 4, 0)

    def test_fingerprint_is_exposed_for_duplicate_detection(self) -> None:
        record = make_search_record(returned=(nct_id(1),))
        assert record.fingerprint == record.normalized_parameters.fingerprint
