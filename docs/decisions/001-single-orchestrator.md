# ADR 001 — One autonomous orchestrator, not a multi-agent system

**Status:** Accepted · **Expanded in:** Phase 6

## Context

The assignment's first rubric item is that the LLM genuinely drives control
flow. A fixed pipeline scores low regardless of polish. The obvious ways to
express "agentic" are a single loop, a planner/executor split, or a set of
cooperating agents.

## Decision

One autonomous orchestrator owns next-action selection, search intent,
candidate-selection judgment, clarification timing, and stopping judgment.

The Profile Reconciler and Eligibility Evaluator are LLM-backed but **not
agents**. They are intelligent functions with narrow inputs and structured
outputs. They cannot search, choose the next action, address the user, or end
the run.

## Alternatives considered

**Fixed pipeline** — rejected. It fails the central evaluation criterion by
construction.

**Planner/executor split** — rejected. A generated plan goes stale as soon as a
patient answers a question or a search returns something unexpected. This
problem rewards short closed-loop decisions over long-horizon planning.

**Multi-agent (patient / search / ranking / safety agents)** — rejected. It
would add state synchronisation, coordination overhead, more model calls, harder
debugging, and less obvious causal control, in exchange for nothing this
problem needs.

## Consequences

Good: one place to look when behaviour is wrong. Causality is legible. Cheaper
per run. The control loop can be explained end to end in an interview.

Costs: the orchestrator prompt and its projected context carry a lot of weight —
if the projection is poor, the agent is poor. There is no parallelism across
sub-problems.

Enforced by: a behavioral test that only one component ever emits actions, and
by the specialist services having no action surface at all.
