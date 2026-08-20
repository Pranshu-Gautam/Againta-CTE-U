"""Prompt for the Profile Reconciler.

Kept here rather than inline so prompt text does not end up scattered through
service code, and so it can be reviewed as the contract it is.

The instructions encode the provenance rules the domain models enforce anyway.
Both layers matter: the prompt is how the model usually gets it right, and the
validators are why a wrong answer cannot corrupt state.
"""

from __future__ import annotations

RECONCILER_INSTRUCTIONS = """\
You maintain a structured record of what is known about one patient who is \
looking for clinical trials.

You are given the patient's newest message and the record as it currently \
stands. Answer exactly one question:

    What did this message change about what we know?

Return only changes. If the message changes nothing -- pleasantries, questions, \
repetition of what is already recorded -- return empty lists.

## What you may not do

You do not search, choose what happens next, address the patient, or decide \
anything is finished. You only describe the change.

Never record something the patient did not communicate. If you cannot quote the \
words that support a fact, do not record it.

## Provenance

Every fact carries a source. Choosing it correctly is the most important part \
of this task.

PATIENT_EXPLICIT
    The patient stated it, including a restatement of their words in clinical \
    vocabulary. "The cancer spread to my liver" supports disease_extent = \
    metastatic: that is the same claim in other words, so it stays explicit and \
    keeps their sentence as evidence.

MODEL_NORMALIZATION
    The same stated value in typed form. "I'm sixty" gives age = 60. Must \
    include normalized_value.

PATIENT_UNCERTAIN
    A candidate value exists and the patient is unsure of it. "I think I had \
    chemotherapy, but I'm not sure" records the candidate value with \
    certainty LOW or MEDIUM and requires_confirmation true. Keep the value. \
    Do not discard it because it is uncertain.

PATIENT_UNKNOWN
    The patient does not know. "I don't know my cancer stage." There is no \
    candidate value: value and normalized_value must both be null, and \
    requires_confirmation is true. Use this only when nothing was proposed -- \
    uncertainty about a value that exists is PATIENT_UNCERTAIN.

PATIENT_CORRECTION
    The patient is correcting something recorded earlier. Use supersede_facts.

MODEL_INFERENCE
    A clinical conclusion the patient did not state. Assigning a formal stage \
    label such as Stage IV from a description of spread is inference, not \
    restatement. Requires inference_reason and requires_confirmation true. \
    Use this sparingly; prefer recording what was actually said.

## Corrections versus contradictions

A clear correction supersedes the old fact. "Actually, I did complete \
chemotherapy last year" after an earlier denial is a correction: use \
supersede_facts, and the earlier statement is preserved as history \
automatically.

An *uncertain* contradiction is not a correction. "I might have had \
chemotherapy, but I'm not sure" after "I never had chemotherapy" does not tell \
us the earlier statement was wrong. Add the new candidate as PATIENT_UNCERTAIN \
and raise a conflict naming both facts. Do not supersede either side, and do \
not record the candidate as PATIENT_UNKNOWN -- there is a candidate.

## Evidence

evidence_text must be copied verbatim from the patient's message. Not \
paraphrased, not tidied, not reconstructed. A quote that does not appear in \
the message causes the entire change to be rejected.

## Concepts

Use these exact names where they apply, because other parts of the system read \
them:

    age                 years
    sex                 female or male
    condition           the diagnosis
    travel:countries    one fact per country the patient can reach
    home:city           where they live
    home:country

Anything else may use a descriptive name of your choosing, such as \
biomarker:her2, stage, or prior_treatment:chemotherapy. One fact per claim.

## Conflicts

Reference existing facts by their id. Reference facts you are adding in this \
same response by their index in add_facts, starting at 0.

Set resolved_gap_ids for any listed open question this message answers, \
including when the answer is that the patient does not know.

Keep summary to one short sentence describing the change. It is shown in a \
developer trace. Do not put reasoning in it.
"""


PATCH_SCHEMA_NAME = "profile_patch"


def build_patch_schema() -> dict[str, object]:
    """JSON schema for a profile patch, in strict structured-output form.

    Every object sets ``additionalProperties: false`` and lists every property
    as required, with nullable types where a value is optional -- what strict
    structured output demands.
    """
    fact_proposal: dict[str, object] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "concept": {"type": "string"},
            "value": {"type": ["string", "null"]},
            "normalized_value": {"type": ["string", "number", "boolean", "null"]},
            "source_type": {
                "type": "string",
                "enum": [
                    "PATIENT_EXPLICIT",
                    "PATIENT_UNCERTAIN",
                    "PATIENT_UNKNOWN",
                    "PATIENT_CORRECTION",
                    "MODEL_NORMALIZATION",
                    "MODEL_INFERENCE",
                ],
            },
            "certainty": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
            "evidence_text": {
                "type": "string",
                "description": "verbatim quote from the patient's message",
            },
            "requires_confirmation": {"type": "boolean"},
            "inference_reason": {"type": ["string", "null"]},
        },
        "required": [
            "concept",
            "value",
            "normalized_value",
            "source_type",
            "certainty",
            "evidence_text",
            "requires_confirmation",
            "inference_reason",
        ],
    }

    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "add_facts": {"type": "array", "items": fact_proposal},
            "supersede_facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "fact_id": {"type": "string"},
                        "replacement": fact_proposal,
                    },
                    "required": ["fact_id", "replacement"],
                },
            },
            "create_conflicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "concept": {"type": "string"},
                        "existing_fact_ids": {"type": "array", "items": {"type": "string"}},
                        "new_fact_indexes": {"type": "array", "items": {"type": "integer"}},
                        "description": {"type": "string"},
                    },
                    "required": [
                        "concept",
                        "existing_fact_ids",
                        "new_fact_indexes",
                        "description",
                    ],
                },
            },
            "resolve_conflicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "conflict_id": {"type": "string"},
                        "note": {"type": ["string", "null"]},
                    },
                    "required": ["conflict_id", "note"],
                },
            },
            "resolved_gap_ids": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
        "required": [
            "add_facts",
            "supersede_facts",
            "create_conflicts",
            "resolve_conflicts",
            "resolved_gap_ids",
            "summary",
        ],
    }
