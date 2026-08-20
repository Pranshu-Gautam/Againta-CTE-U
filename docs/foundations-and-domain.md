# Reusable foundations vs CTE-specific domain logic

The codebase makes a visible distinction between reusable AI-system primitives
and the clinical-trials domain. The point is not to build an internal SDK — it
is to show that the bounded-agent runtime here would support a different domain
with different tools and different domain models.

Clear boundaries are sufficient. Do not extract a standalone framework package.

## Reusable agent-runtime foundations

These components should avoid importing ClinicalTrials-specific concepts where
practical.

| Component | Location | Original milestone | State |
|---|---|---|---|
| `ToolOutcome[DataT, SignalsT]` envelope | `backend/app/agent/contracts.py` | 1 | ✅ |
| Failure taxonomy (`FailureCategory`, `ToolError`) | `backend/app/agent/contracts.py` | 1 | ✅ |
| `Budget` — one named consumable limit | `backend/app/agent/contracts.py` | 1 | ✅ |
| `ProgressSignals` base | `backend/app/agent/contracts.py` | 1 | ✅ |
| `ActionRecord[ActionT]` | `backend/app/agent/contracts.py` | 1 | ✅ |
| `ActionMetrics` | `backend/app/agent/contracts.py` | 1 | ✅ |
| `StructuredModel` seam + provider adapter | `backend/app/agent/model.py` | 4 | ✅ |
| `AgentRuntime` — control loop, pause/resume, termination | `backend/app/agent/runtime.py` | 6 | ✅ |
| `StateProjector` — canonical state to decision context | `backend/app/agent/projector.py` | 6 | ✅ |
| Runtime policy validation | `backend/app/agent/validator.py` | 6 | ✅ |
| `ProgressTracker` — fingerprints, no-progress detection | `backend/app/agent/progress.py` | 6 | ✅ |
| Retry / fallback policy | `backend/app/agent/runtime.py` | 6 | ✅ |
| `ActionTrace` | `backend/app/observability/trace.py` | 6 | ✅ |
| Metrics | `backend/app/observability/metrics.py` | 6 | ✅ |
| Session store | `backend/app/repositories/session_store.py` | 8 | ✅ |

`contracts.py` and `model.py` import nothing from `app.domain`. That is checked by
`tests/unit/test_runtime_contracts.py`, which parses the module's imports —
the boundary is mechanical, not aspirational. Those tests also use a locally
defined `_ExampleSignals` rather than the CTE one, so the whole reusable layer
is exercised with no clinical concept in scope.

The small duplications between `contracts.py` and `domain/common.py` (a base
model config, a non-empty string alias) are deliberate: a shared parent module
would couple the two layers to save four lines.

## CTE-specific domain components

| Component | Location | Original milestone | State |
|---|---|---|---|
| Shared value types, prefixed ID types | `backend/app/domain/common.py` | 1 | ✅ |
| Patient facts, conflicts, knowledge gaps | `backend/app/domain/patient.py` | 1 | ✅ |
| Eligibility criteria, screening, evidence, assessments | `backend/app/domain/eligibility.py` | 1 | ✅ |
| Trial summaries, candidate lifecycle, search records | `backend/app/domain/trial.py` | 1 | ✅ |
| Four-action orchestrator surface | `backend/app/domain/actions.py` | 1 | ✅ |
| Canonical `AgentState`, budgets, progress, completion | `backend/app/domain/state.py` | 1 | ✅ |
| ClinicalTrials.gov client | `backend/app/trials/client.py` | 2 | ✅ |
| Trial normalizer | `backend/app/trials/normalizer.py` | 2 | ✅ |
| Eligibility text parser | `backend/app/trials/eligibility_parser.py` | 2 | ✅ |
| Deterministic clinical / travel screening | `backend/app/eligibility/deterministic.py` | 3 | ✅ |
| Shared screening concept names | `backend/app/domain/concepts.py` | 3 | ✅ |
| Profile Reconciler | `backend/app/patient/reconciler.py` | 4 | ✅ |
| Profile patch + atomic application | `backend/app/patient/patch.py` | 4 | ✅ |
| Reconciler prompt | `backend/app/agent/prompts/reconciler.py` | 4 | ✅ |
| Eligibility Evaluator | `backend/app/eligibility/evaluator.py` | 5 | ✅ |
| Assessment invalidation | `backend/app/eligibility/invalidation.py` | 5 | ✅ |
| Evaluator prompt | `backend/app/agent/prompts/evaluator.py` | 5 | ✅ |
| Orchestrator (the one autonomous component) | `backend/app/agent/orchestrator.py` | 6 | ✅ |
| CTE action executor | `backend/app/agent/executor.py` | 6 | ✅ |
| Orchestrator prompt | `backend/app/agent/prompts/orchestrator.py` | 6 | ✅ |
| Patient result renderer | `backend/app/rendering/result_renderer.py` | 8 | ✅ |
| Composition root | `backend/app/composition.py` | 8 | ✅ |
| Typed configuration | `backend/app/config.py` | 8 | ✅ |
| HTTP transport + public DTOs | `backend/app/api/` | 8 | ✅ |
| Patient interface + demo view | `frontend/src/` | 9 | ✅ |
| CTE prompts | `backend/app/agent/prompts/` | 4, 5, 6 | — |
| CTE evaluation fixtures | `tests/fixtures/`, `demo/fixtures/` | 1 onward | ✅ |

### Which way the dependency runs

`domain/state.py` imports `agent/contracts.py` — composing `Budget` into
`AgentResourceBudget`, and `ProgressSignals` into `CteProgressSignals`. That
direction is correct: domain code may build on reusable foundations. The
reverse never happens.

Within the domain the layering is also one-way, so there are no cycles:

```text
common ──> patient
common ──> eligibility ──> trial ──> actions
                                       │
   (all of the above) + contracts ──> state
```

`eligibility.py` never imports `trial.py`. That is why `GeographyMatch`
snapshots the city and country it found instead of holding a `TrialLocation`
reference — a finding should record what it found, not point into a mutable
candidate.

### The one deliberate exception

`agent/executor.py` is CTE-specific and lives inside `agent/`. It is the seam
where the domain-agnostic loop meets real tools, and it is listed with the
domain components above rather than the foundations. The runtime depends on the
`ActionExecutor` protocol, never on this class, so the loop itself stays free of
clinical concepts — swapping the registry for another data source means writing
a new executor, not touching `runtime.py`.

## Transport and storage

`backend/app/api/` is a thin FastAPI surface: it translates HTTP to runtime
calls and back. No agent logic, no model calls, no domain decisions live in
endpoint handlers.

`backend/app/repositories/session_store.py` holds sessions in memory. There is
no production database.

## Where the boundary shows up

- **Package structure** — the tables above.
- **Documentation** — this file and [architecture.md](architecture.md).
- **Tests** — runtime invariants (one action per cycle, budgets, duplicate
  detection, progress) are testable without any clinical concept in scope.
- **Presentation** — the runtime is described as domain-agnostic; the CTE parts
  are described as what makes it a clinical-trials product.

## The test that keeps this honest

If swapping ClinicalTrials.gov for a different registry, with different domain
models and different tools, would require editing anything in the "reusable"
table, the boundary has leaked.
