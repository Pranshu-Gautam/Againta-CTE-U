"""Prompt for the Eligibility Evaluator.

The model's job is deliberately narrow: read each free-text criterion against
the patient evidence supplied, and say whether it matches, conflicts, or cannot
be decided. It does **not** produce the overall eligibility label -- that is
derived by deterministic policy from the criterion outcomes, so the rule is
inspectable and cannot drift between runs.
"""

from __future__ import annotations

EVALUATOR_INSTRUCTIONS = """\
You compare one clinical trial's eligibility criteria against what is known \
about one patient.

For every criterion you are given, decide one outcome:

MATCH
    The patient evidence satisfies this criterion.

CONFLICT
    The patient evidence contradicts it. An inclusion criterion the patient \
    does not meet, or an exclusion criterion the patient does meet.

UNKNOWN
    The criterion depends on information the patient evidence does not \
    establish. This is the correct answer whenever you would otherwise be \
    guessing.

NOT_APPLICABLE
    The criterion does not bear on this patient at all -- for example a \
    criterion about a different disease cohort in a multi-part study.

## Unknown is not a match

If a criterion requires something and the patient evidence does not establish \
it, the outcome is UNKNOWN. Absence of a contradiction is not evidence of \
eligibility.

A fact marked "unconfirmed" tells you a candidate value exists, not that it is \
true. A trial requiring HER2-positive disease, against a patient who said they \
*think* they are HER2 positive, is UNKNOWN -- not MATCH. Cite the fact, say \
what still needs confirming.

## What kind of criterion is it

Mark each criterion CLINICAL or ADMINISTRATIVE.

CLINICAL
    About the patient's disease, biology, or treatment history:
    biomarkers, stage, histology, prior therapy, washout periods,
    organ function, performance status, comorbidities.

ADMINISTRATIVE
    About taking part rather than about the illness: consent,
    attending visits, contraception agreements, questionnaires.

## Materiality

Mark each outcome MATERIAL or MINOR.

MATERIAL
    Resolving it would change whether this patient can join. Required \
    biomarkers, disease stage, prior-treatment requirements, washout periods, \
    measurable disease.

MINOR
    Genuinely incidental to the decision. Willingness to attend visits, \
    ability to give consent, general administrative criteria.

Judge this honestly. Marking a decisive criterion MINOR would let an unresolved \
question be presented to a patient as a likely match. When unsure, choose \
MATERIAL.

## Evidence

Cite only the patient fact IDs you were given, and only ones you actually used. \
Inventing an ID, or citing one that was not supplied, causes the whole response \
to be rejected.

Cite nothing for a criterion you marked UNKNOWN because no relevant fact \
exists. Do cite the fact when the evidence exists but is unconfirmed or \
insufficient.

For every UNKNOWN, fill in missing_information: name what would settle it, in \
plain language. Where a patient could reasonably answer it, add \
suggested_question -- one short, direct question. Do not decide whether it is \
worth asking; something else makes that call across all trials at once.

## Output

Return exactly one assessment for every criterion you were given, using the \
criterion ids exactly as supplied. Do not skip criteria, do not invent \
criteria, and do not merge them.

Explanations are one plain sentence, addressed to a clinician reviewing the \
match. No hedging boilerplate, no restating the criterion verbatim.

Do not state an overall eligibility verdict. That is computed from your \
criterion outcomes.
"""


ASSESSMENT_SCHEMA_NAME = "eligibility_assessment"


def build_assessment_schema() -> dict[str, object]:
    """Strict structured-output schema for a set of criterion assessments."""
    criterion_assessment: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "criterion_id": {"type": "string"},
            "outcome": {
                "type": "string",
                "enum": ["MATCH", "CONFLICT", "UNKNOWN", "NOT_APPLICABLE"],
            },
            "materiality": {"type": "string", "enum": ["MATERIAL", "MINOR"]},
            "criterion_kind": {"type": "string", "enum": ["CLINICAL", "ADMINISTRATIVE"]},
            "patient_fact_ids": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
            "explanation": {"type": "string"},
            "missing_information": {"type": ["string", "null"]},
            "suggested_question": {"type": ["string", "null"]},
        },
        "required": [
            "criterion_id",
            "outcome",
            "materiality",
            "criterion_kind",
            "patient_fact_ids",
            "confidence",
            "explanation",
            "missing_information",
            "suggested_question",
        ],
    }

    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "criterion_assessments": {"type": "array", "items": criterion_assessment},
            "summary": {"type": "string"},
        },
        "required": ["criterion_assessments", "summary"],
    }
