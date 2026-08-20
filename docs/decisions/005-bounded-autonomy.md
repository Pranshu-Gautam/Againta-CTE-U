# ADR 005 — Bounded autonomy and guaranteed termination

**Status:** Accepted · **Expanded in:** Phase 6

## Context

Real agency means the model can decide to keep going. Real agency also means it
can decide badly — repeat a search, chase a gap that does not matter, or never
conclude. A patient-facing system cannot loop, and a demo cannot hang.

The tempting fix is to constrain the agent until it cannot misbehave. That
destroys the thing being evaluated.

## Decision

Split the responsibility.

**The agent owns judgment and normal termination.** It decides when it has
enough to answer, what the shortlist is, and how it is ranked. `FINISH` is
explicit. An empty shortlist is a valid, sometimes correct, answer.

**The runtime owns invariants and eventual termination.** It may reject: unknown
actions, multiple actions, invalid schemas, nonexistent candidate IDs,
over-budget inspection, exact duplicate searches without meaningful state
change, and invalid finish selections. It validates `FINISH` — IDs exist, trials
were inspected, assessments exist, no duplicates, renderer has what it needs.

The runtime does **not** override valid agent judgment merely because a
different choice was available.

Budgets (starting values, tuned by behavioral tests, visible to the agent):
12 steps, 4 searches, 12 deep inspections, 4 clarifications, 6 trials per
inspection action.

Progress is measured, not assumed: facts added, conflicts resolved, gaps
resolved, novel trials found, trials inspected, assessments changed, shortlist
changed. `made_progress = any(material signal > 0)`. Repeated non-progress
injects a corrective observation telling the agent to choose a materially
different action or finish; persistent non-progress forces graceful partial
termination.

## Consequences

Good: the agent is genuinely free inside a box whose walls are explicit and
testable. Resource exhaustion degrades to a partial answer instead of a hang or
a crash. Every guard rejection is a `POLICY_REJECTION` in the trace, so a
reviewer can see the runtime working.

Costs: budgets are policy, not truth — set too tight, they cut off good
behaviour and disguise it as a limit. They need tuning against the behavioral
suite rather than intuition.

Enforced by: unit tests for cap enforcement, duplicate-search fingerprinting,
`FINISH` validation, and empty-shortlist acceptance; behavioral tests for
resource exhaustion and no-progress handling.
