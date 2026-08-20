"""Structure the free-text ``eligibilityCriteria`` blob.

The registry gives one string that mixes inclusion and exclusion criteria
together, in whatever formatting the sponsor happened to use. This module turns
it into typed :class:`EligibilityCriterion` values so the evaluator reasons over
structure rather than over a wall of text.

Three rules govern the whole module:

**Deterministic first.** Headings and bullets are found by pattern, not by a
model. No model call happens here, and none is needed for the common shapes.

**Conservative splitting.** When a section has no recognisable item structure,
it is kept whole rather than split on sentences. One correctly-preserved
paragraph beats four confidently-wrong fragments -- a criterion cut in half can
invert its meaning.

**Original text survives.** Every criterion keeps the source text it came from,
whatever the parser decided about its type. A misclassification must never
destroy the evidence.

Text that appears before any heading, or in a blob with no headings at all, is
``UNCLASSIFIED`` with LOW confidence. It is not guessed into a bucket. Phase 5
may add an optional constrained model classifier for exactly those criteria --
see :func:`needs_model_classification`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from app.domain.common import ConfidenceLevel, new_criterion_id
from app.domain.eligibility import (
    CriterionType,
    EligibilityCriterion,
    ExtractionMethod,
)

# Headings sponsors actually use. Matched on a line of its own, tolerating
# markdown emphasis, leading hashes, and a trailing colon.
_HEADING_LINE = re.compile(
    r"""^\s*
        [#*_\s>-]*                       # markdown noise
        (?P<label>
            (?:key\s+|main\s+|principal\s+|major\s+)?
            (?P<kind>inclusion|exclusion|ineligibility|eligibility)
            (?:\s+criteria|\s+criterion)?
        )
        [#*_\s]*
        :?                               # optional colon
        \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Real records also write "Inclusion Criteria All Parts", "Exclusion Criteria
# (Cohort B)", "Inclusion Criteria - Part 1". Without these, an entire section
# falls through as unclassified, which measurably happens on live data.
#
# Widening the pattern risks reading a criterion as a heading, so the qualified
# form is deliberately hemmed in: no leading bullet (a bulleted line is a list
# item, not a heading), a short qualifier, and no sentence punctuation. A line
# like "* Meets the inclusion criteria of the parent protocol" fails all three.
_QUALIFIED_HEADING_LINE = re.compile(
    r"""^[ \t]*
        [#*_>]*[ \t]*                    # markdown emphasis, but no "- " bullet
        (?:key[ \t]+|main[ \t]+|principal[ \t]+|major[ \t]+)?
        (?P<kind>inclusion|exclusion|ineligibility|eligibility)
        [ \t]+criteri(?:a|on)
        (?P<qualifier>[^.\n]{0,40})      # short, and never a sentence
        \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)

_MAX_HEADING_LENGTH = 80
_LEADING_BULLET = re.compile(r"^\s*[-*•·–—]\s")

# A bullet or an enumerator at the start of a line.
_BULLET_LINE = re.compile(r"^\s*(?:[-*•·–—]|\(?\d{1,2}[.)]|[a-z][.)])\s+")

_MARKDOWN_NOISE = re.compile(r"[*_`]{1,3}")
_MULTI_BLANK = re.compile(r"\n{3,}")
_TRAILING_SPACE = re.compile(r"[ \t]+$", re.MULTILINE)


def normalize_criteria_text(raw: str) -> str:
    """Tidy whitespace and line endings without changing wording.

    Formatting only. No content is added, removed, or reworded -- the output is
    still the sponsor's text.
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = _TRAILING_SPACE.sub("", text)
    text = _MULTI_BLANK.sub("\n\n", text)
    return text.strip()


class _Section:
    """A run of lines under one heading (or before the first)."""

    __slots__ = ("criterion_type", "explicit_heading", "lines")

    def __init__(self, criterion_type: CriterionType, *, explicit_heading: bool) -> None:
        self.criterion_type = criterion_type
        self.explicit_heading = explicit_heading
        self.lines: list[str] = []


def _kind_to_type(kind: str) -> CriterionType:
    if kind.lower() == "inclusion":
        return CriterionType.INCLUSION
    if kind.lower() in {"exclusion", "ineligibility"}:
        return CriterionType.EXCLUSION
    # A bare "Eligibility Criteria" heading names the whole blob, not a side of
    # it. Treating it as inclusion would be a guess.
    return CriterionType.UNCLASSIFIED


def _heading_type(line: str) -> CriterionType | None:
    """Return the section type a line introduces, or None if it is not a heading."""
    match = _HEADING_LINE.match(line)
    if match is not None:
        return _kind_to_type(match.group("kind"))

    if len(line.strip()) > _MAX_HEADING_LENGTH or _LEADING_BULLET.match(line):
        return None

    qualified = _QUALIFIED_HEADING_LINE.match(line)
    if qualified is not None:
        return _kind_to_type(qualified.group("kind"))
    return None


def _split_sections(text: str) -> list[_Section]:
    sections: list[_Section] = []
    current = _Section(CriterionType.UNCLASSIFIED, explicit_heading=False)

    for line in text.split("\n"):
        heading = _heading_type(line)
        if heading is not None:
            if current.lines:
                sections.append(current)
            current = _Section(heading, explicit_heading=True)
            continue
        current.lines.append(line)

    if current.lines:
        sections.append(current)
    return sections


def _split_bulleted(lines: Iterable[str]) -> list[str]:
    """Group lines into items, treating a bullet as the start of a new item.

    Continuation lines -- wrapped text under a bullet -- join the item above
    rather than becoming items of their own.
    """
    items: list[list[str]] = []
    for line in lines:
        if not line.strip():
            continue
        if _BULLET_LINE.match(line):
            items.append([_BULLET_LINE.sub("", line, count=1).strip()])
        elif items:
            items[-1].append(line.strip())
        else:
            # Text before the first bullet in this section.
            items.append([line.strip()])
    return [" ".join(part for part in item if part).strip() for item in items]


def _split_paragraphs(lines: Iterable[str]) -> list[str]:
    paragraphs: list[str] = []
    buffer: list[str] = []
    for line in lines:
        if line.strip():
            buffer.append(line.strip())
        elif buffer:
            paragraphs.append(" ".join(buffer))
            buffer = []
    if buffer:
        paragraphs.append(" ".join(buffer))
    return paragraphs


def _section_items(section: _Section) -> tuple[list[str], ConfidenceLevel]:
    """Split one section into items, and say how much to trust the split."""
    has_bullets = any(_BULLET_LINE.match(line) for line in section.lines)

    if has_bullets:
        items = _split_bulleted(section.lines)
        confidence = ConfidenceLevel.HIGH if section.explicit_heading else ConfidenceLevel.MEDIUM
        return items, confidence

    paragraphs = _split_paragraphs(section.lines)
    if len(paragraphs) > 1:
        # Blank-line separation is a weaker signal than bullets, but it is
        # still structure the sponsor put there.
        confidence = ConfidenceLevel.MEDIUM if section.explicit_heading else ConfidenceLevel.LOW
        return paragraphs, confidence

    # One undifferentiated block. Keep it whole -- splitting on sentences here
    # is how "no prior therapy except X" becomes two contradictory criteria.
    confidence = ConfidenceLevel.MEDIUM if section.explicit_heading else ConfidenceLevel.LOW
    return paragraphs, confidence


def parse_eligibility_criteria(
    raw_text: str | None,
    *,
    id_factory: Callable[[], str] = new_criterion_id,
) -> tuple[EligibilityCriterion, ...]:
    """Split a registry eligibility blob into typed criteria.

    ``id_factory`` is injected so tests can produce stable, readable IDs.
    Returns an empty tuple for absent or blank text -- a trial that states no
    criteria has no criteria, which is different from failing to parse.
    """
    if not raw_text or not raw_text.strip():
        return ()

    text = normalize_criteria_text(raw_text)
    criteria: list[EligibilityCriterion] = []

    for section in _split_sections(text):
        items, confidence = _section_items(section)
        for item in items:
            cleaned = _MARKDOWN_NOISE.sub("", item).strip()
            if not cleaned:
                continue
            criteria.append(
                EligibilityCriterion(
                    id=id_factory(),
                    original_text=cleaned,
                    criterion_type=section.criterion_type,
                    extraction_method=ExtractionMethod.DETERMINISTIC_PARSE,
                    confidence=confidence,
                )
            )

    return tuple(criteria)


def needs_model_classification(
    criteria: Iterable[EligibilityCriterion],
) -> tuple[EligibilityCriterion, ...]:
    """Criteria the deterministic parser could not place.

    The seam for an optional constrained model classifier. Nothing calls a model
    in this phase; this identifies what would be worth sending if Phase 5 finds
    the unclassified share high enough to matter. Anything it reclassified would
    be marked ``MODEL_CLASSIFIED`` and keep its original text.
    """
    return tuple(c for c in criteria if c.criterion_type is CriterionType.UNCLASSIFIED)
