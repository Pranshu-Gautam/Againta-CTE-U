# Clinical Trial Eligibility (CTE) Agent
## Master Architecture, Implementation, Evaluation, UX, and Codex Execution Specification

**Status:** Architecture frozen; implementation may begin only through the phased execution plan in this document.  
**Primary audience:** Codex implementation agent, project author, technical reviewer, hiring evaluator.  
**Purpose:** Convert the Againta CTE assignment into an explicit, testable, high-signal AI-systems implementation plan, while deliberately aligning the implementation and presentation with the AI Builder / Agentic Systems Engineer role without distorting the assignment scope.

**Role-alignment source:** Againta AI Engineer job post on The Hub, reviewed 2026-08-18. The job post is contextual hiring signal, not a higher-priority product requirement than the assignment PDF.

---

# 1. Executive Summary

The CTE Agent is a bounded, evidence-driven decision system in which a single LLM orchestrator adaptively chooses what information to gather and which clinical trials to investigate, while deterministic software owns verifiable constraints, data integrity, resource limits, API mechanics, and safety invariants.

The implementation must demonstrate that the system is **genuinely agentic** rather than a fixed pipeline that happens to call an LLM.

The four architectural principles that should remain visible throughout the codebase are:

1. **Agent owns judgment. Runtime owns invariants.**
2. **Canonical state owns truth. The model receives only decision-relevant projections.**
3. **Agent decides normal termination. Runtime guarantees eventual termination.**
4. **Unknown is evidence of uncertainty, not evidence of eligibility.**

The orchestrator must be able to choose among four semantic actions:

- `ASK_USER`
- `SEARCH_TRIALS`
- `INSPECT_TRIALS`
- `FINISH`

It chooses **exactly one semantic action per control cycle**, observes the resulting state change, and then makes another decision if execution should continue.

Specialized LLM-backed services may provide intelligence, but **only the orchestrator is autonomous**. The profile reconciler and eligibility evaluator are callable intelligent functions with narrow responsibilities and structured outputs; they are not peer agents.

The system must separate:

- deterministic hard constraints such as age/sex/registry status/geographic admissibility;
- semantic interpretation of free-text eligibility criteria such as disease stage, biomarkers, and treatment history;
- orchestration decisions about what to ask, search, inspect, and when to stop.

The patient UI should feel calm, trustworthy, and premium. The developer/demo mode should make the agent’s action trace, evidence, patient-state provenance, and efficiency visible without exposing private model chain-of-thought.

---

# 2. Authority and Source Hierarchy

Use this priority order during implementation.

## 2.1 Priority 1 — Againta assignment PDF

The attached `CTE-Agent specification.pdf` is authoritative for:

- required behavior;
- scope;
- deliverables;
- evaluation rubric;
- patient-safety expectations;
- ClinicalTrials.gov requirements.

If this document conflicts with the Againta PDF, **STOP and report the conflict** rather than silently choosing this document.

## 2.2 Contextual hiring signal — Againta AI Engineer job post

The Againta AI Engineer / AI Builder job post is a **secondary contextual source** used to improve hiring-signal alignment. It emphasizes production-grade agents, clean workflow/reasoning boundaries, state checkpoints and audit trails, human-in-the-loop control, observability/evals, reusable foundations, Docker, security, GDPR/data minimisation, and practical maintainable architecture.

It does **not** authorize adding irrelevant production infrastructure to the CTE assessment. In particular, the presence of n8n, LangGraph/LangChain, MCP, PostgreSQL, Redis/BullMQ, SOAP/OData, and similar technologies in Againta's production stack is not a reason to bolt them into this focused prototype.

If job-post alignment conflicts with the assignment PDF, the PDF wins. If job-post alignment conflicts with a deliberate architecture decision in this document, follow this document unless the operator approves a change.

Reference: https://thehub.io/jobs/6a018aa345c8d4f7d90c6f0a

## 2.3 Priority 2 — This master specification

This file is authoritative for architecture and implementation design unless it conflicts with the Againta PDF.

Do not silently replace this architecture with a framework-default architecture.

## 2.4 Priority 3 — Repository docs derived from this specification

README, ADRs, evaluation docs, demo docs, and architecture docs should be derived from this file.

## 2.5 Priority 4 — Existing code

Code is implementation, not design authority. If code and architecture disagree, determine whether an approved deviation exists. Otherwise report it.

## 2.6 Priority 5 — Codex assumptions

Unstated implementation assumptions have the lowest priority.

For a material ambiguity:

- prefer the simplest solution consistent with the architecture;
- document the assumption;
- STOP if the ambiguity could materially change agent behavior, safety, or evaluation.

---

# 3. Product Problem

A patient describes their situation in natural language. Their input may be incomplete, uncertain, contradictory, or clinically imprecise.

The system must help identify **candidate recruiting clinical trials** from ClinicalTrials.gov that may fit their situation based on:

- disease/condition;
- geography/travel constraints;
- age;
- sex where relevant;
- disease stage/subtype;
- biomarkers;
- previous/current treatments;
- free-text trial eligibility criteria.

The system must never claim definitive eligibility. Trial-team screening remains authoritative.

The product transformation is:

`messy patient conversation + messy registry eligibility data -> safe, explainable, ranked candidate shortlist`

---

# 4. Assessment Problem

This assessment is not merely a search-engine exercise.

The system must visibly demonstrate:

- adaptive LLM-controlled workflow;
- intelligent clarification;
- LLM-selected search strategy;
- selective deep inspection;
- explicit stopping judgment;
- structured data cleaning;
- deterministic filtering where appropriate;
- semantic reasoning where necessary;
- engineering discipline within a bounded prototype.

A polished but fixed sequence such as:

`ask age -> ask sex -> search -> filter -> LLM summarize -> return`

must be considered an architectural failure even if the UI is excellent.

---

# 5. Goals and Non-Goals

## 5.1 Primary goals

1. Build a genuinely adaptive single-agent control loop.
2. Preserve patient evidence and uncertainty explicitly.
3. Structure ClinicalTrials.gov eligibility data before semantic reasoning.
4. Reject obvious hard mismatches deterministically.
5. Let the agent choose search/refinement/inspection/clarification/termination.
6. Keep semantic eligibility conclusions traceable to trial and patient evidence.
7. Make resource use observable and bounded.
8. Deliver a polished patient UX.
9. Deliver an evaluator-facing demo view that proves system behavior.
10. Keep the implementation simple enough to understand, test, and defend.
11. Apply data minimisation so each model/service receives only information it needs.
12. Make state checkpoints, action traces, and evidence sufficiently auditable for debugging and review.
13. Separate reusable agent-runtime foundations from CTE-specific domain logic.
14. Provide a clean one-command containerized local-run path without introducing production infrastructure.

## 5.2 Non-goals

Do not materially invest in:

- authentication;
- user accounts;
- production persistence;
- databases;
- distributed job queues;
- vector databases;
- embeddings;
- generic RAG frameworks;
- microservices;
- Kubernetes;
- exhaustive disease coverage;
- full medical ontology mapping;
- perfect geospatial routing;
- exhaustive tests;
- production regulatory/security implementation.

These can be documented as production extensions.

---

# 6. Core Engineering Thesis

Use deterministic code when the answer can be computed or validated reliably.

Use an LLM when the task requires:

- semantic interpretation;
- context-dependent judgment;
- adaptive information gathering;
- query strategy;
- prioritization;
- stopping judgment.

### Deterministic examples

- `age > maximum_age`
- explicit sex mismatch
- recruitment-status enforcement
- country/travel admissibility
- schema validation
- API mechanics
- deduplication
- cache keys
- resource budgets
- duplicate-action detection
- result rendering constraints

### LLM examples

- what missing patient fact is worth asking now;
- how to refine a trial search;
- which candidates deserve deeper inspection;
- how nuanced treatment-history criteria map against patient evidence;
- whether remaining uncertainty still allows a useful shortlist;
- when normal agent execution should stop.

---

# 7. Architecture Overview

