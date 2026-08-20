"""Registry JSON to typed models: unreadable becomes absent, never defaulted."""

from __future__ import annotations

from typing import Any

import pytest
from app.domain.eligibility import TrialSex
from app.domain.trial import RecruitmentStatus, TrialPhase
from app.trials.normalizer import (
    NormalizationIssue,
    normalize_study,
    parse_age_to_years,
)

from tests.fixtures.registry_support import load_fixture

pytestmark = pytest.mark.unit


def issue_fields(issues: tuple[NormalizationIssue, ...]) -> set[str]:
    return {issue.field for issue in issues}


class TestAgeParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("18 Years", 18.0),
            ("1 Year", 1.0),
            ("6 Months", 0.5),
            ("18 years", 18.0),
            ("  75 Years  ", 75.0),
        ],
    )
    def test_readable_ages(self, raw: str, expected: float) -> None:
        years, problem = parse_age_to_years(raw)
        assert years == pytest.approx(expected)
        assert problem is None

    def test_days_and_weeks_convert(self) -> None:
        assert parse_age_to_years("30 Days")[0] == pytest.approx(30 / 365.25)
        assert parse_age_to_years("12 Weeks")[0] == pytest.approx(12 * 7 / 365.25)

    @pytest.mark.parametrize("absent", [None, "", "N/A", "n/a", "Not Specified"])
    def test_absence_is_not_a_defect(self, absent: Any) -> None:
        """A bound the registry never stated is unknown, and that is fine."""
        years, problem = parse_age_to_years(absent)
        assert years is None
        assert problem is None

    @pytest.mark.parametrize("bad", ["eighteen years", "adult", "18-65 Years", "??"])
    def test_unreadable_ages_become_none_with_a_reason(self, bad: str) -> None:
        years, problem = parse_age_to_years(bad)
        assert years is None
        assert problem is not None

    def test_a_bare_number_is_read_as_years_but_reported(self) -> None:
        years, problem = parse_age_to_years("65")
        assert years == 65.0
        assert problem is not None, "the assumption must be visible, not silent"

    def test_no_sentinel_is_ever_invented(self) -> None:
        """0 or 999 would pass every screening check."""
        for bad in ("eighteen", "unknown", "adult"):
            assert parse_age_to_years(bad)[0] is None


class TestCleanStudy:
    @staticmethod
    def normalized():  # type: ignore[no-untyped-def]
        return normalize_study(load_fixture("study_clean"), include_eligibility=True)

    def test_the_record_is_usable(self) -> None:
        result = self.normalized()
        assert result.usable
        assert result.issues == ()

    def test_identity_and_summary_fields(self) -> None:
        study = self.normalized().study
        assert study is not None
        assert study.nct_id == "NCT04512345"
        assert study.summary.status is RecruitmentStatus.RECRUITING
        assert study.summary.phase is TrialPhase.PHASE2
        assert "Breast Cancer" in study.summary.conditions
        assert study.summary.registry_url.endswith("NCT04512345")

    def test_locations_are_typed(self) -> None:
        study = self.normalized().study
        assert study is not None
        location = study.locations[0]
        assert location.city == "Copenhagen"
        assert location.country == "Denmark"
        assert location.status is RecruitmentStatus.RECRUITING
        assert location.has_coordinates

    def test_structured_eligibility_fields(self) -> None:
        study = self.normalized().study
        assert study is not None and study.eligibility is not None
        eligibility = study.eligibility
        assert eligibility.minimum_age_years == 18.0
        assert eligibility.maximum_age_years == 75.0
        assert eligibility.sex is TrialSex.FEMALE
        assert eligibility.healthy_volunteers is False

    def test_the_criteria_blob_is_structured_and_preserved(self) -> None:
        study = self.normalized().study
        assert study is not None and study.eligibility is not None
        eligibility = study.eligibility
        assert len(eligibility.inclusion_criteria) == 3
        assert len(eligibility.exclusion_criteria) == 3
        assert "HER2-positive" in eligibility.original_text

    def test_state_maps_onto_region(self) -> None:
        payload = load_fixture("search_breast_cancer_denmark")["studies"][1]
        study = normalize_study(payload, include_eligibility=False).study
        assert study is not None
        assert study.locations[0].region == "Southern Denmark"


class TestDiscoveryVersusInspection:
    def test_discovery_builds_no_eligibility_section(self) -> None:
        """A summary cannot accidentally carry inspection-weight data."""
        result = normalize_study(load_fixture("study_clean"), include_eligibility=False)
        assert result.study is not None
        assert result.study.eligibility is None
        assert result.study.was_inspected is False

    def test_inspection_builds_one(self) -> None:
        result = normalize_study(load_fixture("study_clean"), include_eligibility=True)
        assert result.study is not None
        assert result.study.was_inspected is True


