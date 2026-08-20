"""Deterministic screening: hard failures, unknowns, and the bypass signal."""

from __future__ import annotations

import pytest
from app.domain import concepts
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import (
    ConstraintOutcome,
    ConstraintType,
    EligibilityField,
    NormalizedEligibility,
    ScreeningOutcome,
    TrialSex,
)
from app.domain.patient import FactSource, PatientProfile
from app.domain.trial import RecruitmentStatus, TrialLocation
from app.eligibility.deterministic import (
    PatientScreeningProfile,
    PatientSex,
    canonical_country,
    check_age,
    check_geography,
    check_healthy_volunteers,
    check_recruitment_status,
    check_sex,
    screen_candidate,
)
from app.trials.normalizer import NormalizedStudy

from tests.fixtures.builders import make_fact, make_summary

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------


def patient(
    *,
    age: float | None = 60,
    sex: PatientSex | None = PatientSex.FEMALE,
    countries: tuple[str, ...] = ("denmark",),
    has_condition: bool | None = True,
    unconfirmed: tuple[str, ...] = (),
) -> PatientScreeningProfile:
    return PatientScreeningProfile(
        age_years=age,
        age_fact_ids=("fact_000000000001",) if age is not None else (),
        sex=sex,
        sex_fact_ids=("fact_000000000002",) if sex is not None else (),
        allowed_countries=countries,
        travel_fact_ids=("fact_000000000003",) if countries else (),
        has_diagnosed_condition=has_condition,
        condition_fact_ids=("fact_000000000004",) if has_condition else (),
        unconfirmed_concepts=unconfirmed,
    )


def eligibility(**overrides: object) -> NormalizedEligibility:
    defaults: dict[str, object] = {
        "minimum_age_years": 18.0,
        "maximum_age_years": 75.0,
        "sex": TrialSex.FEMALE,
        "healthy_volunteers": False,
    }
    return NormalizedEligibility(**{**defaults, **overrides})  # type: ignore[arg-type]


def study(
    *,
    status: RecruitmentStatus = RecruitmentStatus.RECRUITING,
    locations: tuple[TrialLocation, ...] = (
        TrialLocation(city="Copenhagen", country="Denmark"),
    ),
    inspected: bool = True,
    **eligibility_overrides: object,
) -> NormalizedStudy:
    return NormalizedStudy(
        summary=make_summary(n=1, status=status),
        locations=locations,
        eligibility=eligibility(**eligibility_overrides) if inspected else None,
    )


# --------------------------------------------------------------------------
# Age
# --------------------------------------------------------------------------


