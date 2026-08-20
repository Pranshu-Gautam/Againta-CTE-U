# ADR 007 — No heavyweight agent framework, no vector store

**Status:** Accepted · **Expanded in:** Phase 6

## Context

The brief permits any agent framework and asks which one was used and why.
LangGraph, LangChain, and similar runtimes would each provide a control loop,
tool dispatch, and state handling out of the box.

Separately, "add embeddings and a vector DB" is the reflex answer to any
retrieval problem.

## Decision

Neither. The control loop, action validation, budgets, progress tracking, and
termination are written directly — a few hundred readable lines with no hidden
scheduler.

No embeddings, no vector database, no generic RAG layer.

## Why no framework

The rubric evaluates agent control flow itself. A framework would move exactly
the thing being assessed behind an abstraction: every state transition, action
decision, guardrail, and termination condition should be inspectable in this
repository.

The architecture maps cleanly onto LangGraph if a production reasoning graph
ever grows enough to justify a graph runtime — see
[ADR 010](010-production-stack-mapping.md). Introducing it now would hide part of
what the assessment is trying to evaluate, and would add a dependency whose
failure modes are harder to explain than the loop it replaces.

## Why no vector store

ClinicalTrials.gov *is* the retrieval source, and its API supports the adaptive
querying the assignment specifically values. An embedding index would:

- insert a second retrieval-uncertainty layer between agent and registry;
- replace a rubric-relevant capability (the agent choosing its own queries) with
  similarity search;
- require an ingestion and freshness story for a 500,000-study registry that
  updates continuously;
- add infrastructure with no demonstrated need.

Recorded as a rejected design. Revisit only if evidence shows keyword querying
genuinely fails to surface relevant trials.

## Consequences

Good: nothing about control flow is magic. Debugging is direct. Dependencies stay
small, which keeps the container small and the build fast.

Costs: features a framework would have supplied — retries, tracing, streaming
plumbing — are written here, and are the author's to maintain and get right. If
the action surface grew well beyond four, a graph runtime would start earning
its place.