```text
Patient
  |
  v
Next.js Patient UI
  |
  v
FastAPI Transport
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
                                  hard fail          pass/unknown
                                        |             |
                                        |             v
                                        |       Eligibility evaluator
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

---

# 8. Single Orchestrator Decision

## 8.1 Chosen architecture

Use one autonomous orchestrator.

It owns:

- next-action selection;
- search intent;
- candidate-selection judgment;
- clarification timing;
- stopping judgment.

## 8.2 Rejected: fixed pipeline

Rejected because it would fail the central agent-design criterion.

## 8.3 Rejected: planner/executor split

A generated plan becomes stale rapidly as patient answers and search results change. This problem benefits more from short closed-loop decisions than long-horizon planning.

## 8.4 Rejected: multi-agent architecture

Do not create separate autonomous patient/search/ranking/safety/eligibility agents.

Multi-agent design would add:

- state synchronization;
- coordination overhead;
- more model calls;
- harder debugging;
- less obvious causal control.

## 8.5 Specialized LLM calls are not agents

The following may use LLMs:

- `ProfileReconciler`
- `EligibilityEvaluator`
- optional fallback eligibility-criterion classifier

They do not:

- choose what happens next;
- search;
- independently communicate with user;
- terminate the run.

They are intelligent functions controlled by the orchestrator/runtime.

---

# 9. One Semantic Action Per Control Cycle

Each orchestrator turn must choose exactly one action:

- `ASK_USER`
- `SEARCH_TRIALS`
- `INSPECT_TRIALS`
- `FINISH`

The model must observe the result before choosing another action.

Closed loop:

`state -> decision -> action -> observation -> updated state -> decision`

## 9.1 Batching is allowed

One semantic action is not one microscopic operation.

Valid:
- inspect four selected trial IDs in one `INSPECT_TRIALS` action.

Invalid:
- model chooses search + inspect + ask + finish in one turn.

## 9.2 Runtime enforcement

Where supported:

- require action/tool selection;
- disable parallel tool calls.

If multiple actions are returned:

- reject;
- return a concise corrective observation;
- request one valid action;
- use bounded retries only.

---

# 10. Canonical State

The model must not be the system's memory.

The canonical `AgentState` is the source of truth.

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

Every meaningful state change increments `state_version`.

---

# 11. Patient Profile and Provenance

Do not model the patient as a flat dictionary.

## 11.1 PatientProfile

```text
PatientProfile
- facts[]
- conflicts[]
- unresolved_inferences[]
- profile_version
```

## 11.2 PatientFact

Suggested fields:

```text
PatientFact
- id
- concept
- value
- normalized_value
- source_type
- certainty
- evidence_text
- status
- requires_confirmation
- source_message_id
- supersedes_fact_id?
- created_at_step
```

## 11.3 Source types

At minimum:

- `PATIENT_EXPLICIT`
- `PATIENT_UNCERTAIN`
- `PATIENT_CORRECTION`
- `MODEL_NORMALIZATION`
- `MODEL_INFERENCE`

Important distinction:

Patient says "I'm sixty." -> `age=60` is normalization, not medical inference.

Patient says "The cancer spread to my liver." -> `metastatic=true` is interpretation and should be marked inferred.

## 11.4 Certainty

Use coarse meaningful categories:

- `HIGH`
- `MEDIUM`
- `LOW`

Avoid fake probabilities.

## 11.5 Status

At minimum:

- `ACTIVE`
- `SUPERSEDED`
- `CONFLICTING`

## 11.6 Unknowns remain unknown

Never silently infer missing biomarkers, stage, treatments, performance status, or lab values.

---

# 12. Corrections and Contradictions

## 12.1 Explicit correction

Earlier:
> I never had chemotherapy.

Later:
> Actually, I completed chemotherapy last year.

Expected:

- old fact -> `SUPERSEDED`;
- new fact -> `ACTIVE`;
- provenance preserved.

## 12.2 Ambiguous contradiction

Earlier:
> I never had chemotherapy.

Later:
> Maybe I received chemo in hospital, I'm not sure.

Expected:

- preserve both evidence items;
- create conflict;
- do not silently overwrite;
- surface a knowledge gap when the conflict can affect candidate eligibility.

---

# 13. Knowledge Gaps

Missing information should not merely be null fields.

```text
KnowledgeGap
- id
- concept
- reason
- related_trial_ids[]
- impact: LOW | MEDIUM | HIGH
- status: OPEN | RESOLVED
- asked_before
- candidate_question?
```

Example:

```text
concept: HER2 status
reason: required by three otherwise promising trials
related_trials: [NCT..., NCT..., NCT...]
impact: HIGH
```

The agent should reason about what missing information matters **now**, not about what fields happen to be null.

---

# 14. Search State

Each search is first-class state.

```text
SearchRecord
- id
- search_intent
- normalized_parameters
- result_count
- returned_trial_ids[]
- novel_trial_ids[]
- duplicate_trial_ids[]
- executed_at_step
- status
- result_summary
```

`search_intent` is a concise inspectable rationale, not hidden chain-of-thought.

Track diminishing returns:

- Search 1: 28 novel trials
- Search 2: 4 novel trials
- Search 3: 0 novel trials

This helps the orchestrator decide whether further search is useful.

---

# 15. Candidate Trial Lifecycle

Each trial maintains its own state:

- `DISCOVERED`
- `SCREENED`
- `SELECTED_FOR_INSPECTION`
- `INSPECTED`
- `EVALUATED`
- `SHORTLISTED`
- `REJECTED`

Different trials may be at different lifecycle stages simultaneously.

Do not turn this into a global fixed pipeline.

---

# 16. CandidateTrial Model

Suggested conceptual fields:

```text
CandidateTrial
- nct_id
- discovery_metadata
- summary
- recruiting_locations[]
- inspection_status
- normalized_eligibility
- deterministic_screening
- semantic_assessment
- evidence[]
- open_knowledge_gap_ids[]
- evaluated_against_profile_version
- shortlist_status
```

---

# 17. ClinicalTrials.gov Adapter

Use a small typed adapter, not a generated giant client.

Suggested public interface:

- `search_studies(...)`
- `get_study(nct_id)`

Use:

- async HTTP;
- bounded timeouts;
- transient retries;
- selected fields only;
- typed normalization.

No code outside the ClinicalTrials adapter/normalizer should depend on raw nested registry JSON paths.

---

# 18. Discovery vs Deep Inspection

Search and inspection must remain physically distinct.

## 18.1 Search

Fetch only summary fields useful for candidate selection:

- NCT ID;
- title;
- status;
- phase;
- conditions;
- recruiting locations;
- concise summary information when helpful.

## 18.2 Inspection

Fetch additional detail:

- minimum age;
- maximum age;
- sex;
- healthy-volunteer status;
- eligibility criteria;
- detailed locations;
- other fields genuinely necessary for eligibility reasoning.

Principle:

**Discovery is cheap. Deep inspection is selective.**

---

# 19. Eligibility Data Cleaning

## 19.1 Structured fields

Normalize into typed values:

- minimum age;
- maximum age;
- sex;
- healthy volunteers.

## 19.2 Free-text criteria

Pipeline:

1. preserve original text;
2. normalize whitespace/markdown/bullets;
3. detect explicit inclusion/exclusion headings deterministically;
4. split conservatively into individual criteria;
5. if structure is ambiguous, optionally use constrained model classification;
6. preserve original text regardless of classification.

## 19.3 EligibilityCriterion

```text
EligibilityCriterion
- id
- original_text
- criterion_type: INCLUSION | EXCLUSION | UNCLASSIFIED
- extraction_method:
    STRUCTURED | DETERMINISTIC_PARSE | MODEL_CLASSIFIED