class TestAge:
    def test_age_inside_the_range_passes(self) -> None:
        result = check_age(patient(age=60), eligibility())
        assert result.result is ConstraintOutcome.PASS
        assert result.patient_value == "60"
        assert result.trial_requirement == "18-75 years"

    def test_age_above_the_maximum_is_a_hard_failure(self) -> None:
        result = check_age(patient(age=80), eligibility())
        assert result.result is ConstraintOutcome.FAIL
        assert result.is_hard_failure
        assert "above the maximum" in result.explanation

    def test_age_below_the_minimum_is_a_hard_failure(self) -> None:
        result = check_age(patient(age=12), eligibility())
        assert result.result is ConstraintOutcome.FAIL
        assert "below the minimum" in result.explanation

    def test_the_boundaries_themselves_pass(self) -> None:
        assert check_age(patient(age=18), eligibility()).result is ConstraintOutcome.PASS
        assert check_age(patient(age=75), eligibility()).result is ConstraintOutcome.PASS

    def test_unknown_patient_age_is_unknown_not_pass(self) -> None:
        result = check_age(patient(age=None), eligibility())
        assert result.result is ConstraintOutcome.UNKNOWN
        assert result.patient_value is None

    def test_no_stated_bounds_is_not_applicable(self) -> None:
        """The trial imposes no age restriction. Nothing to check."""
        result = check_age(
            patient(age=60), eligibility(minimum_age_years=None, maximum_age_years=None)
        )
        assert result.result is ConstraintOutcome.NOT_APPLICABLE

    def test_an_unreadable_bound_is_unknown_not_not_applicable(self) -> None:
        """The registry stated a limit we could not parse.

        Reading that as "no limit" is precisely how an unknown becomes a pass.
        """
        result = check_age(
            patient(age=60),
            eligibility(
                minimum_age_years=None,
                maximum_age_years=None,
                unreadable_fields=(EligibilityField.MINIMUM_AGE,),
            ),
        )
        assert result.result is ConstraintOutcome.UNKNOWN
        assert "could not be read" in result.explanation

    def test_an_unreadable_bound_never_produces_a_failure(self) -> None:
        result = check_age(
            patient(age=200),
            eligibility(
                minimum_age_years=None,
                maximum_age_years=None,
                unreadable_fields=(EligibilityField.MAXIMUM_AGE,),
            ),
        )
        assert result.result is ConstraintOutcome.UNKNOWN

    def test_only_a_minimum_is_honoured(self) -> None:
        only_minimum = eligibility(minimum_age_years=65.0, maximum_age_years=None)
        assert check_age(patient(age=60), only_minimum).result is ConstraintOutcome.FAIL
        assert check_age(patient(age=70), only_minimum).result is ConstraintOutcome.PASS

    def test_only_a_maximum_is_honoured(self) -> None:
        only_maximum = eligibility(minimum_age_years=None, maximum_age_years=50.0)
        assert check_age(patient(age=60), only_maximum).result is ConstraintOutcome.FAIL
        assert check_age(patient(age=40), only_maximum).result is ConstraintOutcome.PASS

    def test_fractional_ages_read_sensibly(self) -> None:
        result = check_age(patient(age=0.5), eligibility(minimum_age_years=0.0))
        assert result.patient_value == "0.5"

    def test_the_age_check_cites_the_patient_fact(self) -> None:
        result = check_age(patient(age=60), eligibility())
        assert result.patient_fact_ids == ("fact_000000000001",)

    def test_an_unconfirmed_age_says_so(self) -> None:
        result = check_age(
            patient(age=None, unconfirmed=(concepts.AGE,)), eligibility()
        )
        assert result.result is ConstraintOutcome.UNKNOWN
        assert "not been confirmed" in result.explanation


# --------------------------------------------------------------------------
# Sex
# --------------------------------------------------------------------------


class TestSex:
    def test_matching_sex_passes(self) -> None:
        result = check_sex(patient(sex=PatientSex.FEMALE), eligibility(sex=TrialSex.FEMALE))
        assert result.result is ConstraintOutcome.PASS

    def test_mismatched_sex_is_a_hard_failure(self) -> None:
        result = check_sex(patient(sex=PatientSex.MALE), eligibility(sex=TrialSex.FEMALE))
        assert result.result is ConstraintOutcome.FAIL
        assert result.is_hard_failure

    def test_a_trial_open_to_all_is_not_applicable(self) -> None:
        result = check_sex(patient(sex=PatientSex.MALE), eligibility(sex=TrialSex.ALL))
        assert result.result is ConstraintOutcome.NOT_APPLICABLE

    def test_an_open_trial_does_not_need_the_patient_sex(self) -> None:
        result = check_sex(patient(sex=None), eligibility(sex=TrialSex.ALL))
        assert result.result is ConstraintOutcome.NOT_APPLICABLE, (
            "no restriction means the patient's sex is irrelevant, not unknown"
        )

    def test_unstated_trial_sex_is_unknown_never_treated_as_all(self) -> None:
        """The Phase 2 correction, enforced at the screening layer too."""
        result = check_sex(patient(sex=PatientSex.MALE), eligibility(sex=None))
        assert result.result is ConstraintOutcome.UNKNOWN
        assert "not stated" in result.explanation

    def test_an_unreadable_trial_sex_says_so(self) -> None:
        result = check_sex(
            patient(), eligibility(sex=None, unreadable_fields=(EligibilityField.SEX,))
        )
        assert result.result is ConstraintOutcome.UNKNOWN
        assert "could not be read" in result.explanation

    def test_unknown_patient_sex_against_a_restricted_trial_is_unknown(self) -> None:
        result = check_sex(patient(sex=None), eligibility(sex=TrialSex.FEMALE))
        assert result.result is ConstraintOutcome.UNKNOWN
        assert result.patient_value is None

    def test_the_sex_check_cites_the_patient_fact(self) -> None:
        result = check_sex(patient(sex=PatientSex.FEMALE), eligibility(sex=TrialSex.FEMALE))
        assert result.patient_fact_ids == ("fact_000000000002",)


