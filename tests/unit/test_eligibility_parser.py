"""Deterministic structuring of the free-text eligibility blob."""

from __future__ import annotations

import itertools
from collections.abc import Callable

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.eligibility import CriterionType, ExtractionMethod
from app.trials.eligibility_parser import (
    needs_model_classification,
    normalize_criteria_text,
    parse_eligibility_criteria,
)

pytestmark = pytest.mark.unit


def sequential_ids() -> Callable[[], str]:
    """Stable, readable criterion IDs so assertions name something findable."""
    counter = itertools.count(1)
    return lambda: f"criterion_{next(counter):012x}"


def parse(text: str | None) -> tuple:
    return parse_eligibility_criteria(text, id_factory=sequential_ids())


def texts(criteria: tuple, criterion_type: CriterionType | None = None) -> list[str]:
    return [
        c.original_text
        for c in criteria
        if criterion_type is None or c.criterion_type is criterion_type
    ]


class TestAbsentText:
    @pytest.mark.parametrize("blank", [None, "", "   ", "\n\n\t"])
    def test_no_text_yields_no_criteria(self, blank: str | None) -> None:
        """A trial stating no criteria has none. That is not a parse failure."""
        assert parse(blank) == ()


class TestTheCommonShape:
    """Bulleted inclusion and exclusion sections -- most registry records."""

    BLOB = """Inclusion Criteria:

* Histologically confirmed HER2-positive breast cancer
* Completed at least one prior line of systemic therapy
* ECOG performance status 0 or 1

Exclusion Criteria:

* Known active brain metastases
* Pregnancy or breastfeeding
"""

    def test_both_sides_are_separated(self) -> None:
        criteria = parse(self.BLOB)
        assert len(texts(criteria, CriterionType.INCLUSION)) == 3
        assert len(texts(criteria, CriterionType.EXCLUSION)) == 2

    def test_nothing_is_left_unclassified(self) -> None:
        assert texts(parse(self.BLOB), CriterionType.UNCLASSIFIED) == []

    def test_bullets_under_headings_are_high_confidence(self) -> None:
        assert all(c.confidence is ConfidenceLevel.HIGH for c in parse(self.BLOB))

    def test_every_criterion_records_how_it_was_extracted(self) -> None:
        assert all(
            c.extraction_method is ExtractionMethod.DETERMINISTIC_PARSE for c in parse(self.BLOB)
        )

    def test_no_model_was_involved(self) -> None:
        assert not any(
            c.extraction_method is ExtractionMethod.MODEL_CLASSIFIED for c in parse(self.BLOB)
        )

    def test_bullet_markers_are_stripped_but_wording_is_not(self) -> None:
        assert "Pregnancy or breastfeeding" in texts(parse(self.BLOB))


class TestHeadingRecognition:
    @pytest.mark.parametrize(
        "heading",
        [
            "Inclusion Criteria:",
            "inclusion criteria",
            "INCLUSION CRITERIA:",
            "Key Inclusion Criteria:",
            "**Inclusion Criteria**",
            "## Inclusion Criteria",
            "- Inclusion Criteria:",
        ],
    )
    def test_inclusion_headings_in_their_many_forms(self, heading: str) -> None:
        criteria = parse(f"{heading}\n\n* Age 18 or older\n")
        assert texts(criteria, CriterionType.INCLUSION) == ["Age 18 or older"]

    @pytest.mark.parametrize(
        "heading", ["Exclusion Criteria:", "exclusion criteria", "Ineligibility Criteria:"]
    )
    def test_exclusion_headings_in_their_many_forms(self, heading: str) -> None:
        criteria = parse(f"{heading}\n\n* Pregnancy\n")
        assert texts(criteria, CriterionType.EXCLUSION) == ["Pregnancy"]

    def test_a_bare_eligibility_heading_names_neither_side(self) -> None:
        """"Eligibility Criteria" describes the whole blob.

        Reading it as inclusion would be a guess, and a criterion filed on the
        wrong side inverts its meaning.
        """
        criteria = parse("Eligibility Criteria:\n\n* Age 18 or older\n")
        assert texts(criteria, CriterionType.UNCLASSIFIED) == ["Age 18 or older"]

    def test_a_criterion_mentioning_inclusion_is_not_a_heading(self) -> None:
        criteria = parse(
            "Inclusion Criteria:\n\n* Meets the inclusion criteria of the parent protocol\n"
        )
        assert texts(criteria, CriterionType.INCLUSION) == [
            "Meets the inclusion criteria of the parent protocol"
        ]


