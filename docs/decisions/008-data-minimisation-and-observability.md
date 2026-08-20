# ADR 008 — Data minimisation and observability boundaries

**Status:** Accepted · **Expanded in:** Phases 6 and 10

## Context

This system handles health information and needs to be debuggable. Those pull in
opposite directions. The easy version of observability logs everything: full
patient messages, complete prompts, raw model responses. The easy version of
privacy logs nothing useful.

There is also a specific trap with reasoning models: exposing chain-of-thought
looks like transparency and is not — it is unreviewed, unstable text that may
contain reasoning the system never acted on.

## Decision

**Minimise at every boundary.** Each component receives only what its job
requires: the Profile Reconciler gets the new message and relevant profile
context, not trials or budgets; the Eligibility Evaluator gets one trial's
criteria and the patient facts relevant to it, not other candidates or the
conversation; the orchestrator gets a projected decision context, not raw
canonical state; the patient UI gets patient-safe view models, not internals.

**Log identifiers, not content.** Ordinary structured logs carry session ID,
state version, action type, NCT IDs, fact IDs, counts, timings, and failure
category. They avoid full patient messages, long criteria blobs, prompts, raw
model responses containing patient details, and secrets.

**Never store or display private chain-of-thought.** Observability comes from
`decision_summary` and `search_intent` — concise structured explanations the
agent writes deliberately for the record, which are outputs rather than a window
into hidden reasoning.

**Audit through structure.** State versions, fact provenance, `ActionRecord`,
`SearchRecord`, `EligibilityEvidence`, deterministic screening results, and
model/config identifiers together make a run reconstructable. A JSON run
snapshot exports all of it for a synthetic run.

Developer/demo views showing an explicitly requested live session are a scoped
exception to the logging rule, and are distinct from durable logging.

## Consequences

Good: minimisation makes every component independently testable and its failures
locally diagnosable — the privacy property and the engineering property are the
same property. Traces stay readable because they are summaries, not transcripts.

Costs: debugging occasionally requires reproducing a case rather than reading a
log line. The trace depends on the agent writing honest decision summaries,
which is a prompt-quality concern, not a structural guarantee.

This is privacy-by-design, **not** a claim of GDPR compliance. See
[privacy-and-human-control.md](../privacy-and-human-control.md).
