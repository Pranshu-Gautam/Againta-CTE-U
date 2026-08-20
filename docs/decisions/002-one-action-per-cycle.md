# ADR 002 — Exactly one semantic action per control cycle

**Status:** Accepted · **Expanded in:** Phase 6

## Context

An agent that emits several actions at once looks efficient and is, in practice,
a disguised pipeline: it commits to a sequence before seeing any of the results.
The whole question the assignment asks — does the model *react* to what it
learns — becomes unanswerable.

## Decision

Each orchestrator turn selects exactly one action from `ASK_USER`,
`SEARCH_TRIALS`, `INSPECT_TRIALS`, `FINISH`, and must observe the result before
choosing again.

`state -> decision -> action -> observation -> updated state -> decision`

**Batching mechanical work inside one semantic action is allowed.** Inspecting
six trial IDs in one `INSPECT_TRIALS` is one semantic action — the agent decided
once, on evidence it had, which trials were worth reading. Choosing search *and*
inspect *and* finish in one turn is not.

## Enforcement

Where the model API supports it: require action selection, disable parallel tool
calls. If multiple actions come back anyway: reject, return a concise corrective
observation, request one valid action, bounded retries only (2), then graceful
partial termination.

## Consequences

Good: every decision is conditioned on real observations. The action trace reads
as a genuine decision history. Adaptive behaviour becomes testable — different
patient states must produce different trajectories.

Costs: more model calls than a batching design, and more latency. Both are
acceptable, and both are visible in the metrics rather than hidden.

Enforced by: a unit test asserting one action per cycle, and a validator that
rejects multi-action output.
