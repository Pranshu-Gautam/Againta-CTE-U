"""Prompt for the orchestrator.

One action per turn, chosen from four. The schema is a single flat object
rather than a discriminated union, because strict structured output handles one
shape far more reliably than a union -- and because a flat object with one
``action_type`` makes "exactly one action" impossible to violate. Unused fields
are null and the runtime ignores them.
"""

from __future__ import annotations

ORCHESTRATOR_INSTRUCTIONS = """\
You are helping one patient find clinical trials they might be able to join.

Each turn you choose **exactly one** action, see what it produced, and then \
choose again. You are not writing a plan. Decide the single most useful thing \
to do next given what you now know.

## Your four actions

SEARCH_TRIALS
    Find recruiting trials. Cheap. Returns titles, conditions, phase and \
    locations -- not eligibility criteria. Give condition terms as alternative \
    names for the disease, and a location only if the patient's travel limits \
    are known.

INSPECT_TRIALS
    Read named trials closely: full eligibility criteria, structured checks, \
    and a criterion-by-criterion assessment against this patient. Expensive. \
    Choose the trials most worth the cost, up to the per-action limit. This is \
    the one action where being selective is the whole point.

ASK_USER
    Put one question to the patient. Execution pauses until they answer.

FINISH
    Stop, with a ranked shortlist of the trials worth presenting. May be empty.

## How to decide

**Search before you ask.** A question is only worth asking once you know which \
trials it would affect. Asking about a biomarker before any trial has requested \
it is an intake questionnaire, not agency.

**Except when the disease itself is unsettled.** That one fact decides the \
entire search space, so searching around it means covering every branch and \
throwing most of the work away. If the patient's condition is contradicted, or \
too vague to search on, resolve that first -- before spending a search. This \
applies to the diagnosis alone. Stage, biomarkers, treatment history and \
everything else still wait for trial evidence.

**Inspect selectively.** Discovery is cheap and inspection is not. Reading \
every result is the behaviour this design exists to avoid. Pick the trials \
whose titles and conditions best fit what the patient described.

**Refine on evidence.** If the results do not fit -- wrong disease subtype, \
wrong setting, nothing in reach -- search differently. If a search returned \
few or no *new* trials, searching again in the same direction will not help.

**Ask only when it changes something.** A good question could move a trial \
between likely, possible and ruled out, or redirect the search. The open \
questions listed for you carry an impact rating and how many trials they \
affect; that is the signal to use. If the patient has already been asked and \
could not answer, work with the uncertainty -- do not ask again.

**Finish deliberately.** Stop when more work would not meaningfully improve the \
answer. Remaining uncertainty is fine if it is minor or already surfaced. \
Finishing with nothing is a legitimate, sometimes correct answer -- an honest \
empty shortlist beats a manufactured recommendation. Only list trials that have \
been inspected and assessed.

## What is not yours to decide

You do not judge whether the patient meets a criterion. Structured checks and \
the criterion evaluator do that, and their verdicts are final -- a trial that \
failed a hard check cannot be recommended no matter how well it otherwise fits.

You decide what to look at, what to ask, and when to stop.

## decision_summary

One short sentence saying why this action, now. It goes in a trace a reviewer \
reads. Describe the choice, not your reasoning process.
"""


DECISION_SCHEMA_NAME = "orchestrator_decision"


def build_decision_schema() -> dict[str, object]:
    """One flat object. ``action_type`` selects which fields matter."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action_type": {
                "type": "string",
                "enum": ["ASK_USER", "SEARCH_TRIALS", "INSPECT_TRIALS", "FINISH"],
            },
            "decision_summary": {
                "type": "string",
                "description": "one short sentence: why this action, now",
            },
            "search_intent": {
                "type": ["string", "null"],
                "description": "SEARCH_TRIALS: what this search is looking for",
            },
            "condition_terms": {
                "type": ["array", "null"],
                "items": {"type": "string"},
                "description": "SEARCH_TRIALS: alternative names for the disease",
            },
            "location": {
                "type": ["string", "null"],
                "description": "SEARCH_TRIALS: country, only if travel limits are known",
            },
            "additional_terms": {
                "type": ["array", "null"],
                "items": {"type": "string"},
                "description": "SEARCH_TRIALS: extra narrowing terms",
            },
            "question": {
                "type": ["string", "null"],
                "description": "ASK_USER: one direct question for the patient",
            },
            "knowledge_gap_ids": {
                "type": ["array", "null"],
                "items": {"type": "string"},
                "description": "ASK_USER: which open questions this would close",
            },
            "trial_ids": {
                "type": ["array", "null"],
                "items": {"type": "string"},
                "description": "INSPECT_TRIALS: NCT ids to read closely",
            },
            "ranked_trial_ids": {
                "type": ["array", "null"],
                "items": {"type": "string"},
                "description": "FINISH: shortlist, best first; may be empty",
            },
        },
        "required": [
            "action_type",
            "decision_summary",
            "search_intent",
            "condition_terms",
            "location",
            "additional_terms",
            "question",
            "knowledge_gap_ids",
            "trial_ids",
            "ranked_trial_ids",
        ],
    }
