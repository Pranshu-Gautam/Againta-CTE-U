# Architecture

This document describes the architecture implemented by the current source
tree. The files under [`reference/`](reference/README.md) preserve the original
assignment and historical design record; when documentation and code differ,
the source and executable tests are authoritative for current behavior.

## The problem shape

A patient describes their situation in natural language. The description is
incomplete, sometimes uncertain, sometimes self-contradictory, and rarely uses
the vocabulary the registry uses. ClinicalTrials.gov holds the answer, but its
eligibility rules live half in structured fields and half in one free-text blob.

`messy patient conversation + messy registry eligibility data -> safe, explainable, ranked candidate shortlist`

## Four principles

1. **Agent owns judgment. Runtime owns invariants.**
2. **Canonical state owns truth. The model receives only decision-relevant projections.**
3. **Agent decides normal termination. Runtime guarantees eventual termination.**
4. **Unknown is evidence of uncertainty, not evidence of eligibility.**

## Control flow

```text
Patient
  |
  v
Next.js Patient UI
  |
  v
FastAPI Transport (thin)
  |
  v
Profile Reconciler  ---> Canonical Agent State
                           |
                           v
                     State Projector
                           |
                           v
                    Orchestrator LLM
                           |
        +------------------+-------------------+
        |                  |                   |
        v                  v                   v
    ASK_USER         SEARCH_TRIALS       INSPECT_TRIALS
                                               |
                                               v
                                      ClinicalTrials client
                                               |
                                               v
                                         Trial normalizer
                                               |
                                               v
                                       Eligibility parser
                                               |
                                               v
                                     Deterministic screener
                                        |             |
                                  hard fail      pass/unknown
                                        |             |
                                        |             v
                                        |     Eligibility evaluator
                                        |             |
                                        +-------> evidence/gaps
                                               |
                                               v
                                        Canonical State
                                               |
                                               v
                                          loop / FINISH
                                               |
                                               v
                                        Result renderer
                                               |
                                               v
                                            Patient
```

## One orchestrator, one action per cycle

There is exactly one autonomous component. Each turn it selects exactly one
semantic action from:

- `ASK_USER` — pauses execution until the patient answers
- `SEARCH_TRIALS` — discovery, summary fields only
- `INSPECT_TRIALS` — selective deep retrieval and evaluation
- `FINISH` — explicit termination with a ranked shortlist

It must observe the result before choosing again:

`state -> decision -> action -> observation -> updated state -> decision`

Batching *mechanical* work inside one semantic action is allowed — inspecting
six trial IDs in one `INSPECT_TRIALS` is one action. Choosing search *and*
inspect *and* finish in one turn is not.

The Profile Reconciler and the Eligibility Evaluator use LLMs but are **not**
agents. They are intelligent functions with narrow inputs and structured
outputs. They cannot search, choose the next action, address the user, or end
the run.

Why not a planner/executor split, or multiple agents: a generated plan goes
stale the moment a patient answers a question or a search returns something
unexpected. This problem rewards short closed-loop decisions over long-horizon
planning, and multi-agent designs would add state synchronisation, coordination
overhead, extra model calls, and harder debugging for no gain here. See
[ADR 001](decisions/001-single-orchestrator.md).

## Canonical state

The model is not the system's memory. `AgentState` is the source of truth, and
every meaningful change increments `state_version`.

```text
AgentState
- state_version
- patient_profile
- searches
- candidates
- knowledge_gaps
- actions
- resource_budget
- conversation
- completion
```

### Patient facts carry provenance

A patient is not a flat dictionary. Each `PatientFact` records where it came
from (`PATIENT_EXPLICIT`, `PATIENT_UNCERTAIN`, `PATIENT_CORRECTION`,
`MODEL_NORMALIZATION`, `MODEL_INFERENCE`), how certain it is (`HIGH` / `MEDIUM`
/ `LOW` — no fake probabilities), its status (`ACTIVE` / `SUPERSEDED` /
`CONFLICTING`), the evidence text it came from, and what it supersedes.

The distinction that matters: "I'm sixty" produces `age=60` by *normalization*.
"The cancer spread to my liver" produces `metastatic=true` by *inference*, and
is marked as such.

Corrections supersede; ambiguous contradictions are preserved as conflicts
rather than silently overwritten.

### Knowledge gaps are first-class

A missing value is not merely a null field. A `KnowledgeGap` records the
concept, why it matters, which trials depend on it, and its impact. The agent
reasons about what missing information matters *now* — not about which fields
happen to be empty.

### Searches and candidates are first-class