class TestQualifiedHeadings:
    """Headings with a trailing qualifier, found by sampling live records.

    Without these, an entire section falls through as unclassified.
    """

    @pytest.mark.parametrize(
        "heading",
        [
            "Inclusion Criteria All Parts",
            "Inclusion Criteria (Part A)",
            "Inclusion Criteria - Cohort 1",
            "Inclusion criteria for all participants",
            "Key Inclusion Criteria (Dose Escalation)",
        ],
    )
    def test_a_qualified_inclusion_heading_is_recognised(self, heading: str) -> None:
        criteria = parse(f"{heading}\n\n* Age 18 or older\n")
        assert texts(criteria, CriterionType.INCLUSION) == ["Age 18 or older"]

    def test_a_qualified_exclusion_heading_is_recognised(self) -> None:
        criteria = parse("Exclusion Criteria (Cohort B)\n\n* Pregnancy\n")
        assert texts(criteria, CriterionType.EXCLUSION) == ["Pregnancy"]

    def test_a_bulleted_line_is_a_criterion_even_when_it_looks_like_a_heading(self) -> None:
        """A bullet means list item. That is what keeps the widening safe."""
        criteria = parse(
            "Inclusion Criteria:\n\n* Inclusion criteria of the parent study are met\n"
        )
        assert texts(criteria, CriterionType.INCLUSION) == [
            "Inclusion criteria of the parent study are met"
        ]

    def test_a_sentence_is_not_a_heading(self) -> None:
        criteria = parse(
            "Inclusion criteria must be met within 14 days of randomisation.\n\n"
            "* Age 18 or older\n"
        )
        assert texts(criteria, CriterionType.UNCLASSIFIED)

    def test_a_long_line_is_not_a_heading(self) -> None:
        long_line = "Inclusion criteria " + "and further qualifying detail " * 4
        criteria = parse(f"{long_line}\n\n* Age 18\n")
        assert texts(criteria, CriterionType.UNCLASSIFIED)


class TestConservativeSplitting:
    def test_an_undifferentiated_block_is_kept_whole(self) -> None:
        """Splitting prose on sentences is how one criterion becomes two wrong ones."""
        blob = (
            "Inclusion Criteria:\n\n"
            "Patients must have no prior systemic therapy, except that adjuvant "
            "endocrine therapy completed more than 12 months ago is permitted.\n"
        )
        criteria = parse(blob)
        assert len(criteria) == 1
        assert "except that adjuvant" in criteria[0].original_text

    def test_a_whole_block_is_lower_confidence_than_a_bulleted_one(self) -> None:
        blob = "Inclusion Criteria:\n\nPatients must have a confirmed diagnosis.\n"
        assert parse(blob)[0].confidence is ConfidenceLevel.MEDIUM

    def test_wrapped_bullet_continuations_stay_with_their_bullet(self) -> None:
        blob = (
            "Inclusion Criteria:\n\n"
            "* Age 18 years or older\n"
            "  and able to provide written informed consent\n"
            "* ECOG 0-1\n"
        )
        criteria = parse(blob)
        assert len(criteria) == 2
        assert criteria[0].original_text == (
            "Age 18 years or older and able to provide written informed consent"
        )

    def test_blank_line_separated_paragraphs_are_separate_criteria(self) -> None:
        blob = (
            "Inclusion Criteria:\n\n"
            "Confirmed diagnosis of breast cancer.\n\n"
            "Adequate organ function.\n"
        )
        assert len(parse(blob)) == 2

    @pytest.mark.parametrize("marker", ["-", "*", "•", "1.", "2)", "a."])
    def test_enumerators_and_bullets_are_both_recognised(self, marker: str) -> None:
        criteria = parse(f"Inclusion Criteria:\n\n{marker} Age 18 or older\n")
        assert texts(criteria) == ["Age 18 or older"]


