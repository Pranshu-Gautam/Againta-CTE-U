# ADR 009 — Reusable runtime foundations separated from CTE domain logic

**Status:** Accepted · **Expanded in:** all phases

## Context

Two failure modes bracket this decision. One is the one-off script: agent loop,
clinical concepts, and API calls tangled together, useful exactly once. The
other is premature framework extraction: a generic agent SDK built for one
consumer, with abstractions justified by imagined future domains.

## Decision

Keep a visible boundary; do not extract a package.

**Reusable foundations** — agent runtime, state projector, action schemas and
validator, policy guards, resource budgets, progress tracking, `ToolOutcome`
envelope, failure taxonomy, action trace, metrics, structured output validation,
retry policy. These avoid importing ClinicalTrials-specific concepts where
practical.

**CTE domain** — patient clinical concepts, ClinicalTrials.gov adapter, trial
normalizer, eligibility parser, deterministic screening, semantic evaluator,
result renderer, CTE prompts and fixtures.

The split shows up in package structure, documentation, tests, and the final
presentation. Full mapping in
[foundations-and-domain.md](../foundations-and-domain.md).

## The test that keeps it honest

If swapping ClinicalTrials.gov for a different registry — different domain
models, different tools — required editing anything in the reusable set, the
boundary has leaked.

Practically: runtime invariants (one action per cycle, budget enforcement,
duplicate detection, progress) must be testable with no clinical concept in
scope.

## Consequences

Good: it demonstrates that the bounded-agent runtime here is a reusable
foundation rather than a one-off, which is what the role values. It also
improves testability directly, since runtime tests need no medical fixtures.

Costs: the boundary needs occasional discipline — the tempting shortcut is
always a clinical special case inside the runtime. Some indirection exists that
a single-purpose script would not need.

Explicitly **not** doing: a standalone package, a plugin system, or abstract base
classes for hypothetical second domains. Clear boundaries are sufficient.