# --------------------------------------------------------------------------
# Healthy volunteers
# --------------------------------------------------------------------------


class TestHealthyVolunteers:
    def test_a_patient_with_the_condition_passes_a_patients_only_trial(self) -> None:
        result = check_healthy_volunteers(
            patient(has_condition=True), eligibility(healthy_volunteers=False)
        )
        assert result.result is ConstraintOutcome.PASS

    def test_a_trial_accepting_healthy_volunteers_is_undecidable_for_a_patient(self) -> None:
        """The registry field cannot distinguish "also" from "only" healthy volunteers."""
        result = check_healthy_volunteers(
            patient(has_condition=True), eligibility(healthy_volunteers=True)
        )
        assert result.result is ConstraintOutcome.UNKNOWN
        assert "does not say whether" in result.explanation

    def test_a_healthy_volunteer_fails_a_patients_only_trial(self) -> None:
        result = check_healthy_volunteers(
            patient(has_condition=False), eligibility(healthy_volunteers=False)
        )
        assert result.result is ConstraintOutcome.FAIL

    def test_a_healthy_volunteer_passes_a_trial_that_accepts_them(self) -> None:
        result = check_healthy_volunteers(
            patient(has_condition=False), eligibility(healthy_volunteers=True)
        )
        assert result.result is ConstraintOutcome.PASS

    def test_an_unstated_policy_is_unknown(self) -> None:
        result = check_healthy_volunteers(
            patient(), eligibility(healthy_volunteers=None)
        )
        assert result.result is ConstraintOutcome.UNKNOWN

    def test_an_unknown_diagnosis_is_unknown(self) -> None:
        result = check_healthy_volunteers(
            patient(has_condition=None), eligibility(healthy_volunteers=False)
        )
        assert result.result is ConstraintOutcome.UNKNOWN


# --------------------------------------------------------------------------
# Recruitment status
# --------------------------------------------------------------------------


class TestRecruitmentStatus:
    def test_recruiting_passes(self) -> None:
        result = check_recruitment_status(RecruitmentStatus.RECRUITING)
        assert result.result is ConstraintOutcome.PASS

    @pytest.mark.parametrize(
        "status",
        [
            RecruitmentStatus.COMPLETED,
            RecruitmentStatus.TERMINATED,
            RecruitmentStatus.SUSPENDED,
            RecruitmentStatus.WITHDRAWN,
            RecruitmentStatus.ACTIVE_NOT_RECRUITING,
            RecruitmentStatus.NOT_YET_RECRUITING,
            RecruitmentStatus.ENROLLING_BY_INVITATION,
        ],
    )
    def test_any_non_recruiting_status_is_a_hard_failure(
        self, status: RecruitmentStatus
    ) -> None:
        """The trial may have stopped recruiting between discovery and inspection."""
        result = check_recruitment_status(status)
        assert result.result is ConstraintOutcome.FAIL

    def test_an_unusable_status_is_unknown_not_a_failure(self) -> None:
        result = check_recruitment_status(RecruitmentStatus.UNKNOWN)
        assert result.result is ConstraintOutcome.UNKNOWN

    def test_the_failure_explanation_is_readable(self) -> None:
        result = check_recruitment_status(RecruitmentStatus.ACTIVE_NOT_RECRUITING)
        assert "active not recruiting" in result.explanation

    def test_a_status_change_after_discovery_is_caught_at_screening(self) -> None:
        """The adapter exposes the true status; this is where it is acted on."""
        screening = screen_candidate(
            patient(), study(status=RecruitmentStatus.TERMINATED), step=2
        )
        assert screening.overall is ScreeningOutcome.FAIL
        assert screening.requires_semantic_evaluation is False
        assert [check.type for check in screening.hard_failures] == [
            ConstraintType.RECRUITMENT_STATUS
        ]


