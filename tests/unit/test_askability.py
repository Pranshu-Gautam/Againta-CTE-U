"""The rule that stops the agent asking a question the patient already answered.

Driven by a live defect: a 64-year-old who had said she was postmenopausal was
asked to confirm she was not pregnant. The tests below fix the behaviour in
both directions -- the absurd question is withheld, and a question that is
genuinely still open is not.
"""

from __future__ import annotations

import pytest
from app.domain.common import ConfidenceLevel
from app.domain.patient import FactSource, PatientFact, PatientProfile
from app.eligibility.askability import suppression_reason

from tests.fixtures.builders import fact_id, turn_id


def profile(*pairs: tuple[str, str]) -> PatientProfile:
    built = PatientProfile()
    for index, (concept, value) in enumerate(pairs):
        built.add_fact(
            PatientFact(
                id=fact_id(index + 1),
                concept=concept,
                value=value,
                source_type=FactSource.PATIENT_EXPLICIT,
                certainty=ConfidenceLevel.HIGH,
                evidence_text=value,
                source_message_id=turn_id(1),
                created_at_step=0,
            )
        )
    return built


PREGNANCY_QUESTION = "Are you currently pregnant or breastfeeding?"


class TestQuestionsThePatientAlreadyAnswered:
    def test_postmenopausal_suppresses_the_pregnancy_question(self) -> None:
        reason = suppression_reason(
            "pregnancy status",
            PREGNANCY_QUESTION,
            profile(("menopausal status", "postmenopausal")),
        )
        assert reason is not None
        assert "postmenopausal" in reason

    def test_male_sex_suppresses_the_pregnancy_question(self) -> None:
        reason = suppression_reason(
            "pregnancy status", PREGNANCY_QUESTION, profile(("sex", "male"))
        )
        assert reason is not None

    @pytest.mark.parametrize(
        "value",
        ["bilateral salpingo-oophorectomy", "hysterectomy with oophorectomy"],
    )
    def test_surgical_menopause_counts(self, value: str) -> None:
        assert (
            suppression_reason(
                "contraception", "Will you use contraception?", profile(("prior surgery", value))
            )
            is not None
        )

    @pytest.mark.parametrize(
        "concept,question",
        [
            ("pregnancy status", PREGNANCY_QUESTION),
            ("breastfeeding", "Are you breastfeeding?"),
            ("contraception", "Will you agree to use birth control?"),
            ("childbearing potential", "Are you of childbearing potential?"),
        ],
    )
    def test_the_whole_family_of_questions_is_covered(self, concept: str, question: str) -> None:
        assert (
            suppression_reason(concept, question, profile(("menopausal status", "postmenopausal")))
            is not None
        )


class TestQuestionsThatMustStillBeAsked:
    def test_a_premenopausal_patient_is_still_asked(self) -> None:
        assert (
            suppression_reason(
                "pregnancy status",
                PREGNANCY_QUESTION,
                profile(("menopausal status", "premenopausal")),
            )
            is None
        )

    def test_perimenopausal_is_not_postmenopausal(self) -> None:
        assert (
            suppression_reason(
                "pregnancy status",
                PREGNANCY_QUESTION,
                profile(("menopausal status", "perimenopausal")),
            )
            is None
        )

    def test_an_unknown_menopausal_status_is_still_asked(self) -> None:
        assert (
            suppression_reason("pregnancy status", PREGNANCY_QUESTION, profile(("age", "34")))
            is None
        )

    def test_unrelated_gaps_are_never_touched(self) -> None:
        assert (
            suppression_reason(
                "HER2 status",
                "Do you know your HER2 receptor status?",
                profile(("menopausal status", "postmenopausal")),
            )
            is None
        )

    def test_age_alone_does_not_settle_it(self) -> None:
        """Being 64 is not the same as having said menopause is complete.

        The rule relies on what the patient stated, not on an inference from
        their age -- which is the difference between a runtime invariant and a
        clinical judgement the runtime has no business making.
        """
        assert (
            suppression_reason("pregnancy status", PREGNANCY_QUESTION, profile(("age", "64")))
            is None
        )