Each `SearchRecord` tracks its intent, normalized parameters, and which returned
trials were novel versus duplicates — which is how diminishing returns become
visible to the orchestrator. Each `CandidateTrial` moves independently through
`DISCOVERED` → `SCREENED` → `SELECTED_FOR_INSPECTION` → `INSPECTED` →
`EVALUATED` → `SHORTLISTED` / `REJECTED`. Different trials sit at different
stages at the same time; this is not a global pipeline.

## State projection

Canonical state gets large. The orchestrator receives a deterministic
projection: goal, active patient facts, relevant uncertainty and conflicts,
high-impact knowledge gaps, search summaries, candidate summaries, remaining
budgets, recent action summaries, no-progress state, available actions.

It does not receive raw registry JSON, giant criteria blobs, every old
conversation turn, or irrelevant candidate detail.

## The deterministic / semantic boundary

This is the load-bearing distinction in the whole design.

**Deterministic code** owns anything computable or verifiable: age bounds, sex
mismatch, healthy-volunteer compatibility, recruiting-status enforcement,
country and travel admissibility, schema validation, deduplication, cache keys,
budgets, duplicate-action detection.

**The LLM** owns what genuinely needs judgment: which missing fact is worth
asking about now, how to refine a search, which candidates deserve deep
inspection, how nuanced treatment-history criteria map to patient evidence, and
whether remaining uncertainty still permits a useful answer.

Two invariants sit on this boundary:

- A deterministic hard failure may **never** be overridden by semantic reasoning.
- If a hard failure conclusively eliminates a candidate, semantic evaluation is
  **skipped**. Avoided LLM calls are tracked as an efficiency metric.

## Unknown is not pass

If a trial requires HER2-positive disease and the patient's HER2 status is
unknown, the criterion is `UNKNOWN`. The candidate may remain
`POSSIBLY_ELIGIBLE`, and a high-impact knowledge gap may be created. It does not
pass merely because nothing contradicts it.

## Discovery vs deep inspection

Search fetches only what candidate selection needs: NCT ID, title, status,
phase, conditions, recruiting locations. Inspection fetches what eligibility
reasoning needs: age bounds, sex, healthy-volunteer status, the criteria text,
detailed locations.

**Discovery is cheap. Deep inspection is selective.** The derived metric
`inspection_rate = deeply_inspected / unique_discovered` should visibly show the
system is not brute-forcing every candidate through semantic evaluation.

## Eligibility data cleaning

Structured registry fields (`minimumAge`, `maximumAge`, `sex`,
`healthyVolunteers`) are normalized into typed values. The single free-text
`eligibilityCriteria` blob is: preserved verbatim, whitespace/markdown
normalized, split on explicit inclusion/exclusion headings deterministically,
split conservatively into individual criteria, and only where structure is
genuinely ambiguous handed to a constrained model classification. Each
`EligibilityCriterion` records which route classified it
(`STRUCTURED` / `DETERMINISTIC_PARSE` / `MODEL_CLASSIFIED`) and keeps its
original text either way.

No medical ontology is built for this prototype.

## Bounded autonomy

The runtime may veto invariant violations — unknown actions, multiple actions,
invalid schemas, nonexistent candidate IDs, over-budget inspection, exact
duplicate searches without state change, invalid finish selections. It does not
override valid agent judgment merely because another choice was available.

Budgets (starting values, tuned by tests): 12 agent steps, 4 searches, 12 deep
inspections, 4 clarifications, 6 trials per inspection action.

Progress is measured explicitly — facts added, conflicts resolved, gaps
resolved, novel trials found, trials inspected, assessments changed, shortlist
changed. Repeated non-progress injects a corrective observation; persistent
non-progress forces graceful partial termination.

## Failure taxonomy

`VALIDATION_ERROR`, `POLICY_REJECTION`, `TRANSIENT_TOOL_ERROR`,
`PERMANENT_TOOL_ERROR`, `MODEL_OUTPUT_ERROR`, `DOMAIN_EMPTY_RESULT`,
`RESOURCE_EXHAUSTED`.

Zero search results is a domain outcome, not a system error.

Every tool call returns the same envelope — `ToolOutcome[T]` with status, data
or error, state versions before and after, progress signals, and metrics — so
logging, tests, and observability share one shape.

## Observability

`ActionRecord` captures step, action type, arguments, a concise
`decision_summary`, timings, result summary, state versions, and metrics.

Private chain-of-thought is never stored or displayed. `decision_summary` and
`search_intent` are short structured explanations the agent produces
deliberately for the record — not a window into hidden reasoning.

## Safety framing