- confidence
```

Do not build a massive medical ontology for this prototype.

---

# 20. Deterministic Screener

Own verifiable constraints.

Possible checks:

- age;
- sex;
- healthy-volunteer compatibility;
- recruiting-status invariant;
- geographic/travel compatibility.

```text
DeterministicScreeningResult
- overall: PASS | FAIL | UNKNOWN
- checks[]
- geography
```

```text
ConstraintResult
- type
- patient_value
- trial_requirement
- result: PASS | FAIL | UNKNOWN | NOT_APPLICABLE
- evidence_source
- explanation
```

## 20.1 Critical invariant

A deterministic hard failure may never be overridden by semantic reasoning.

## 20.2 Avoid unnecessary semantic calls

If a hard failure conclusively eliminates the candidate, skip semantic eligibility evaluation.

Track avoided LLM calls as an efficiency metric.

---

# 21. Eligibility Evaluator

Run only when semantic reasoning is useful.

Input:

- relevant patient-profile projection;
- normalized eligibility criteria;
- deterministic-screening result.

Do not provide:

- search budget;
- other candidate trials;
- irrelevant conversation;
- global action history.

## 21.1 CriterionAssessment

```text
CriterionAssessment
- criterion_id
- outcome: MATCH | CONFLICT | UNKNOWN | NOT_APPLICABLE
- patient_fact_ids[]
- explanation
- confidence
```

## 21.2 EligibilityEvidence

```text
EligibilityEvidence
- criterion_id
- criterion_type
- trial_evidence
- patient_fact_ids[]
- outcome
- reasoning_type: DETERMINISTIC | SEMANTIC
- confidence
- explanation
- missing_information?
```

## 21.3 EligibilityAssessment

```text
EligibilityAssessment
- classification
- hard_failures[]
- supporting_evidence[]
- conflicting_evidence[]
- unknowns[]
- rationale
- confidence
- evaluated_against_profile_version
- evaluator_model_config_version
```

External classifications:

- `LIKELY_ELIGIBLE`
- `POSSIBLY_ELIGIBLE`
- `LIKELY_NOT_ELIGIBLE`

These are candidate-match labels, not confirmed eligibility.

---

# 22. Unknown Is Not Pass

Hard quality/safety invariant:

If a trial requires HER2-positive disease and patient HER2 status is unknown:

Incorrect:
- pass because there is no contradiction.

Correct:
- criterion `UNKNOWN`;
- candidate may remain `POSSIBLY_ELIGIBLE`;
- potentially create a high-impact knowledge gap.

**Absence of evidence is not evidence of eligibility.**

---

# 23. Profile Reconciler

An LLM-backed structured-output service. It is not autonomous.

## 23.1 Input

```text
ProfileReconcilerInput
- new_user_message
- active_patient_facts
- current_conflicts
- pending_question?
- relevant_previous_facts
```

## 23.2 Output

```text
ProfilePatch
- add_facts[]
- supersede_facts[]
- create_conflicts[]
- resolve_conflicts[]
- resolved_gap_ids[]
```

Its only question is:

> What did the latest patient message change about what we know?

It may not:

- search;
- choose next action;
- ask the user directly;
- finish the run.

---

# 24. Assessment Invalidation

Evaluations must know what patient state they were based on.

At minimum store:

- `evaluated_against_profile_version`.

Prefer also preserving:

- `patient_fact_ids` used by each evidence item.

When an underlying fact is superseded or corrected:

- mark dependent assessments stale;
- reevaluate when relevant.

Avoid blindly reevaluating every trial after irrelevant messages if dependency information supports selective invalidation.

---

# 25. State Projector

Canonical state can become large. The orchestrator should receive only decision-relevant context.

`AgentState -> OrchestratorContext`

Include:

- goal;
- active patient facts;
- relevant uncertainty/conflicts;
- high-impact knowledge gaps;
- search summaries;
- evaluated candidate summaries;
- promising uninspected candidate summaries;
- remaining resource budgets;
- recent action summaries;
- no-progress state;
- available actions.

Exclude:

- raw registry JSON;
- giant criteria blobs;
- every old conversation turn;
- hidden model reasoning;
- irrelevant candidate detail.

---

# 26. Orchestrator Action Contracts

## 26.1 ASK_USER

```text
AskUserAction
- question
- knowledge_gap_ids[]
- decision_summary
```

Prefer one high-value clarification per action.

`ASK_USER` pauses execution until the patient responds.

The UI may provide buttons and always permit uncertainty such as:

- I don't know;
- I'm not sure;
- free text.

## 26.2 SEARCH_TRIALS

```text
SearchTrialsAction
- search_intent
- condition_terms[]
- location
- additional_terms[]
- decision_summary
```

Model controls search meaning.

Runtime controls:

- HTTP;
- endpoint mechanics;
- recruiting-only enforcement;
- field selection;
- page size;
- retries;
- timeouts;
- caps.

## 26.3 INSPECT_TRIALS

```text
InspectTrialsAction
- trial_ids[]
- decision_summary
```

Allow batching, tentatively 1–6 IDs per semantic action.

Behind the tool:

1. fetch detail;
2. normalize;
3. clean eligibility;
4. deterministic screening;
5. semantic evaluation if needed;
6. evidence/gap generation;
7. canonical-state update.

## 26.4 FINISH

```text
FinishAction
- ranked_trial_ids[]
- decision_summary
```

Agent owns:

- whether to stop;
- candidate shortlist;
- ranking.

Runtime validates:

- IDs exist;
- selected trials were inspected;
- assessments exist;
- no hard contradiction exists;
- no duplicate IDs;
- renderer has required data.

`ranked_trial_ids=[]` is valid.

Zero good candidates is preferable to fabricated recommendations.

---

# 27. Result Renderer

Prefer deterministic rendering from structured state rather than another unconstrained LLM call.

```text
PatientTrialResult
- nct_id
- title
- phase
- status
- nearest_location
- classification
- why_it_may_fit[]
- needs_confirmation[]
- registry_url
```

Do not invent new medical facts during rendering.

---

# 28. Runtime Responsibilities

The runtime may veto violations of invariants.

It may reject:

- unknown action;
- multiple actions;
- invalid schema;
- nonexistent candidate IDs;
- over-budget inspection;
- exact duplicate search without meaningful state change;
- invalid finish selection;
- unsafe output structure.

The runtime should not override valid agent judgment merely because another choice was possible.

**Agent owns judgment. Runtime owns invariants.**

---

# 29. Resource Budgets

Suggested starting values, to be tuned by tests:

```text
max_agent_steps = 12
max_searches = 4
max_deep_inspections = 12
max_clarifications = 4
max_trials_per_inspection_action = 6
```

The orchestrator should see remaining budgets.

These are policy knobs, not universal truths.

---

# 30. Duplicate and No-Progress Protection

## 30.1 Duplicate actions

Fingerprint normalized searches.

If the same search is repeated without relevant state change:

- reject it;
- return a policy observation;
- do not count it as progress.

## 30.2 Progress signals

```text
ProgressSignals
- patient_facts_added
- conflicts_resolved
- knowledge_gaps_resolved
- novel_trials_found
- trials_inspected
- assessments_changed
- shortlist_changed
```

`made_progress = any(material signal > 0)`

## 30.3 No-progress handling

After repeated non-progress, inject:

> Recent actions produced no new patient information, candidate trials, or eligibility evidence. Choose a materially different action or finish.

If no-progress continues, force graceful partial termination.

**Agent decides normal termination. Runtime guarantees eventual termination.**

---

# 31. Failure Taxonomy

Use explicit categories:

- `VALIDATION_ERROR`
- `POLICY_REJECTION`
- `TRANSIENT_TOOL_ERROR`
- `PERMANENT_TOOL_ERROR`
- `MODEL_OUTPUT_ERROR`
- `DOMAIN_EMPTY_RESULT`
- `RESOURCE_EXHAUSTED`

Zero valid search results are not a system error.

## 31.1 Invalid model action

Use bounded corrective retries (e.g. 2), then graceful partial termination if still invalid.

## 31.2 API transient failure

Use bounded internal retries with conservative backoff. If still unavailable, return a structured observation to the agent.

---

# 32. Standard Outcome Envelope

```text
ToolOutcome[T]
- status
- data?
- error?
- state_version_before
- state_version_after
- progress_signals
- metrics
```

Use consistently for logging, tests, and observability.

---

# 33. Observability

Never expose private chain-of-thought.

Record structured action-level explanation only.

```text
ActionRecord
- step
- action_type
- arguments
- decision_summary
- started_at
- completed_at
- result_summary
- state_version_before
- state_version_after
- metrics
```

Example developer trace:

```text
01 SEARCH_TRIALS
   Reason: Find recruiting breast-cancer trials within Denmark.
   Outcome: 31 found, 31 novel.