class TestUnclassifiedText:
    def test_a_blob_with_no_headings_stays_unclassified(self) -> None:
        """Not guessed into a bucket. Phase 5 may classify it with a model."""
        criteria = parse("Patients must have a confirmed diagnosis and be able to attend visits.")
        assert len(criteria) == 1
        assert criteria[0].criterion_type is CriterionType.UNCLASSIFIED
        assert criteria[0].confidence is ConfidenceLevel.LOW

    def test_a_preamble_before_the_first_heading_stays_unclassified(self) -> None:
        blob = (
            "This study enrols adults at participating Danish sites.\n\n"
            "Inclusion Criteria:\n\n"
            "* Age 18 or older\n"
        )
        criteria = parse(blob)
        assert texts(criteria, CriterionType.UNCLASSIFIED) == [
            "This study enrols adults at participating Danish sites."
        ]
        assert texts(criteria, CriterionType.INCLUSION) == ["Age 18 or older"]

    def test_the_model_classification_seam_finds_exactly_those(self) -> None:
        criteria = parse(
            "Some preamble text.\n\nInclusion Criteria:\n\n* Age 18 or older\n"
        )
        candidates = needs_model_classification(criteria)
        assert [c.original_text for c in candidates] == ["Some preamble text."]

    def test_a_fully_classified_blob_needs_no_model(self) -> None:
        blob = "Inclusion Criteria:\n\n* Age 18\n\nExclusion Criteria:\n\n* Pregnancy\n"
        assert needs_model_classification(parse(blob)) == ()


class TestOriginalTextPreservation:
    def test_wording_survives_normalization(self) -> None:
        blob = "Inclusion Criteria:\r\n\r\n*   Age ≥ 18 years  \r\n"
        assert texts(parse(blob)) == ["Age ≥ 18 years"]

    def test_markdown_emphasis_is_stripped_from_the_criterion_text(self) -> None:
        criteria = parse("Inclusion Criteria:\n\n* **Confirmed** diagnosis\n")
        assert texts(criteria) == ["Confirmed diagnosis"]

    def test_clinical_symbols_are_not_mangled(self) -> None:
        criteria = parse("Inclusion Criteria:\n\n* Platelets >= 100 x 10^9/L\n")
        assert texts(criteria) == ["Platelets >= 100 x 10^9/L"]

    def test_no_criterion_is_ever_empty(self) -> None:
        criteria = parse("Inclusion Criteria:\n\n*\n* Age 18\n*   \n")
        assert all(c.original_text.strip() for c in criteria)


class TestTextNormalization:
    def test_line_endings_are_unified(self) -> None:
        assert "\r" not in normalize_criteria_text("a\r\nb\rc")

    def test_runs_of_blank_lines_collapse(self) -> None:
        assert normalize_criteria_text("a\n\n\n\n\nb") == "a\n\nb"

    def test_trailing_whitespace_goes(self) -> None:
        assert normalize_criteria_text("a   \nb\t\t") == "a\nb"

    def test_non_breaking_spaces_become_ordinary_ones(self) -> None:
        assert normalize_criteria_text("Age >= 18") == "Age >= 18"


class TestIdentifiers:
    def test_every_criterion_gets_a_distinct_id(self) -> None:
        criteria = parse(
            "Inclusion Criteria:\n\n* One\n* Two\n\nExclusion Criteria:\n\n* Three\n"
        )
        assert len({c.id for c in criteria}) == 3

    def test_the_default_id_factory_produces_valid_ids(self) -> None:
        criteria = parse_eligibility_criteria("Inclusion Criteria:\n\n* Age 18\n")
        assert criteria[0].id.startswith("criterion_")