Results are candidate matches, never confirmed eligibility. The system states
uncertainty plainly, points to the study team and the patient's doctor, never
discourages seeking care, never fabricates a medical fact, never converts
unknown into pass, and shows no fake eligibility percentages.

## Stack

Backend: Python 3.12, FastAPI (thin — no agent logic in handlers), Pydantic v2,
`httpx.AsyncClient`, OpenAI SDK, structured logging, in-memory sessions.
Frontend: Next.js App Router, TypeScript, Tailwind. Tests: pytest alone —
async tests drive coroutines through `asyncio.run` and HTTP is stubbed with
httpx's own `MockTransport`, so neither `pytest-asyncio` nor `respx` is needed.
Frontend tests: Vitest and Testing Library. Packaging: Dockerfiles plus Compose.

## What this scope deliberately does not need

Each of these is a reasonable thing to reach for, and each would have made the
solution worse here.

**No agent framework.** The assignment is *about* the control flow: whether the
model genuinely chooses what happens next. A framework would express that
control flow in someone else's vocabulary and hide the part being assessed. The
loop is roughly forty lines and every guard is visible in one place —
[ADR 007](decisions/007-no-agent-framework.md).

**No multi-agent swarm.** There is one decision to make per cycle: what to do
next, given everything known. Splitting that across cooperating agents would
add negotiation and message-passing without adding a decision. The specialist
components — reconciler, screener, evaluator — are *functions* the runtime
calls, not agents with their own goals. They cannot choose actions, and that
distinction is what keeps the trajectory attributable to one place.

**No vector database, embeddings, or RAG.** The corpus is not a static body of
documents to retrieve from — it is a live registry with a query API, and the
interesting question is which query to issue, which is exactly the judgement
being assessed. Embedding trial text would replace a decision the agent should
make with a similarity score, and would add an indexing pipeline that goes
stale the moment a trial opens.

**No production database.** One patient, one session, no history to keep. State
lives in memory behind a `SessionStore` interface, so persistence is a swap
rather than a rewrite when it is actually needed.

**No exhaustive trial inspection.** Reading every discovered trial closely
would be simpler to write and would score badly: the brief asks the agent to
decide what deserves a closer look. `TrialSummary` carries no eligibility
criteria, so the brute-force path is not merely discouraged — it is not
available.

See [role-alignment.md](role-alignment.md) for how these map onto Againta's own
stack, and why not mirroring it was the deliberate choice.

## Progress transport: POST mutates, GET observes

A run takes 30–90 seconds, so the interface needs to show progress. It polls
rather than streaming, and the reason is architectural rather than expedient.

`POST /api/sessions/{id}/messages` takes the session lock and runs the agent to
its next pause. `GET /api/sessions/{id}` takes **no** lock: it reads canonical
state, which the runtime mutates in place. So a poller observes each action as
it lands while the POST is still open — measured against a slow-model harness,
trace entries appeared one by one at 0.4 s, 4.1 s, 8.1 s and 10.2 s of a 10.2 s
run.

**Why a lock-free read is safe here.** The service is single-threaded asyncio.
Interleaving is only possible at an `await` point, and the sequences that would
expose a half-updated state — recording an action, clearing the in-flight
marker, setting completion — contain no `await` between them. A GET handler
cannot be scheduled in the middle of one. An adversarial polling test exercised
a deliberately slowed run: 13 observations, five distinct
states including an in-flight `INSPECT_TRIALS`, every one coherent. The
suspected windows were unreachable.

That is a property of the current code rather than a guarantee, so the ordering
was hardened anyway: the action is written to the trace *before* the in-flight
marker is cleared, so no reader can ever see an action that is neither in
flight nor in the trace. If an `await` is introduced between those statements
later, the ordering still holds.

**Polling interval.** 1200 ms. Chrome throttles timers in hidden tabs, and
measured gaps reached 21 s and 26 s mid-run. Correctness is unaffected — the
POST returns the authoritative final state — but the display goes stale, so the
hook re-polls on `visibilitychange`.

**What SSE would add, and why it was not built.** Lower latency between an
action landing and the screen showing it, and no wasted requests on a quiet
run. What it would cost is a second transport with its own reconnection,
buffering and error semantics, for a progress display that polling already
delivers correctly. The measurement is what settled it: had polling *not*
observed intermediate states, SSE would have been necessary. It did, so it is
not.

## Where the code lives

See [foundations-and-domain.md](foundations-and-domain.md) for the split between
reusable agent-runtime primitives and CTE-specific domain logic. See
[eligibility-and-safety.md](eligibility-and-safety.md) for the deterministic,
semantic, provenance, and correction boundaries.