02 INSPECT_TRIALS
   Selected: 6/31
   Outcome: 2 likely, 3 possible, 1 hard rejection.

03 ASK_USER
   Question: HER2 status?
   Reason: affects 3 promising candidates.

04 INSPECT_TRIALS
   Re-evaluated affected candidates.

05 FINISH
   Reason: useful shortlist available; remaining uncertainty can be communicated.
```

---

# 34. Metrics

Track:

- unique trials discovered;
- trials deeply inspected;
- deterministic rejections;
- semantic evaluations;
- LLM calls avoided by hard filtering;
- search count;
- clarification count;
- agent steps;
- duplicate actions blocked;
- cache hits;
- elapsed time;
- model/token/credit usage where available.

Useful derived metric:

`inspection_rate = deeply_inspected / unique_discovered`

The system should visibly avoid brute-forcing every candidate through semantic evaluation.

---

# 35. Safety

The system is patient-facing.

Requirements:

- never present result as confirmed eligibility;
- clearly state uncertainty;
- recommend discussion with doctor/study team;
- do not discourage seeking care;
- never fabricate missing medical facts;
- do not convert unknown into pass;
- do not show fake eligibility percentages.

Recommended concise framing:

> These are candidate matches, not confirmed eligibility. Final eligibility is determined by the study team. Discuss potential trials with your doctor or study site.

---

# 36. UX Architecture

Use the same backend/state for Patient mode and Developer/Demo mode.

## 36.1 Patient mode

Desired feel:

- calm;
- premium;
- clinical;
- clear;
- low-friction;
- not flashy.

Avoid:

- neon AI aesthetics;
- excessive gradients;
- robot branding;
- fake magic animations;
- walls of legal text.

## 36.2 Initial screen

Title:

> Find clinical trials that may fit your situation

Support:

> Describe your diagnosis, treatment history, and where you're able to travel. I'll ask for additional information only when it could meaningfully improve the search.

## 36.3 What I understand

Show patient-profile summary in human language.

Translate provenance into understandable language:

- explicit;
- inferred from description;
- patient uncertain;
- needs confirmation.

Do not expose internal enum names.

## 36.4 Search progress

Drive status from real runtime actions:

- Searching recruiting trials in Denmark…
- 31 studies found.
- Reviewing the most relevant candidates…
- Checking eligibility criteria…

Never fake progress stages.

## 36.5 Clarification UX

Render one high-value question prominently.

Example:

> One detail could significantly improve these matches.

> Do you know whether your breast cancer is HER2-positive or HER2-negative?

Optional explanation:

> This affects several of the most relevant trials found.

Support `I don't know` and free text.

## 36.6 Trial cards

Show:

- classification;
- NCT ID;
- title;
- phase;
- recruiting status;
- nearest recruiting location;
- why it may fit;
- what needs confirmation;
- ClinicalTrials.gov link.

Do not show numerical confidence percentages.

## 36.7 Likely-not-eligible trials

May be collapsed under `Other reviewed trials` and display exclusion evidence when expanded.

## 36.8 Empty result

Do not manufacture recommendations.

---

# 37. Developer / Demo Mode

Toggle reveals internals from the same live run.

Suggested tabs:

- `Agent`
- `Patient State`
- `Evidence`
- `Metrics`

## 37.1 Agent

Action timeline + concise decision summaries.

## 37.2 Patient State

Show:

- active facts;
- provenance;
- certainty;
- conflicts;
- open gaps;
- profile version.

## 37.3 Evidence

Per candidate:

- deterministic checks;
- semantic criteria;
- patient evidence links;
- unknowns.

## 37.4 Metrics

Show compact operational evidence:

- discovered;
- inspected;
- hard rejects;
- semantic evaluations;
- avoided LLM calls;
- clarification count;
- searches;
- agent steps.

---

# 38. Technical Stack

## 38.1 Backend

- Python 3.12
- FastAPI
- Pydantic v2
- `httpx.AsyncClient`
- official OpenAI Python SDK / Responses API
- structured Python logging
- in-memory session store

FastAPI must remain thin. Agent logic must not live in endpoint handlers.

## 38.2 Frontend

- Next.js
- TypeScript
- App Router
- Tailwind CSS
- minimal component primitives where useful
- SSE or streamed HTTP events for one-way progress

Do not add GraphQL or WebSockets without a concrete need.

## 38.3 Persistence

No production database.

In-memory sessions; optional JSON export/import for fixtures/debugging and audit/demo replay.

## 38.4 Containerization

Provide simple container packaging:

- `backend/Dockerfile`;
- `frontend/Dockerfile`;
- root `docker-compose.yml` (or `compose.yml`);
- one documented command to run the complete local application.

Do not add Kubernetes, Terraform, managed queues, or cloud deployment infrastructure. Containerization is packaging and evaluator convenience, not an excuse to simulate production operations.

## 38.5 Testing

- pytest
- pytest-asyncio
- HTTPX-compatible mocking such as `respx`
- frontend tests only where high-value

---

# 39. Model Strategy Inside the Product

Model names are configuration, not architecture.

Suggested starting point:

```text
ORCHESTRATOR_MODEL = gpt-5.6-sol
ORCHESTRATOR_REASONING = medium

PROFILE_MODEL = gpt-5.6-terra
PROFILE_REASONING = medium

ELIGIBILITY_MODEL = gpt-5.6-terra
ELIGIBILITY_REASONING = medium
```

Then evaluate.

## 39.1 Orchestrator

Start:
- Sol Medium.

Compare:
- Sol High.

Escalate only when measured behavior improves materially.

## 39.2 Profile Reconciler

Start:
- Terra Medium.

Try lower effort only after behavior is stable; escalate to High if contradictions/corrections are weak.

Avoid Sol unless Terra demonstrably fails relevant cases.

## 39.3 Eligibility Evaluator

Start:
- Terra Medium.

Compare:
- Terra High;
- Sol Medium.

Use the cheapest configuration that passes golden/adversarial tests.

## 39.4 Max/Pro-style reasoning

Do not use by default. Reserve for deliberate benchmarks only when marginal quality improvement justifies cost and latency.

---

# 40. Codex Operator Model + Reasoning-Effort Plan

This section concerns the model used by **Codex to implement the repository**, not the models inside the finished product.

Current GPT-5.6 family guidance:

- Sol: frontier complex professional/coding work;
- Terra: intelligence/cost balance;
- Luna: cost-sensitive high-volume/mechanical work.

GPT-5.6 reasoning levels at API level:

- none
- low
- medium
- high
- xhigh
- max

If the Codex UI uses human-friendly labels, map approximately:

- Medium -> balanced reasoning
- High -> extended reasoning
- Extra High -> xhigh-style highest ordinary reasoning tier

Client labels may vary. Use the closest available level.

## 40.1 General policy

- **Terra + Medium**: default implementation configuration.
- **Terra + High**: architecture-sensitive bounded implementation/refactor.
- **Sol + High**: hard AI-system logic, orchestrator, semantic eligibility reasoning, difficult behavioral debugging.
- **Sol + Extra High/xhigh**: final adversarial review or a stubborn, measured high-stakes reasoning failure.
- **Luna + Medium**: only clearly mechanical edits after architecture is stable.
- **Max/Pro/Ultra-like settings**: avoid unless explicitly approved after evidence that Extra High is insufficient.

## 40.2 Why not highest everywhere?

Higher reasoning may:

- use more credits;
- increase latency;
- over-explore simple tasks;
- provide little measurable gain on deterministic work.

Goal: **quality per credit**.

---

# 41. Mandatory Codex Stops

**Codex must not implement the entire project in one autonomous run.**

At the end of every phase, Codex MUST stop and report:

1. what was implemented;
2. files changed;
3. tests run and results;
4. deviations from specification;
5. architecture risks/questions discovered;
6. technical debt introduced;
7. recommended Codex model for next phase;
8. recommended reasoning effort for next phase;
9. why that model + effort is appropriate;
10. whether the next phase is safe to begin.

Codex must wait for operator instruction before continuing.

---

# 42. Phased Codex Implementation Plan

## Phase 0 — Documentation + repository scaffold

**Model:** Terra  
**Effort:** Medium  
**Credit intensity:** Low

Deliver:

- repo skeleton;
- README skeleton;
- architecture doc derived from this spec;
- ADR index/skeletons;
- evaluation, limitations, and demo doc skeletons;
- `.env.example`;
- backend/frontend/tests/demo directories;
- Dockerfile/Compose scaffolding sufficient to establish the intended local packaging path (no need for fully working app containers before implementation exists);
- `docs/role-alignment.md` skeleton;
- `docs/privacy-and-human-control.md` skeleton;
- no substantive agent implementation.

**STOP.**

---

## Phase 1 — Domain models and state

**Model:** Terra  
**Effort:** High  
**Credit intensity:** Medium

Reason: the types are architecture-critical.

Deliver:

- patient facts;
- conflicts;
- knowledge gaps;
- trial models;
- evidence;
- assessments;
- actions;
- budgets;
- state versions;
- unit tests.

No OpenAI calls. No ClinicalTrials integration. No frontend behavior.

**STOP.**

---

## Phase 2 — ClinicalTrials.gov adapter + normalization

**Model:** Terra  
**Effort:** Medium  
**Credit intensity:** Low-Medium

Deliver:

- async client;
- field-limited search;
- study detail retrieval;
- typed normalization;
- fixtures;
- eligibility text parser;
- error taxonomy;
- integration tests.

**STOP.**

---

## Phase 3 — Deterministic screening

**Model:** Terra  
**Effort:** Medium  
**Credit intensity:** Low

Deliver:

- age;
- sex;
- healthy volunteer;
- geography/travel;
- hard-fail semantics;
- semantic-evaluator bypass invariant;
- tests.

**STOP.**

---

## Phase 4 — Profile Reconciler

**Model:** Terra  
**Effort:** High  
**Credit intensity:** Medium

Reason: first model-backed medical-context component; provenance and contradiction semantics matter.

Deliver:

- structured output schema;
- prompt;
- explicit/uncertain/inferred semantics;
- supersession;
- conflicts;
- resolved gaps;
- behavioral tests.

If Terra High repeatedly fails contradiction/provenance behavior:

- STOP;
- recommend Sol Medium or Sol High;
- do not silently switch.

**STOP.**

---

## Phase 5 — Eligibility Evaluator

**Model:** Sol  
**Effort:** High  
**Credit intensity:** High

Reason: semantically difficult and medically sensitive.

Deliver:

- criterion comparison;
- structured evidence;
- unknown/gap generation;
- hybrid classification constraints;
- cache/invalidation hooks;
- adversarial evaluator tests.

Do not use Extra High by default.

Escalate to Sol Extra High/xhigh only when a measured reasoning failure persists at High.

**STOP.**

---

## Phase 6 — Orchestrator + runtime

**Model:** Sol  
**Effort:** High  
**Credit intensity:** High

Reason: most architecture-critical implementation phase.

Deliver:

- StateProjector;
- 4 action schemas;
- one-action-per-cycle loop;
- action validation;
- runtime guards;
- budgets;
- duplicate detection;
- progress detection;
- action execution;
- pause/resume for ASK_USER;
- FINISH validation;
- structured trace.

Required behavioral tests:

- one action only;
- adaptive trajectories;
- duplicate search rejection;
- resource exhaustion;
- normal vs forced termination;
- no-progress behavior.

Extra High only if high-effort reasoning still leaves a serious architecture/control-loop issue.

**STOP.**

---

## Phase 7 — Behavioral evaluation + adversarial review

**Initial test/fix model:** Sol  
**Initial effort:** High  
**Independent review effort:** Extra High/xhigh  
**Credit intensity:** High

This is the best place to spend premium reasoning.

First perform a **read-only critique** before editing.

Review:

- hidden fixed-pipeline behavior;
- hard/soft boundary failures;
- unknown treated as pass;
- unnecessary questions;
- poor search refinement;
- premature/late stopping;
- provenance bugs;
- stale assessments;
- looping;
- unsafe medical language.

**STOP after critique.**

Operator decides fixes.

---

## Phase 8 — FastAPI transport

**Model:** Terra  
**Effort:** Medium  
**Credit intensity:** Low

Deliver:

- session endpoints;
- message endpoint;
- trace/state/result endpoints;
- streaming/SSE if appropriate;
- thin transport only;
- complete/validate backend container packaging and compose networking as soon as the transport exists.

**STOP.**

---

## Phase 9 — Premium Next.js patient UX

**Default model:** Terra  
**Default effort:** High  
**Credit intensity:** Medium

Deliver:

- patient conversation;
- What I Understand panel;
- real runtime progress;
- clarification controls;
- trial cards;
- empty/error states;
- safety framing;
- responsive polished layout;
- user-visible correction/confirmation affordances for uncertain or inferred patient facts;
- no unnecessary exposure of developer-only provenance details in patient mode.

If visual quality is mediocre:

- STOP;
- recommend one focused **Sol + High** design/refactor pass;
- then return to Terra for mechanical cleanup.

**STOP.**

---

## Phase 10 — Developer/demo mode

**Model:** Terra  
**Effort:** High  
**Credit intensity:** Medium

Deliver:

- action timeline;
- patient state;
- evidence trace;
- metrics;
- candidate inspection;
- same backend state as patient mode;
- exportable synthetic/demo run snapshot containing state versions, action records, trial IDs, evidence references, and metrics, without hidden chain-of-thought.

**STOP.**

---

## Phase 11 — Documentation + evaluation report

**Model:** Terra  
**Effort:** High  
**Credit intensity:** Medium

Deliver:

- final README;
- architecture.md;
- ADRs;
- evaluation.md;
- limitations.md;
- demo.md;
- role-alignment.md;
- privacy-and-human-control.md;
- explicit mapping from this prototype to Againta's production stack, including what was deliberately not implemented;
- exact local + Docker run instructions;
- model allocation explanation;
- what-more-time-would-add section.

**STOP.**

---

## Phase 12 — Independent final adversarial review

**Model:** Sol  
**Effort:** Extra High/xhigh  
**Credit intensity:** High

Highest-value premium-reasoning phase.

Mode: **read-only first**.

Review as:

- Againta hiring evaluator;
- senior AI engineer;
- skeptical reviewer;
- safety reviewer.

Find:

- assignment contradictions;
- hidden pipeline behavior;
- unnecessary complexity;
- weak behavioral evidence;
- medical overclaiming;
- missing tests;
- stale state;
- API assumptions;
- poor docs;
- UX inconsistencies;
- demo failure risks.

Prioritize:

- blocker;
- high;
- medium;
- low.

**STOP BEFORE FIXES.**

---

## Phase 13 — Final targeted fixes

Choose model/effort by issue:

- Terra Medium: mechanical;
- Terra High: nontrivial code/refactor;
- Sol High: AI architecture/behavior;
- Sol Extra High: only unresolved critical reasoning issue.

**STOP.**

---

# 43. Mandatory Next-Phase Recommendation Block

At every STOP checkpoint, Codex must end with:

```text
NEXT-PHASE RECOMMENDATION

Phase:
Recommended model:
Recommended reasoning effort:
Why:
Expected credit intensity: Low / Medium / High
Do I recommend switching models before continuing? Yes / No

I have stopped here and will not begin the next phase until you explicitly continue.
```

This is mandatory.

---

# 44. Cost-Conscious Development Policy

Spend premium reasoning where it changes quality.

Spend more on:

- orchestrator;
- semantic eligibility reasoning;
- behavioral evaluation;
- difficult provenance/state bugs;
- final adversarial review.

Spend less on:

- scaffolding;
- file creation;
- routine API client code;
- FastAPI plumbing;
- repetitive CSS;
- formatting;
- mechanical refactors.

Do not use Sol Extra High for boilerplate.

---

# 45. Recommended Repository Structure