class TestMalformedRecords:
    """Degrade to unknown; never crash, never fabricate."""

    @staticmethod
    def normalized():  # type: ignore[no-untyped-def]
        return normalize_study(load_fixture("study_malformed"), include_eligibility=True)

    def test_a_messy_record_still_produces_a_usable_study(self) -> None:
        result = self.normalized()
        assert result.usable
        assert result.issues, "the mess must be reported, not swallowed"

    def test_an_unrecognised_status_becomes_unknown(self) -> None:
        result = self.normalized()
        assert result.study is not None
        assert result.study.summary.status is RecruitmentStatus.UNKNOWN
        assert "overallStatus" in issue_fields(result.issues)

    def test_an_unrecognised_phase_becomes_unknown(self) -> None:
        result = self.normalized()
        assert result.study is not None
        assert result.study.summary.phase is TrialPhase.UNKNOWN
        assert "phases" in issue_fields(result.issues)

    def test_an_unreadable_minimum_age_becomes_none(self) -> None:
        result = self.normalized()
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.minimum_age_years is None
        assert "eligibilityModule.minimumAge" in issue_fields(result.issues)

    def test_an_unrecognised_sex_becomes_none_not_all(self) -> None:
        """ALL passes everyone, so it is the one value we must not guess."""
        result = self.normalized()
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.sex is None
        assert "eligibilityModule.sex" in issue_fields(result.issues)

    def test_an_unreadable_healthy_volunteers_flag_becomes_none_not_false(self) -> None:
        result = self.normalized()
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.healthy_volunteers is None

    def test_non_text_conditions_are_dropped_with_a_note(self) -> None:
        result = self.normalized()
        assert result.study is not None
        assert result.study.summary.conditions == ("Breast Cancer",)
        assert "conditions" in issue_fields(result.issues)

    def test_out_of_range_coordinates_are_dropped_but_the_site_is_kept(self) -> None:
        result = self.normalized()
        assert result.study is not None
        location = result.study.locations[0]
        assert location.has_coordinates is False
        assert location.city == "Copenhagen", "losing the site would lose a real option"
        assert "locations[].geoPoint" in issue_fields(result.issues)

    def test_an_unrecognised_site_status_leaves_the_status_unset(self) -> None:
        result = self.normalized()
        assert result.study is not None
        assert result.study.locations[0].status is None
        assert "locations[].status" in issue_fields(result.issues)

    def test_a_non_object_location_entry_is_skipped(self) -> None:
        result = self.normalized()
        assert result.study is not None
        assert len(result.study.locations) == 1
        assert "locations" in issue_fields(result.issues)

    def test_unheaded_criteria_text_still_parses_as_unclassified(self) -> None:
        result = self.normalized()
        assert result.study is not None and result.study.eligibility is not None
        assert len(result.study.eligibility.unclassified_criteria) == 1


class TestContradictoryData:
    def test_inverted_age_bounds_drop_both_rather_than_pick_one(self) -> None:
        """Keeping either bound would mean choosing which contradiction to trust."""
        result = normalize_study(
            load_fixture("study_contradictory_ages"), include_eligibility=True
        )
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.minimum_age_years is None
        assert result.study.eligibility.maximum_age_years is None
        assert "eligibilityModule" in issue_fields(result.issues)

    def test_a_combined_phase_maps_correctly(self) -> None:
        result = normalize_study(
            load_fixture("study_contradictory_ages"), include_eligibility=False
        )
        assert result.study is not None
        assert result.study.summary.phase is TrialPhase.PHASE1_PHASE2


class TestUnusableRecords:
    def test_a_record_with_no_identifier_is_skipped(self) -> None:
        result = normalize_study({"protocolSection": {}}, include_eligibility=False)
        assert result.study is None
        assert "identificationModule.nctId" in issue_fields(result.issues)

    def test_a_malformed_identifier_is_skipped(self) -> None:
        payload = {
            "protocolSection": {
                "identificationModule": {"nctId": "NCT123", "briefTitle": "Short ID"}
            }
        }
        assert normalize_study(payload, include_eligibility=False).study is None

    def test_a_record_with_no_title_is_skipped(self) -> None:
        """A trial the patient cannot identify is not a usable candidate.

        Substituting the NCT ID as a title would be a small fabrication.
        """
        payload = {"protocolSection": {"identificationModule": {"nctId": "NCT04512345"}}}
        result = normalize_study(payload, include_eligibility=False)
        assert result.study is None
        assert "identificationModule.briefTitle" in issue_fields(result.issues)

    def test_an_entirely_empty_payload_does_not_crash(self) -> None:
        assert normalize_study({}, include_eligibility=True).study is None


class TestSparseButValidRecords:
    def test_a_minimal_record_normalizes(self) -> None:
        payload = {
            "protocolSection": {
                "identificationModule": {"nctId": "NCT04512345", "briefTitle": "A minimal study"},
                "statusModule": {"overallStatus": "RECRUITING"},
            }
        }
        result = normalize_study(payload, include_eligibility=True)
        assert result.study is not None
        assert result.study.summary.conditions == ()
        assert result.study.locations == ()
        assert result.study.summary.phase is TrialPhase.UNKNOWN

    def test_a_missing_phase_is_not_reported_as_a_problem(self) -> None:
        """Plenty of legitimate studies have no phase."""
        payload = {
            "protocolSection": {
                "identificationModule": {"nctId": "NCT04512345", "briefTitle": "A study"},
                "statusModule": {"overallStatus": "RECRUITING"},
            }
        }
        result = normalize_study(payload, include_eligibility=False)
        assert "phases" not in issue_fields(result.issues)

    def test_empty_criteria_text_yields_no_criteria_and_no_complaint(self) -> None:
        result = normalize_study(
            load_fixture("study_contradictory_ages"), include_eligibility=True
        )
        assert result.study is not None and result.study.eligibility is not None
        assert result.study.eligibility.criteria == ()
        assert "eligibilityModule.eligibilityCriteria" not in issue_fields(result.issues)


class TestIssueReporting:
    def test_issues_name_the_study_they_came_from(self) -> None:
        result = normalize_study(load_fixture("study_malformed"), include_eligibility=True)
        assert all(issue.nct_id == "NCT07654321" for issue in result.issues)

    def test_an_issue_renders_readably(self) -> None:
        issue = NormalizationIssue(nct_id="NCT04512345", field="phases", detail="unrecognised")
        assert str(issue) == "NCT04512345: phases -- unrecognised"

    def test_an_unidentified_record_renders_readably(self) -> None:
        issue = NormalizationIssue(field="studies[]", detail="not an object")
        assert "<unidentified>" in str(issue)
