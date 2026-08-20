# Privacy, data minimisation, auditability, and human control

This prototype handles sensitive health-related information. It **does not claim
production GDPR compliance**. It does demonstrate a serious data-protection
mindset, applied as an engineering constraint rather than a disclaimer.

## Data minimisation

Minimisation is applied at every model and service boundary. Each component
receives only what its job requires.

| Boundary | Receives | Does not receive |
|---|---|---|
| Profile Reconciler | The new patient message, active facts, current conflicts, the pending question, relevant previous facts | Trials, search state, budgets, action history |
| Eligibility Evaluator | Patient facts relevant to *this* trial, that trial's normalized criteria, its deterministic screening result | Other candidates, search budget, conversation, global action history |
| Orchestrator | A projected decision context | Raw canonical state, raw registry JSON, giant criteria blobs, full conversation history |
| Patient UI | Patient-safe view models | Developer internals, provenance enums, raw evidence structures |

This is not only a privacy property. It is also why each component is testable
and why its failures are diagnosable.

## Logging

Ordinary structured logs prefer:

- run / session ID
- state version
- action type
- trial / NCT IDs
- fact IDs
- counts, timings
- failure category
- concise redacted summaries where a human-readable line is genuinely needed

Ordinary logs avoid:

- full patient messages
- long medical criteria blobs
- model prompts
- raw model responses containing patient details
- secrets and API keys

Referencing facts by ID rather than by content is the default. Developer/demo
state views may show synthetic fixture data and details of an explicitly
requested live session — that is a deliberate, scoped exception, and it is
distinct from durable logging.

## Auditability

A run should be reconstructable without exposing private model reasoning. The
combination that makes that possible:

- `state_version` on every meaningful change
- `PatientFact` provenance — source type, certainty, evidence text, supersession
- `ActionRecord` — action, arguments, `decision_summary`, timings, state deltas
- `SearchRecord` — intent, normalized parameters, novel vs duplicate results
- `EligibilityEvidence` — criterion, outcome, patient fact IDs, reasoning type
- deterministic screening results
- model and config identifiers on each assessment

**No private chain-of-thought is ever stored or displayed.** `decision_summary`
and `search_intent` are concise structured explanations the agent writes
deliberately for the record. They are outputs, not a leak of hidden reasoning.

A JSON run-snapshot export captures all of the above for a synthetic run, so a
reviewer can inspect behaviour without re-running models.

## Human control

The agent supports humans; it does not replace them.

- `ASK_USER` is human-in-the-loop information gathering, and it genuinely pauses
  execution. The patient can always answer "I don't know" or "I'm not sure" —
  uncertainty is a valid answer, recorded as such, not a dead end.
- Candidate results explicitly represent `requires_clinical_confirmation`,
  `confirmation_reasons`, and unresolved evidence gaps. These are structural
  fields, not UI copy that could be dropped in a redesign.
- Results are **candidate matches**, never confirmed eligibility. Final clinical
  confirmation sits outside the agent's authority, with the study team.
- Uncertain or inferred facts are shown back to the patient with an affordance to
  correct them.

## What production would require

Named honestly rather than hand-waved:

- explicit legal basis and patient consent for processing health data
- EU-hosted or self-hosted inference, or a data-processing agreement covering it
- encryption at rest and in transit for any persisted state
- retention limits and deletion, plus data-subject request handling
- authenticated sessions and access control
- audit-grade tamper-evident logging
- a DPIA, since this is health data and automated assessment

See [limitations.md](limitations.md).
