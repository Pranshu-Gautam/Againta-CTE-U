# ADR 010 — Map to the production stack; do not mimic it

**Status:** Accepted · **Expanded in:** Phase 11

## Context

Againta's production environment involves n8n, LangGraph/LangChain,
TypeScript/Node, MCP, PostgreSQL, Redis/BullMQ, Docker, and EU-hosted
infrastructure. A candidate who knows that faces an obvious temptation: bolt
those technologies onto the assessment so the repository matches the job post.

## Decision

Demonstrate architectural compatibility through design and documentation. Add
none of them to the prototype.

Not added: n8n · LangGraph/LangChain · an MCP wrapper around a single REST API ·
PostgreSQL · Redis/BullMQ · SOAP/OData · ERP integrations · generic RAG or a
vector database · Kubernetes or cloud IaC.

Added: Docker and Compose — because they improve evaluator convenience and are
honest packaging, not simulated operations.

Every rejected technology gets a documented migration path in
[role-alignment.md](../role-alignment.md): the explicit `AgentRuntime` maps to a
LangGraph graph, the FastAPI boundary maps to a service n8n can call, in-memory
state versions map to PostgreSQL checkpoints, in-memory caches map to Redis,
synchronous inspection batches map to queue workers.

## Rationale

This is a focused one-patient prototype. Each of those technologies would add
infrastructure without adding capability, and would make the codebase harder to
read against a rubric that explicitly rewards sensible choices given the time
budget. The job post itself values judgment and the simplest reliable solution.

Knowing where PostgreSQL *would* go is a stronger signal than adding PostgreSQL
to store one in-memory session.

## Consequences

Good: the repository stays small and defensible, and the mapping table doubles
as evidence of production literacy.

Costs: a reviewer skimming for stack keywords will not find them, so the
reasoning has to be legible in the README and the docs rather than implicit.
That is a documentation obligation this decision takes on deliberately.

Revisit when: a real requirement appears — concurrency justifying a shared
cache, durability requirements justifying a database, or a reasoning graph
complex enough to benefit from a graph runtime. Then state the requirement first
and the technology second.
