# Architecture decision records

Each ADR records one decision, why it was taken, and what it costs. They are
short on purpose — an ADR nobody rereads is worse than no ADR.

Status of all ten: **Accepted**. The architecture was frozen before
implementation began (see `../reference/master-implementation-spec.md`). Each
record is expanded with implementation evidence in the phase that builds it, and
reviewed in Phase 11.

| # | Decision | Expanded in |
|---|---|---|
| [001](001-single-orchestrator.md) | One autonomous orchestrator, not a multi-agent system | Phase 6 |
| [002](002-one-action-per-cycle.md) | Exactly one semantic action per control cycle | Phase 6 |
| [003](003-provenance-backed-state.md) | Provenance-backed canonical patient state | Phase 1, 4 |
| [004](004-hybrid-eligibility.md) | Deterministic screening before semantic evaluation | Phase 3, 5 |
| [005](005-bounded-autonomy.md) | Bounded autonomy and guaranteed termination | Phase 6 |
| [006](006-search-vs-inspection.md) | Search and deep inspection are separate operations | Phase 2, 6 |
| [007](007-no-agent-framework.md) | No heavyweight agent framework, no vector store | Phase 6 |
| [008](008-data-minimisation-and-observability.md) | Data minimisation and observability boundaries | Phase 6, 10 |
| [009](009-foundations-vs-domain.md) | Reusable runtime foundations separated from CTE domain logic | All |
| [010](010-production-stack-mapping.md) | Map to the production stack; do not mimic it | Phase 11 |

## Changing one of these

These are architecture invariants, not preferences. If implementation evidence
contradicts one, the correct move is to state the conflict, propose the smallest
correction, and get explicit approval before changing it — not to drift.