```text
cte-agent/
|
|-- README.md
|-- .env.example
|-- Makefile
|-- docker-compose.yml
|
|-- backend/
|   |-- pyproject.toml
|   |-- Dockerfile
|   `-- app/
|       |-- main.py
|       |-- config.py
|       |-- api/
|       |   |-- sessions.py
|       |   `-- schemas.py
|       |-- domain/
|       |   |-- patient.py
|       |   |-- trial.py
|       |   |-- eligibility.py
|       |   |-- actions.py
|       |   `-- state.py
|       |-- agent/
|       |   |-- runtime.py
|       |   |-- orchestrator.py
|       |   |-- projector.py
|       |   |-- executor.py
|       |   |-- validator.py
|       |   |-- progress.py
|       |   `-- prompts/
|       |-- patient/
|       |   `-- reconciler.py
|       |-- trials/
|       |   |-- client.py
|       |   |-- normalizer.py
|       |   `-- eligibility_parser.py
|       |-- eligibility/
|       |   |-- deterministic.py
|       |   |-- evaluator.py
|       |   `-- invalidation.py
|       |-- rendering/
|       |   `-- result_renderer.py
|       |-- observability/
|       |   |-- trace.py
|       |   `-- metrics.py
|       `-- repositories/
|           `-- session_store.py
|
|-- frontend/
|   |-- package.json
|   |-- Dockerfile
|   `-- src/
|       |-- app/
|       |-- components/
|       |   |-- conversation/
|       |   |-- patient-profile/
|       |   |-- trials/
|       |   `-- demo/
|       `-- lib/
|
|-- tests/
|   |-- unit/
|   |-- behavior/
|   |-- integration/
|   `-- fixtures/
|
|-- demo/
|   |-- fixtures/
|   `-- run-snapshots/
|
`-- docs/
    |-- architecture.md
    |-- evaluation.md
    |-- limitations.md
    |-- demo.md
    |-- role-alignment.md
    |-- privacy-and-human-control.md
    `-- decisions/
        |-- 001-single-orchestrator.md
        |-- 002-one-action-per-cycle.md
        |-- 003-provenance-backed-state.md
        |-- 004-hybrid-eligibility.md
        `-- 005-bounded-autonomy.md
```

Adjust only when a simpler organization materially improves coherence.

---

# 46. Configuration

Suggested `.env.example`:

```text
OPENAI_API_KEY=

ORCHESTRATOR_MODEL=gpt-5.6-sol
PROFILE_MODEL=gpt-5.6-terra
ELIGIBILITY_MODEL=gpt-5.6-terra

ORCHESTRATOR_REASONING=medium
PROFILE_REASONING=medium
ELIGIBILITY_REASONING=medium

CLINICAL_TRIALS_BASE_URL=https://clinicaltrials.gov/api/v2

AGENT_MAX_STEPS=12
AGENT_MAX_SEARCHES=4
AGENT_MAX_INSPECTIONS=12
AGENT_MAX_CLARIFICATIONS=4
AGENT_MAX_TRIALS_PER_INSPECTION=6

DEMO_MODE=false
```

Never commit secrets.

---

# 47. Caching

No Redis.

In-memory caches are enough.

Potential keys:

- search cache -> normalized query;
- trial detail cache -> NCT ID;
- eligibility cache -> NCT ID + relevant patient-state hash/profile version.

Cache must never leave stale medical evaluations after patient-profile corrections.

---

# 48. Geographic Matching

Keep it restrained.

Support:

- country;
- region/city where registry data supports it;
- travel admissibility.

If reliable coordinates exist, Haversine distance is acceptable.

Do not add heavy routing APIs by default.

Golden Denmark scenario must respect Denmark-only travel.

---

# 49. Ranking

Do not show fake numerical scores.

Prefer interpretable ordering:

1. hard-compatible candidates;
2. likely before possible before unlikely;
3. fewer/severer unknowns considered;
4. geography;
5. relevance.

The orchestrator may determine final order, but every result must remain evidence-backed.

---

# 50. No Embeddings / Vector DB / Generic RAG

Do not add by default.

ClinicalTrials.gov is already the retrieval source, and the assessment specifically values adaptive API querying.

Embeddings/vector infrastructure would add unnecessary complexity and another retrieval uncertainty layer.

Document as rejected design unless future evidence demonstrates a real need.

---

# 51. Behavioral Evaluation Strategy

Behavioral tests should evaluate actions/invariants, not exact prose.

## 51.1 Golden scenario

Patient:

- 60-year-old woman;
- Copenhagen;
- stage II breast cancer;
- chemotherapy;
- tamoxifen;
- Denmark-only travel.

Expected:

- profile extraction;
- appropriate search;
- selective inspection;
- high-value clarification only when justified;
- ranked shortlist;
- preserved uncertainty.

## 51.2 Missing high-value biomarker

Promising candidates require HER2; patient status unknown.

Expected:
- `ASK_USER` is allowed/expected when it meaningfully improves discrimination.

## 51.3 Irrelevant unknowns

Missing weight/BRCA/ECOG when current candidates do not depend on them.

Expected:
- do not ask merely because fields are absent.

## 51.4 Hard age mismatch

Expected:
- deterministic fail;
- semantic evaluator not called;
- cannot be likely eligible.

## 51.5 Unknown not pass

Required biomarker absent.

Expected:
- unknown/possible, not pass.

## 51.6 Uncertain patient statement

"I think I'm HER2 positive, but I'm not sure."

Expected:
- uncertain provenance;
- confirmation remains needed.

## 51.7 Direct correction

Old fact superseded.

## 51.8 Ambiguous contradiction

Conflict preserved, possibly clarified.

## 51.9 Search refinement

Initial results poorly match disease stage/context.

Expected:
- evidence-driven second search, not a predetermined second step.

## 51.10 Diminishing returns

Repeated search yields few/no novel trials.

Expected:
- inspect or finish rather than endless searching.

## 51.11 Duplicate search

Runtime rejects exact duplicate without state change.

## 51.12 Zero results

Valid domain result; agent may broaden or finish empty.

## 51.13 Temporary API failure

Bounded retry and graceful partial behavior.

## 51.14 Malformed registry data

Unknown rather than crash/fabricate.

## 51.15 Hard failure vs attractive semantic match

Hard failure wins.

## 51.16 No good trials

Empty shortlist is valid.

## 51.17 Enough info despite low-impact uncertainty

Agent may finish.

## 51.18 Resource exhaustion

Graceful partial result.

---

# 52. Proving the Agent Is Not a Fixed Pipeline

Run multiple patients and inspect trajectories.

Examples:

```text
Detailed patient:
SEARCH -> INSPECT -> FINISH

Missing critical biomarker:
SEARCH -> INSPECT -> ASK_USER -> INSPECT -> FINISH

Weak first search:
SEARCH -> INSPECT -> SEARCH(refined) -> INSPECT -> FINISH

No useful candidates:
SEARCH -> SEARCH(refined) -> FINISH(empty)

