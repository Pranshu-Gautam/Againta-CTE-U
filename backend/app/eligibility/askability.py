"""Which knowledge gaps are worth putting to the patient.

A criterion the evaluator could not decide is a genuine gap in the evidence.
That does not make it a good question. Asking a 64-year-old postmenopausal
woman to confirm she is not pregnant is technically an open criterion and
obviously the wrong thing to say to her -- it reads as though nothing she
already told us was heard.

Prompt wording was tried first and did not hold: across live runs the model
sometimes marked such criteria NOT_APPLICABLE and sometimes UNKNOWN. A question
a patient sees is not somewhere to accept "sometimes", so the rule is
deterministic and lives here, in the runtime, alongside the other invariants
the agent is not allowed to violate.

**What this does not do.** It does not decide the criterion. Suppressing a
question is not evidence, so the criterion stays UNKNOWN and still appears
under "what still needs confirming" on the trial card. The study team is the
one that resolves it. All that changes is that we stop asking the patient a
question their own answers already settle.

Kept deliberately small and explicit. This is not a place for general clinical
inference -- each rule states the facts it relies on and is defensible on its
own.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.domain.patient import PatientFact, PatientProfile

PREGNANCY_TERMS = (
    "pregnan",
    "breastfeed",
    "breast-feed",
    "lactat",
    "childbearing",
    "child-bearing",
    "contracept",
    "birth control",
)
"""Substrings that mark a gap as being about pregnancy or its prevention."""

POSTMENOPAUSAL_MARKERS = ("postmenopaus", "post-menopaus", "post menopaus")

SURGICAL_MARKERS = ("hysterectomy", "oophorectomy", "bilateral salpingo")


def _text_of(fact: PatientFact) -> str:
    return f"{fact.concept} {fact.value or ''}".lower()


def _says_postmenopausal(facts: Iterable[PatientFact]) -> bool:
    """True when the patient's own facts establish menopause has completed.

    ``premenopausal`` and ``perimenopausal`` both contain ``menopaus``, so the
    match is on the full ``postmenopaus`` stem, and a fact that also mentions a
    pre- or peri- state is not treated as settling anything.
    """
    for fact in facts:
        text = _text_of(fact)
        if "premenopaus" in text or "perimenopaus" in text or "pre-menopaus" in text:
            continue
        if any(marker in text for marker in POSTMENOPAUSAL_MARKERS):
            return True
        if any(marker in text for marker in SURGICAL_MARKERS):
            return True
    return False


def _says_male(facts: Iterable[PatientFact]) -> bool:
    for fact in facts:
        if fact.concept.lower() not in {"sex", "biological sex", "sex at birth"}:
            continue
        value = (fact.value or "").strip().lower()
        if value in {"male", "m"}:
            return True
    return False


def suppression_reason(concept: str, question: str | None, profile: PatientProfile) -> str | None:
    """Why this gap must not be asked, or ``None`` if asking is fine.

    The reason is returned rather than a bare boolean so the developer view can
    show that a question was withheld and on what grounds, instead of the gap
    quietly vanishing.
    """
    text = f"{concept} {question or ''}".lower()
    if not any(term in text for term in PREGNANCY_TERMS):
        return None

    facts = profile.active_facts()
    if _says_male(facts):
        return "the patient's recorded sex already settles this"
    if _says_postmenopausal(facts):
        return "the patient already told us they are postmenopausal"
    return None


__all__ = ["suppression_reason"]
