# ADR 003 — Provenance-backed canonical patient state

**Status:** Accepted · **Expanded in:** Phases 1 and 4

## Context

The natural way to model a patient is a dictionary: `{age: 60, sex: "female",
her2: null}`. It is also wrong for this problem. It cannot distinguish "the
patient said 60" from "we inferred 60", cannot represent "I think I'm HER2
positive, but I'm not sure", loses the earlier statement when a patient corrects
themselves, and turns a contradiction into a silent overwrite.

Every one of those distinctions changes what the agent should do next.

## Decision

The canonical `AgentState` is the source of truth — not the model's context
window — and `state_version` increments on every meaningful change.

Each `PatientFact` carries: concept, value, normalized value, `source_type`
(`PATIENT_EXPLICIT` / `PATIENT_UNCERTAIN` / `PATIENT_CORRECTION` /
`MODEL_NORMALIZATION` / `MODEL_INFERENCE`), `certainty` (`HIGH` / `MEDIUM` /
`LOW` — coarse categories, no fake probabilities), `status` (`ACTIVE` /
`SUPERSEDED` / `CONFLICTING`), evidence text, `requires_confirmation`, source
message ID, `supersedes_fact_id`, and creation step.

The normalization/inference line: "I'm sixty" produces `age=60` by
normalization. "The cancer spread to my liver" produces `metastatic=true` by
inference, and is marked as such.

Corrections supersede and keep the old fact visible. Ambiguous contradictions
create a conflict and preserve both statements. Unknowns stay unknown — no
silent inference of biomarkers, stage, treatments, performance status, or labs.

Missing information is modelled as a first-class `KnowledgeGap` with impact and
affected trial IDs, not as a null field.

## Consequences

Good: the agent can reason about *what kind* of uncertainty it faces. Assessments
record `evaluated_against_profile_version` and the fact IDs they used, so a
correction can selectively invalidate exactly what depended on it. The UI can
show the patient what was assumed and let them fix it.

Costs: more model code than a dict, and the reconciler has to be good at a
subtle task. Selective invalidation needs dependency tracking to be worth it.

Enforced by: unit tests for supersession, contradiction preservation, unknown
handling, profile version increments, and stale-assessment detection.
