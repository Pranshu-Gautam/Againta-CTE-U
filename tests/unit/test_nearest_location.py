"""Which study site a patient is shown.

The registry returns sites in its own order, which for a large international
trial is neither near the patient nor meaningful. Measured against the live API
before this was fixed: 6 of the first 12 recruiting Denmark breast-cancer
trials listed a US or Austrian site first while running one in the patient's
own city. Telling someone who said "Denmark only" that the location is Arizona
is worse than telling them nothing.

This is not distance. The patient gives a city name at best, so "nearest" is
honoured at the granularity we honestly have.
"""

from __future__ import annotations

import pytest
from app.domain.trial import TrialLocation
from app.rendering.result_renderer import _nearest

pytestmark = pytest.mark.unit


def site(city: str | None, country: str | None) -> TrialLocation:
    return TrialLocation(city=city, country=country)


INTERNATIONAL = (
    site("Chandler", "United States"),
    site("Graz", "Austria"),
    site("Aalborg", "Denmark"),
    site("Copenhagen", "Denmark"),
)


class TestChoosingASite:
    def test_the_patients_own_city_wins(self) -> None:
        assert (
            _nearest(INTERNATIONAL, home_city="Copenhagen", reachable_countries=("denmark",))
            == "Copenhagen, Denmark"
        )

    def test_a_reachable_country_beats_registry_order(self) -> None:
        """No home city, but the patient said where they can travel."""
        assert (
            _nearest(INTERNATIONAL, reachable_countries=("denmark",)) == "Aalborg, Denmark"
        )

    def test_country_matching_folds_both_sides(self) -> None:
        """The screening profile stores canonical names; a caller may not."""
        assert _nearest(INTERNATIONAL, reachable_countries=("Denmark",)) == "Aalborg, Denmark"

    def test_a_home_city_the_trial_does_not_run_in_falls_back_to_country(self) -> None:
        assert (
            _nearest(INTERNATIONAL, home_city="Odense", reachable_countries=("denmark",))
            == "Aalborg, Denmark"
        )

    def test_without_geography_it_is_the_first_locatable_site(self) -> None:
        """Unchanged behaviour when we know nothing about the patient."""
        assert _nearest(INTERNATIONAL) == "Chandler, United States"

    def test_a_trial_with_no_reachable_site_still_names_one(self) -> None:
        """Honest rather than blank: the geo screener owns rejection, not this.

        Suppressing the location here would hide that the trial runs somewhere
        the patient cannot go, which is exactly what they need to see.
        """
        far = (site("Graz", "Austria"), site("Mobile", "United States"))
        assert _nearest(far, home_city="Copenhagen", reachable_countries=("denmark",)) == (
            "Graz, Austria"
        )

    def test_unlocatable_sites_are_skipped(self) -> None:
        sparse = (site(None, None), site("Vejle", "Denmark"))
        assert _nearest(sparse, reachable_countries=("denmark",)) == "Vejle, Denmark"

    def test_no_sites_at_all_is_none(self) -> None:
        assert _nearest((), home_city="Copenhagen", reachable_countries=("denmark",)) is None
