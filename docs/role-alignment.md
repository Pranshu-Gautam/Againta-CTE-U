# Role alignment and production-stack mapping

*Context, not a requirement.* The Againta assignment PDF is the authority on
what to build. This document explains how a deliberately framework-light
prototype maps onto Againta's production environment — and why matching stack
keywords would have made the submission worse, not better.

## What the role emphasises

Production-grade AI agents; workflow automation and integrations; a clean
boundary between workflow and reasoning layers; structured agent graphs and
state machines; tool calling, structured output, schemas, validation, error
handling; conversation memory, checkpoints, audit trails; human-in-the-loop
control; observability, evals, logs, traces; reusable components; Docker and
cloud literacy; security, auditability, GDPR, data minimisation; and practical
architecture where the simplest reliable solution beats impressive complexity.

Every one of those is visible in this prototype **through design decisions**,
not through dependencies.

## Mapping to Againta's production stack

| This assessment | Production analogue / migration path |
|---|---|
| Explicit `AgentRuntime` + orchestrator | LangGraph reasoning graph, if production complexity justifies a graph runtime |
| FastAPI reasoning-service boundary | Clean API boundary consumed by n8n or another workflow layer |
| No outer workflow engine | n8n, once the reasoning service is one step in a broader business workflow |
| `ClinicalTrialsClient` REST adapter | REST today; an MCP adapter where standardised interoperability has real value |
| In-memory `AgentState` versions | PostgreSQL-backed conversation checkpoints and durable audit trails |
| In-memory caches | Redis, when concurrency or shared-cache performance justifies it |
| Synchronous inspection batches | BullMQ / queue workers for heavy asynchronous jobs |
| Action trace + metrics + behavioral tests | Production observability and evals; LangSmith or equivalent |
| Docker / Compose local packaging | Containerised EU-hosted production infrastructure |

## Deliberately not added

n8n · LangGraph / LangChain · an MCP wrapper around a single REST API ·
PostgreSQL · Redis / BullMQ · SOAP / OData · ERP integrations · generic RAG or a
vector database · Kubernetes or cloud IaC.

The reason is the same in every case: this is a focused one-patient prototype,
and each of these would add infrastructure without adding capability. The job
post itself values judgment and the simplest reliable solution. Adding them for
résumé matching would weaken exactly the signal it was meant to send.

## Why no LangGraph specifically

The rubric evaluates agent control flow itself. A graph runtime would hide part
of what is being assessed.

> I deliberately kept the assessment runtime framework-light because the rubric
> evaluates agent control flow itself. I wanted every state transition, action
> decision, termination condition and guardrail to be inspectable. The
> architecture maps naturally to LangGraph if the production graph grows enough
> to benefit from a graph runtime, but introducing it here would hide part of
> what the assessment is trying to evaluate.

Each of the four semantic actions, the validator, the budget checks, the
duplicate detection and the termination conditions are readable in a few hundred
lines. That is the point. See [ADR 007](decisions/007-no-agent-framework.md).

## Why no embeddings, vector DB, or RAG

ClinicalTrials.gov *is* the retrieval source, and its API supports the adaptive
querying the assignment specifically values. Interposing a vector store would
add an extra retrieval-uncertainty layer between the agent and the registry,
and would replace a capability the rubric is testing — the agent choosing its
own queries — with a similarity search. Documented as a rejected design in
[ADR 007](decisions/007-no-agent-framework.md).

## What Docker is here for

Evaluator convenience and honest packaging: `docker compose up --build` and a
non-Docker path. Not a simulation of production operations. No Kubernetes, no
Terraform, no managed queues.

## The signal this is meant to send

> This candidate can turn an ambiguous real-world problem into a bounded agent
> architecture, create clean reasoning/integration boundaries, preserve state
> and evidence, add guardrails and observability, evaluate agent behavior,
> explain trade-offs, and distinguish prototype needs from production
> infrastructure.

That is a stronger signal than matching stack keywords.