# --------------------------------------------------------------------------
# Geography
# --------------------------------------------------------------------------


class TestGeography:
    DENMARK = (TrialLocation(city="Copenhagen", country="Denmark"),)
    ABROAD = (
        TrialLocation(city="Berlin", country="Germany"),
        TrialLocation(city="Paris", country="France"),
    )

    def test_a_reachable_site_passes(self) -> None:
        check, match = check_geography(patient(countries=("denmark",)), self.DENMARK)
        assert check.result is ConstraintOutcome.PASS
        assert match.nearest_city == "Copenhagen"
        assert match.nearest_country == "Denmark"

    def test_denmark_only_travel_rejects_a_foreign_trial(self) -> None:
        """The golden scenario: 'I can travel within Denmark but not abroad'."""
        check, match = check_geography(patient(countries=("denmark",)), self.ABROAD)
        assert check.result is ConstraintOutcome.FAIL
        assert match.outcome is ConstraintOutcome.FAIL
        assert "Germany" in check.explanation

    def test_one_reachable_site_among_many_is_enough(self) -> None:
        locations = (*self.ABROAD, *self.DENMARK)
        check, match = check_geography(patient(countries=("denmark",)), locations)
        assert check.result is ConstraintOutcome.PASS
        assert match.nearest_country == "Denmark"

    def test_unknown_travel_scope_is_unknown_never_inferred(self) -> None:
        check, match = check_geography(patient(countries=()), self.ABROAD)
        assert check.result is ConstraintOutcome.UNKNOWN
        assert match.outcome is ConstraintOutcome.UNKNOWN

    def test_a_trial_with_no_locations_is_unknown(self) -> None:
        check, _ = check_geography(patient(countries=("denmark",)), ())
        assert check.result is ConstraintOutcome.UNKNOWN
        assert "no study locations" in check.explanation

    def test_a_site_without_a_country_blocks_a_confident_failure(self) -> None:
        """It might be the one that works, so we cannot call it a failure."""
        locations = (*self.ABROAD, TrialLocation(facility="Unnamed site"))
        check, _ = check_geography(patient(countries=("denmark",)), locations)
        assert check.result is ConstraintOutcome.UNKNOWN
        assert "no country recorded" in check.explanation

    def test_country_names_are_matched_case_insensitively(self) -> None:
        locations = (TrialLocation(city="Copenhagen", country="DENMARK"),)
        check, _ = check_geography(patient(countries=("denmark",)), locations)
        assert check.result is ConstraintOutcome.PASS

    def test_common_country_aliases_do_not_cause_false_rejections(self) -> None:
        locations = (TrialLocation(city="Boston", country="United States"),)
        check, _ = check_geography(patient(countries=("united states",)), locations)
        assert check.result is ConstraintOutcome.PASS

    @pytest.mark.parametrize(
        ("written", "expected"),
        [("USA", "united states"), ("uk", "united kingdom"), ("Danmark", "denmark")],
    )
    def test_alias_folding(self, written: str, expected: str) -> None:
        assert canonical_country(written) == expected

    def test_multiple_allowed_countries_are_honoured(self) -> None:
        check, _ = check_geography(
            patient(countries=("denmark", "sweden")),
            (TrialLocation(city="Malmo", country="Sweden"),),
        )
        assert check.result is ConstraintOutcome.PASS

    def test_geography_cites_the_travel_facts(self) -> None:
        check, _ = check_geography(patient(countries=("denmark",)), self.DENMARK)
        assert check.patient_fact_ids == ("fact_000000000003",)

    def test_an_unconfirmed_travel_scope_says_so(self) -> None:
        check, _ = check_geography(
            patient(countries=(), unconfirmed=(concepts.TRAVEL_COUNTRIES,)), self.DENMARK
        )
        assert "not been confirmed" in check.explanation