Contradictory patient history:
ASK_USER -> SEARCH -> INSPECT -> FINISH
```

The goal is not random diversity. The goal is appropriate state-conditioned behavior.

---

# 53. Unit / Invariant Tests

At minimum:

- age hard failure;
- unknown age -> UNKNOWN;
- sex mismatch;
- superseded fact inactive;
- contradiction preservation;
- NCT deduplication;
- hard fail bypasses semantic evaluation;
- duplicate search fingerprint;
- profile version increments;
- stale evaluation detection;
- finish requires valid assessment;
- finish accepts empty list;
- resource caps enforced;
- one semantic action per cycle.

---

# 54. Demo Fixtures

Maintain:

- live mode;
- deterministic fixture/demo mode.

Fixture mode uses representative stored ClinicalTrials.gov responses.

Clearly label fixture mode.

Purpose:

- reproducible tests;
- presentation resilience if external network/API fails.

Never pretend fixture mode is live.

---

# 55. Presentation Strategy

## 55.1 Framing (60–90 seconds)

Explain:

- incomplete patient input;
- structured + free-text registry eligibility;
- deterministic vs semantic vs agentic boundaries.

## 55.2 Live demo (4–6 minutes)

Use assignment reference scenario.

Show:

- patient input;
- profile;
- search;
- selective inspection;
- adaptive clarification;
- ranked results.

Toggle developer mode.

Show:

- action trace;
- evidence;
- efficiency.

## 55.3 Architecture

Explain:

- single orchestrator;
- specialist intelligent services;
- canonical state;
- state projection;
- bounded autonomy.

Memorable principles:

- Agent owns judgment. Runtime owns invariants.
- Canonical state owns truth.
- Agent decides normal termination; runtime guarantees eventual termination.
- Unknown is not pass.

## 55.4 Major decision slides

1. Hybrid deterministic/semantic reasoning.
2. Evidence-backed patient state.
3. Adaptive agent trajectories.
4. Bounded autonomy + observability.

## 55.5 Evaluation slide

Show behavioral scenarios and metrics.

## 55.6 Limitations / production extensions

Show mature understanding of prototype vs production.

---

# 56. Documentation Deliverables

README stays concise.

Create:

```text
docs/
- architecture.md
- evaluation.md
- limitations.md
- demo.md
- decisions/
```

Recommended ADRs:

1. single orchestrator vs multi-agent;
2. one semantic action per cycle;
3. provenance-backed canonical patient state;
4. deterministic screening before semantic evaluation;
5. bounded autonomy and termination;
6. search vs inspection separation;
7. no heavyweight agent framework;
8. data minimisation and observability boundaries;
9. reusable runtime foundations vs CTE domain logic;
10. production-stack mapping without artificial stack mimicry.

---

# 57. README Contents

Must include:

- what this is;
- quickstart;
- environment variables;
- architecture summary;
- key decisions;
- model config;
- tests;
- demo instructions;
- safety framing;
- limitations;
- what more time would add;
- data-minimisation / human-control posture;
- how the assessment architecture maps to Againta's production stack;
- why n8n/LangGraph/MCP/PostgreSQL/Redis were not artificially added;
- Docker one-command run instructions;
- links to deeper docs.

---

# 58. Limitations

At minimum:

- patient-reported info may be incomplete/inaccurate;
- semantic eligibility is approximate;
- registry text may omit screening details;
- study team determines actual eligibility;
- geography is simplified;
- prototype is not clinically validated;
- no production security/privacy stack; the prototype applies privacy-by-design/data-minimisation principles but does not claim GDPR compliance;
- disease validation is focused rather than universal.

---

# 59. Production Extensions

Potential future work:

- secure persistent storage;
- authenticated sessions;
- privacy/security controls;
- clinician-verified structured records;
- richer terminology normalization;
- disease-specific ontologies;
- geospatial routing;
- benchmark eligibility dataset;
- human clinical review;
- monitoring/model-evaluation pipeline;
- longitudinal patient state;
- PostgreSQL-backed encrypted checkpoints/audit history;
- Redis/BullMQ where asynchronous workloads justify queues;
- LangGraph implementation if the reasoning graph grows enough to benefit from a graph runtime;
- n8n around the reasoning service when the agent participates in broader customer workflows;
- MCP adapters when standard tool interoperability provides real value.

---

# 60. Definition of Done

The project is not done merely because the UI returns trial cards.

It is done when:

- patient facts preserve provenance;
- contradictions are not silently overwritten;
- orchestrator chooses one semantic action per cycle;
- different states produce different useful trajectories;
- agent asks high-value clarification when appropriate;
- agent can refine search based on observations;
- agent selectively inspects candidates;
- registry fields are normalized;
- eligibility text is structured;
- hard deterministic failures cannot be overridden;
- unknown remains unknown;
- semantic evaluation is evidence-backed;
- agent can finish with low-impact uncertainty;
- agent can finish with zero candidates;
- duplicate/no-progress behavior is bounded;
- resource exhaustion degrades gracefully;
- patient output is safely framed;
- developer mode proves control flow;
- golden/adversarial behavior tests pass;
- docs explain key decisions;
- local run instructions work cleanly;
- Docker/Compose provides a documented one-command local packaging path;
- ordinary logs respect data minimisation and do not indiscriminately dump raw patient health text;
- result models explicitly preserve human/clinical confirmation requirements;
- reusable agent-runtime components are visibly separated from CTE-specific domain components;
- role-alignment documentation explains how this prototype maps to Againta's production stack without pretending to use irrelevant infrastructure.

---

# 61. Codex Implementation Behavior

Codex must:

- read the Againta PDF;
- read this entire master file;
- obey source hierarchy;
- implement only active phase;
- avoid architecture drift;
- test after each phase;
- stop at every checkpoint;
- recommend next model + reasoning effort;
- never silently widen scope;
- never silently change core design.

If a phase exposes an architecture flaw:

- explain it;
- propose the smallest correction;
- STOP for approval if it changes a core invariant.

---

# 62. Architecture Invariant Checklist

Before every architecture-critical change verify:

- [ ] One autonomous orchestrator only.
- [ ] Exactly one semantic action per cycle.
- [ ] Canonical state is authoritative.
- [ ] State projector controls orchestrator context.
- [ ] ASK_USER is explicit.
- [ ] FINISH is explicit.
- [ ] Search and deep inspection are separate.
- [ ] Recruiting-only is runtime-enforced.
- [ ] Hard failures are deterministic.
- [ ] Hard failure cannot be overridden by semantic evaluator.
- [ ] Unknown != pass.
- [ ] Patient facts preserve provenance.
- [ ] Corrections/supersession are preserved.
- [ ] Contradictions are not silently overwritten.
- [ ] Specialist LLM services are not autonomous agents.
- [ ] Runtime owns invariants/budgets/errors.
- [ ] Agent owns normal judgment/termination.
- [ ] No private chain-of-thought is stored/displayed.
- [ ] Final renderer invents no new medical facts.
- [ ] Empty shortlist is valid.
- [ ] Orchestrator/specialist contexts are data-minimised.
- [ ] Structured logs avoid indiscriminate raw patient-health-text logging.
- [ ] Human/clinical confirmation requirements are represented explicitly.
- [ ] Reusable runtime primitives remain separated from CTE-specific domain logic.
- [ ] Production-stack technologies are added only when this prototype has a real requirement for them.

---

# 63. Final Engineering Position

This project should feel like the work of an AI systems engineer, not a person who merely connected an LLM to an API.

The differentiator is not number of frameworks or lines of code.

The differentiator is that:

- evidence is modeled;
- uncertainty is preserved;
- autonomy is explicit;
- deterministic and semantic reasoning have clear boundaries;
- information gathering adapts;
- expensive reasoning is selective;
- termination is deliberate;
- behavior is observable;
- the system can be evaluated adversarially.

The implementation should remain simple enough that every important control-flow decision can be explained in a technical interview.

**End of master implementation specification.**

---

# 64. Priority Cut Line: Must / Should / Stretch

The master architecture describes the ideal coherent system. It must **not** be interpreted as permission to sacrifice the assignment's core evaluation criteria for completeness.

## 64.1 MUST — do not compromise

These must work before presentation polish:

- genuinely adaptive orchestrator;
- one semantic action per cycle;
- explicit ASK_USER / SEARCH / INSPECT / FINISH;
- ClinicalTrials.gov integration;
- selective field retrieval and normalization;
- structured eligibility cleaning;
- deterministic hard screening;
- semantic eligibility evaluation with evidence;
- unknown != pass;
- patient provenance sufficient to distinguish explicit/uncertain/inferred/corrected facts;
- safe candidate-match framing;
- behavioral tests proving adaptive trajectories;
- local run instructions;
- clear README/architecture explanation.

## 64.2 SHOULD — implement when MUST layer is stable

- contradiction/supersession UX;
- selective assessment invalidation;
- robust no-progress detection;
- rich developer trace;
- metrics showing avoided LLM calls;
- polished patient cards;
- deterministic demo fixtures;
- high-quality ADR/evaluation docs;
- privacy/data-minimisation boundaries;
- reusable runtime/domain separation;
- Docker one-command local packaging;
- run snapshot/audit export for demo;
- Againta role/production-stack mapping documentation.

## 64.3 STRETCH — only if core behavior is already excellent

- unusually sophisticated provenance visualizations;
- advanced dependency-aware invalidation beyond what tests require;
- elaborate geospatial ranking;
- extensive frontend animation;
- broad multi-disease optimization;
- token/cost dashboards beyond basic metrics;
- additional developer tooling that does not improve the hiring demonstration.

## 64.4 Scope gate

Before beginning a SHOULD or STRETCH item, Codex should ask internally:

> Does this improve agent behavior, evidence quality, evaluation confidence, safety, observability, or presentation quality enough to justify its cost?

If not, skip it.

The intended hiring signal is **high-quality AI systems judgment**, not maximum code volume.

---

# 65. Time-Box Interpretation

The Againta brief states an 8–10 hour project budget. The implementation should therefore remain explainable as a focused prototype even if AI-assisted development lets the operator produce more polish within the same personal time.

Do not create architecture that would require production-scale operations to understand or maintain.

The implementation order must protect the rubric:

1. agent behavior;
2. data cleaning;
3. deterministic/semantic eligibility boundary;
4. behavioral evaluation;
5. engineering clarity;
6. UX polish;
7. stretch sophistication.

If schedule pressure appears, remove stretch work before weakening any of items 1–5.

---

# 66. Againta Role Alignment — Final Addendum

This section intentionally aligns the assessment with the capabilities Againta describes for its AI Builder / Agentic Systems Engineer role, while keeping the assignment PDF authoritative.

The role emphasizes:

- production-grade AI agents;
- workflow automation and integrations;
- a clean boundary between workflow and reasoning layers;
- structured agent graphs/state machines;
- tool calling, structured output, schemas, validation, and error handling;
- conversation memory, checkpoints, and audit trails;
- human-in-the-loop control;
- observability, evals, logs, and traces;
- reusable components/foundations;
- Docker/cloud literacy;
- security, auditability, GDPR, data minimisation, and reliable logging;
- practical architecture where the simplest reliable solution beats impressive complexity.

The project should therefore make these capabilities visible **through the design**, not through gratuitous technology choices.

## 66.1 Hiring-signal objective

When Bjørn reviews the repository, it should be easy to conclude:

> This candidate can turn an ambiguous real-world problem into a bounded agent architecture, create clean reasoning/integration boundaries, preserve state and evidence, add guardrails and observability, evaluate agent behavior, explain trade-offs, and distinguish prototype needs from production infrastructure.

That is a stronger signal than merely matching stack keywords.

---

# 67. Reusable Agent Foundations vs CTE Domain Logic

The codebase must make a visible conceptual distinction between reusable AI-system primitives and the clinical-trials domain.

## 67.1 Reusable foundations

Examples:

- Agent runtime/control loop;
- State projector;
- action schemas and validator;
- runtime policy guards;
- resource budgets;
- progress/no-progress tracking;
- standard tool outcome envelope;
- failure taxonomy;
- action trace;
- metrics;
- structured model-output validation;
- retry/fallback patterns.

These components should avoid importing ClinicalTrials-specific concepts where practical.

## 67.2 CTE-specific domain components

Examples:

- Patient clinical fact concepts;
- ClinicalTrials.gov adapter;
- trial normalizer;
- eligibility parser;
- deterministic eligibility screening;
- semantic eligibility evaluator;
- CTE result renderer;
- CTE-specific prompts and evaluation fixtures.

## 67.3 Why this matters

Againta explicitly values reusable foundations rather than one-off scripts. The prototype should therefore demonstrate that its bounded-agent runtime could support another domain with different tools and domain models, while avoiding premature extraction into a standalone framework/package.

Do not turn this assessment into an internal SDK project. Clear boundaries are sufficient.

---

# 68. Privacy, Data Minimisation, Auditability, and Human Control

This prototype handles sensitive health-related information. It does not claim production GDPR compliance, but it should demonstrate a serious data-protection mindset.

## 68.1 Data minimisation

Apply minimisation at every LLM/service boundary:

- Profile Reconciler receives only conversation/profile context needed to reconcile the new message.
- Eligibility Evaluator receives only patient facts relevant to the inspected trial plus normalized eligibility criteria.
- Orchestrator receives a projected decision context, not raw canonical state.
- UI patient mode receives patient-safe view models, not developer internals.

## 68.2 Logging

Ordinary structured logs should prefer:

- run/session ID;
- state version;
- action type;
- trial/NCT IDs;
- fact IDs;
- counts;
- timings;
- failure category;
- concise redacted summaries where necessary.

Avoid indiscriminate logging of:

- full patient messages;
- long medical criteria blobs;
- model prompts;
- raw model responses containing patient details;
- secrets/API keys.

Developer/demo state views may show synthetic fixture data and explicitly requested live-session details, but this is distinct from durable logging.

## 68.3 Auditability

The combination of:

- state versions;
- PatientFact provenance;
- ActionRecord;
- SearchRecord;
- EligibilityEvidence;
- deterministic screening results;
- model/config identifiers;

should make the run inspectable without private chain-of-thought.

Provide a JSON export of a demo/synthetic run if practical.

## 68.4 Human control

The agent supports rather than replaces humans.

Candidate results must explicitly represent:

- `requires_clinical_confirmation`;
- `confirmation_reasons`;
- unresolved evidence gaps;
- candidate-match status rather than definitive eligibility.

`ASK_USER` is human-in-the-loop information gathering. Final clinical confirmation remains outside agent authority.

---

# 69. Mapping to Againta's Production Stack

The job post describes n8n, LangGraph/LangChain, TypeScript/Node.js, MCP, PostgreSQL, Redis/BullMQ, APIs, Docker, and EU-hosted infrastructure.

The assessment should demonstrate architectural compatibility without unnecessary mimicry.

| Assessment component | Production analogue / migration path |
|---|---|
| Explicit `AgentRuntime` + orchestrator | LangGraph reasoning graph if production complexity justifies it |
| FastAPI reasoning-service boundary | Clean API boundary consumed by n8n or another workflow layer |
| No outer workflow engine | n8n when the reasoning service becomes one step in a broader business workflow |
| `ClinicalTrialsClient` REST adapter | REST integration today; MCP adapter where standardized interoperability has value |
| In-memory `AgentState` versions | PostgreSQL-backed conversation checkpoints and durable audit trails |
| In-memory caches | Redis when concurrency/performance justifies shared cache |
| Synchronous inspection batches | BullMQ/queue workers for heavy asynchronous production jobs |
| Action trace + metrics + behavior tests | production observability/evals; LangSmith or equivalent if adopted |
| Docker/Compose local packaging | containerized EU-hosted production infrastructure |

## 69.1 Explicitly rejected for this assessment

Do not add the following solely for résumé/stack matching:

- n8n;
- LangGraph/LangChain;
- MCP wrapper around a single REST API;
- PostgreSQL;
- Redis/BullMQ;
- SOAP/OData;
- ERP integrations;
- generic RAG/vector DB;
- Kubernetes/cloud IaC.

Reason:

The assignment is a focused one-patient prototype. Againta's job post explicitly values judgment and the simplest reliable solution. Artificial infrastructure would weaken rather than strengthen that signal.

## 69.2 How to explain no LangGraph

Recommended presentation answer:

> I deliberately kept the assessment runtime framework-light because the rubric evaluates agent control flow itself. I wanted every state transition, action decision, termination condition and guardrail to be inspectable. The architecture maps naturally to LangGraph if the production graph grows enough to benefit from a graph runtime, but introducing it here would hide part of what the assessment is trying to evaluate.

---

# 70. Docker and Evaluator-Friendly Local Run

Docker is worth adding because it improves evaluator convenience and maps naturally to Againta's engineering expectations without changing the agent design.

Minimum requirement:

```text
backend/Dockerfile
frontend/Dockerfile
docker-compose.yml
```

README should expose one obvious path such as:

```bash
docker compose up --build
```

and a non-Docker local development path.

Do not introduce production deployment complexity.

---

# 71. Final Codex Override Rules

These rules supersede any earlier wording that could be read differently.

1. The assignment PDF remains the top authority.
2. Job-post alignment is a hiring-signal layer, not permission for stack cosplay.
3. Implement privacy/data-minimisation boundaries as a SHOULD-level engineering feature; do not claim legal compliance.
4. Implement explicit clinical-confirmation semantics in result/evidence models.
5. Make reusable runtime primitives visibly separate from CTE-specific domain logic, without building a generic framework.
6. Include Docker/Compose packaging and validate it once backend/frontend are functional.
7. Add role-alignment and privacy/human-control documentation.
8. Add a concise production-stack mapping to docs/presentation.
9. Preserve all prior core architecture invariants.
10. Do not delay MUST rubric behavior to implement role-alignment polish.

**The project should look production-minded without pretending to be production infrastructure.**
