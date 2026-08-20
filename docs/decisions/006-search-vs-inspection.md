# ADR 006 — Search and deep inspection are separate operations

**Status:** Accepted · **Expanded in:** Phases 2 and 6

## Context

The assignment asks the agent to "decide which trials are worth a closer look
and fetch their full details, rather than deep reading everything", and to pull
only the fields needed rather than carrying whole records around.

If discovery and inspection are one operation, that decision does not exist —
the system reads everything it finds, and selectivity becomes a claim rather
than a behaviour.

## Decision

Two physically distinct operations, exposed as two distinct semantic actions.

**`SEARCH_TRIALS`** fetches summary fields only: NCT ID, title, status, phase,
conditions, recruiting locations, and concise summary text where useful. Enough
to decide what is worth reading, and no more.

**`INSPECT_TRIALS`** fetches what eligibility reasoning actually needs: minimum
and maximum age, sex, healthy-volunteer status, the eligibility criteria text,
detailed locations. Behind the action: fetch, normalize, clean eligibility,
deterministic screen, semantically evaluate if warranted, generate evidence and
gaps, update canonical state.

**Discovery is cheap. Deep inspection is selective.**

Each `SearchRecord` tracks novel versus duplicate trial IDs, which is how
diminishing returns become visible: 28 novel, then 4, then 0 is a signal the
agent can act on.

## Consequences

Good: `inspection_rate = deeply_inspected / unique_discovered` becomes a real
metric of judgment rather than a ratio that is always 1. Payload size stays
small, which also serves data minimisation. The agent's selection decision is
recorded and reviewable.

Costs: two retrieval paths and two normalization surfaces in the adapter. A
trial that looked unpromising in summary is never read closely — that is the
intended trade, but it means summary field selection matters.

Enforced by: integration tests asserting the search path requests only summary
fields, and behavioral tests asserting the agent does not inspect everything it
discovers.