# --------------------------------------------------------------------------
# Whole-candidate screening
# --------------------------------------------------------------------------


class TestScreeningVerdict:
    def test_a_fully_matching_candidate_passes(self) -> None:
        screening = screen_candidate(patient(), study(), step=1)
        assert screening.overall is ScreeningOutcome.PASS
        assert screening.hard_failures == ()

    def test_any_unknown_holds_the_verdict_at_unknown(self) -> None:
        screening = screen_candidate(patient(age=None), study(), step=1)
        assert screening.overall is ScreeningOutcome.UNKNOWN

    def test_a_single_failure_settles_the_candidate(self) -> None:
        screening = screen_candidate(patient(age=90), study(), step=1)
        assert screening.overall is ScreeningOutcome.FAIL

    def test_a_failure_dominates_other_unknowns(self) -> None:
        screening = screen_candidate(patient(age=90, sex=None), study(), step=1)
        assert screening.overall is ScreeningOutcome.FAIL

    def test_the_step_is_recorded(self) -> None:
        assert screen_candidate(patient(), study(), step=7).screened_at_step == 7

    def test_every_constraint_is_evaluated_for_an_inspected_study(self) -> None:
        screening = screen_candidate(patient(), study(), step=1)
        assert set(screening.screened_constraint_types) == {
            ConstraintType.RECRUITMENT_STATUS,
            ConstraintType.GEOGRAPHY,
            ConstraintType.AGE,
            ConstraintType.SEX,
            ConstraintType.HEALTHY_VOLUNTEERS,
        }


class TestSemanticEvaluatorBypass:
    """A hard failure sets the signal that skips the expensive model call."""

    def test_a_hard_failure_switches_the_bypass_on(self) -> None:
        screening = screen_candidate(patient(age=90), study(), step=1)
        assert screening.overall is ScreeningOutcome.FAIL
        assert screening.requires_semantic_evaluation is False

    def test_a_pass_still_needs_semantic_evaluation(self) -> None:
        screening = screen_candidate(patient(), study(), step=1)
        assert screening.requires_semantic_evaluation is True

    def test_an_unknown_still_needs_semantic_evaluation(self) -> None:
        """Unknown is not settled, so the reasoning still has to happen."""
        screening = screen_candidate(patient(age=None), study(), step=1)
        assert screening.requires_semantic_evaluation is True

    @pytest.mark.parametrize(
        "failing_patient",
        [
            pytest.param(patient(age=90), id="age"),
            pytest.param(patient(sex=PatientSex.MALE), id="sex"),
            pytest.param(patient(countries=("france",)), id="geography"),
        ],
    )
    def test_every_kind_of_hard_failure_triggers_the_bypass(
        self, failing_patient: PatientScreeningProfile
    ) -> None:
        screening = screen_candidate(failing_patient, study(), step=1)
        assert screening.requires_semantic_evaluation is False


class TestClinicalVersusLogisticalFailures:
    """A travel problem is not a statement about the patient's illness."""

    def test_an_age_failure_is_clinical(self) -> None:
        screening = screen_candidate(patient(age=90), study(), step=1)
        assert [c.type for c in screening.clinical_failures] == [ConstraintType.AGE]
        assert screening.non_clinical_failures == ()

    def test_a_geography_failure_is_not_clinical(self) -> None:
        screening = screen_candidate(patient(countries=("france",)), study(), step=1)
        assert screening.clinical_failures == ()
        assert [c.type for c in screening.non_clinical_failures] == [ConstraintType.GEOGRAPHY]

    def test_a_status_failure_is_not_clinical(self) -> None:
        screening = screen_candidate(
            patient(), study(status=RecruitmentStatus.COMPLETED), step=1
        )
        assert screening.clinical_failures == ()
        assert screening.non_clinical_failures

    def test_geography_is_reported_separately_as_well(self) -> None:
        screening = screen_candidate(patient(), study(), step=1)
        assert screening.geography is not None
        assert screening.geography.outcome is ConstraintOutcome.PASS


class TestUninspectedStudies:
    """Screening what is available, without pretending to more."""

    def test_clinical_checks_are_not_emitted_before_inspection(self) -> None:
        screening = screen_candidate(patient(), study(inspected=False), step=1)
        assert set(screening.screened_constraint_types) == {
            ConstraintType.RECRUITMENT_STATUS,
            ConstraintType.GEOGRAPHY,
        }

    def test_absent_clinical_checks_are_not_reported_as_unknown(self) -> None:
        """We have not looked yet. Claiming we tried and failed would be false."""
        screening = screen_candidate(patient(), study(inspected=False), step=1)
        assert ConstraintType.AGE not in screening.screened_constraint_types

    def test_geography_can_still_settle_a_candidate_before_inspection(self) -> None:
        screening = screen_candidate(
            patient(countries=("france",)), study(inspected=False), step=1
        )
        assert screening.overall is ScreeningOutcome.FAIL
        assert screening.requires_semantic_evaluation is False


# --------------------------------------------------------------------------
# Projection from the patient profile
# --------------------------------------------------------------------------


class TestPatientProjection:
    def test_confirmed_facts_are_projected(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept=concepts.AGE, value="60", normalized_value=60))
        profile.add_fact(
            make_fact(n=2, concept=concepts.SEX, value="female", normalized_value="female")
        )
        profile.add_fact(
            make_fact(
                n=3,
                concept=concepts.TRAVEL_COUNTRIES,
                value="Denmark",
                normalized_value="Denmark",
            )
        )
        profile.add_fact(
            make_fact(
                n=4,
                concept=concepts.CONDITION,
                value="breast cancer",
                normalized_value="breast cancer",
            )
        )

        projected = PatientScreeningProfile.from_profile(profile)
        assert projected.age_years == 60.0
        assert projected.sex is PatientSex.FEMALE
        assert projected.allowed_countries == ("denmark",)
        assert projected.has_diagnosed_condition is True

    def test_an_unconfirmed_fact_is_withheld_and_named(self) -> None:
        """"I think I'm about 60" must not reject a trial."""
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1,
                concept=concepts.AGE,
                value="60",
                normalized_value=60,
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
            )
        )
        projected = PatientScreeningProfile.from_profile(profile)

        assert projected.age_years is None
        assert projected.was_left_unconfirmed(concepts.AGE)

    def test_an_unconfirmed_age_yields_unknown_rather_than_a_rejection(self) -> None:
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1,
                concept=concepts.AGE,
                value="90",
                normalized_value=90,
                source_type=FactSource.PATIENT_UNCERTAIN,
                certainty=ConfidenceLevel.LOW,
                requires_confirmation=True,
            )
        )
        projected = PatientScreeningProfile.from_profile(profile)
        result = check_age(projected, eligibility())

        assert result.result is ConstraintOutcome.UNKNOWN, (
            "an uncertain statement must not produce a hard failure"
        )

    def test_a_superseded_fact_is_not_projected(self) -> None:
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept=concepts.AGE, value="60", normalized_value=60))
        profile.supersede_fact(
            "fact_000000000001",
            make_fact(
                n=2,
                concept=concepts.AGE,
                value="61",
                normalized_value=61,
                source_type=FactSource.PATIENT_CORRECTION,
                supersedes_fact_id="fact_000000000001",
            ),
        )
        assert PatientScreeningProfile.from_profile(profile).age_years == 61.0

    def test_a_conflicting_fact_is_not_projected(self) -> None:
        """A contradiction must not silently pick a side for a hard check."""
        profile = PatientProfile()
        profile.add_fact(make_fact(n=1, concept=concepts.AGE, value="60", normalized_value=60))
        profile.add_fact(make_fact(n=2, concept=concepts.AGE, value="70", normalized_value=70))
        profile.record_conflict(
            concept=concepts.AGE,
            fact_ids=("fact_000000000001", "fact_000000000002"),
            description="two different ages",
            step=1,
        )
        assert PatientScreeningProfile.from_profile(profile).age_years is None

    def test_the_most_recent_confirmed_fact_wins(self) -> None:
        profile = PatientProfile()
        profile.add_fact(
            make_fact(n=1, concept=concepts.AGE, value="60", normalized_value=60, step=0)
        )
        profile.add_fact(
            make_fact(n=2, concept=concepts.AGE, value="61", normalized_value=61, step=3)
        )
        assert PatientScreeningProfile.from_profile(profile).age_years == 61.0

    def test_multiple_travel_countries_accumulate(self) -> None:
        profile = PatientProfile()
        for index, country in enumerate(("Denmark", "Sweden"), start=1):
            profile.add_fact(
                make_fact(
                    n=index,
                    concept=concepts.TRAVEL_COUNTRIES,
                    value=country,
                    normalized_value=country,
                )
            )
        assert PatientScreeningProfile.from_profile(profile).allowed_countries == (
            "denmark",
            "sweden",
        )

    def test_a_sex_that_does_not_map_leaves_the_field_unset(self) -> None:
        """Deferred to the study team rather than turned into a rejection."""
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1, concept=concepts.SEX, value="non-binary", normalized_value="non-binary"
            )
        )
        assert PatientScreeningProfile.from_profile(profile).sex is None

    def test_only_screening_concepts_are_read(self) -> None:
        """Biomarkers and treatment history belong to semantic reasoning."""
        profile = PatientProfile()
        profile.add_fact(
            make_fact(
                n=1,
                concept="biomarker:her2",
                value="positive",
                normalized_value="positive",
            )
        )
        projected = PatientScreeningProfile.from_profile(profile)
        assert projected.age_years is None
        assert projected.unconfirmed_concepts == ()

    def test_an_empty_profile_projects_to_all_unknown(self) -> None:
        projected = PatientScreeningProfile.from_profile(PatientProfile())
        assert projected.age_years is None
        assert projected.sex is None
        assert projected.allowed_countries == ()
        assert projected.has_diagnosed_condition is None

    def test_an_empty_profile_produces_no_hard_failures(self) -> None:
        screening = screen_candidate(
            PatientScreeningProfile.from_profile(PatientProfile()), study(), step=1
        )
        assert screening.overall is ScreeningOutcome.UNKNOWN
        assert screening.hard_failures == ()


class TestScreenerScope:
    """Mechanical guards on what this module is allowed to touch."""

    def test_the_screener_reads_no_free_text(self) -> None:
        """Stage, biomarkers and treatment history are semantic questions.

        Deterministic code touching the criteria blob would erase the boundary
        the whole architecture rests on.
        """
        import ast
        from pathlib import Path

        from app.eligibility import deterministic

        tree = ast.parse(Path(deterministic.__file__).read_text(encoding="utf-8"))
        forbidden = {"criteria", "original_text", "inclusion_criteria", "exclusion_criteria"}
        touched = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr in forbidden
        }
        assert touched == set(), f"deterministic screening read free text: {touched}"

    def test_the_screener_names_no_concept_outside_the_shared_vocabulary(self) -> None:
        """A concept name typed here but not there is a silent screening failure."""
        import ast
        from pathlib import Path

        from app.eligibility import deterministic

        tree = ast.parse(Path(deterministic.__file__).read_text(encoding="utf-8"))
        referenced = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "concepts"
        }
        known = {name for name in dir(concepts) if name.isupper()}
        assert referenced <= known, f"unknown concept constants: {referenced - known}"

    def test_every_concept_the_screener_uses_is_declared_shared(self) -> None:
        for concept in (
            concepts.AGE,
            concepts.SEX,
            concepts.CONDITION,
            concepts.TRAVEL_COUNTRIES,
        ):
            assert concept in concepts.SCREENING_CONCEPTS
