# Eligibility and safety

This document explains the boundary between clinical interpretation and runtime
enforcement. For the wider control loop, see [Architecture](architecture.md).

> **The model interprets clinical criteria. Code determines what those findings
> are allowed to mean.**

## Two-stage eligibility

```mermaid
flowchart LR
    D[Discovered trial] --> S[Structured deterministic screen]
    S -->|Hard mismatch| R[Hard reject<br/>zero semantic LLM calls]
    S -->|Pass or unknown| I[Inspect full eligibility]
    I --> E[Semantic criterion evaluation]
    E --> J[Criterion judgments<br/>with patient evidence]
    J --> C[Deterministic classification]
    C --> P[Provisional candidate result]
```

The order is deliberate:

1. [`deterministic.py`](../backend/app/eligibility/deterministic.py) checks
   machine-readable facts such as age, sex, healthy-volunteer status, and
   recruiting status.
2. A decisive mismatch stops there. The trial does not consume an eligibility
   model call.
3. [`evaluator.py`](../backend/app/eligibility/evaluator.py) interprets the
   inspected inclusion and exclusion text criterion by criterion.
4. Typed code aggregates those judgments into `LIKELY_ELIGIBLE`,
   `POSSIBLY_ELIGIBLE`, or `LIKELY_NOT_ELIGIBLE`. The middle label is the
   uncertainty-bearing candidate state, not a soft pass.

The result is screening support, never a definitive eligibility decision.
Trial teams remain responsible for final screening.

## UNKNOWN is a first-class result

`UNKNOWN` means the available evidence does not justify either pass or fail. It
is not a soft pass.

- Missing patient evidence stays unknown.
- Unreadable registry values stay unknown.
- Explicitly unknown patient answers remain unknown.
- Contradictory facts produce a conflict rather than silent precedence.
- Inferences are provenance-labelled and cannot replace stronger evidence.

The deterministic screen therefore follows a conservative rule: a stated age,
sex, or healthy-volunteer value that cannot be read must never silently become
`PASS`/`NOT_APPLICABLE` when the correct state is uncertainty.

## Criterion kind and materiality

The evaluator describes each criterion along two independent axes:

- **Kind:** `CLINICAL` or `ADMINISTRATIVE`.
- **Materiality:** how much an unresolved criterion may affect candidacy.

Runtime code derives effective materiality conservatively: an unresolved
`CLINICAL` requirement is material even if the model labels it `MINOR`.
Administrative criteria retain their structured materiality judgment, so an
optional logistical unknown does not automatically cap an otherwise strong
candidate. The adversarial matrix is in
[`test_adversarial_review.py`](../tests/behavior/test_adversarial_review.py).

## Askability is separate from satisfaction

A criterion may be unresolved without being appropriate to ask directly. The
system separately considers whether a question is:

- material to a candidate trial;
- answerable by the patient;
- safe and understandable without clinical interpretation;
- novel rather than already answered or previously declined.

That policy lives in
[`askability.py`](../backend/app/eligibility/askability.py). It prevents the
agent from turning every missing field into a questionnaire, while preserving
uncertainty in the eligibility result.

## Evidence, correction, and invalidation

```mermaid
flowchart LR
    E[Explicit fact] --> P[Canonical profile vN]
    U[Uncertain fact] --> P
    X[Explicit unknown] --> P
    C[Conflict] --> P
    I[Inference] --> P
    P --> Q[Clarification or correction]
    Q --> N[Canonical profile vN+1]
    N --> D[Dependency comparison]
    D -->|Relevant fact changed| V[Invalidate affected assessments]
    D -->|Unrelated fact changed| K[Keep unaffected assessments]
```

Every patient fact carries provenance. The profile reconciler creates a new
canonical version after an answer or correction. The invalidation layer then
reopens only assessments that depended on the changed concept; unrelated work
is retained. An explicit “I don't know” is also a real state transition and
invalidates any prior unsupported assumption.

Relevant code:

- [`reconciler.py`](../backend/app/patient/reconciler.py) — evidence-backed
  profile reconciliation.
- [`patch.py`](../backend/app/patient/patch.py) — typed profile corrections.
- [`invalidation.py`](../backend/app/eligibility/invalidation.py) — targeted
  assessment invalidation.
- [`state.py`](../backend/app/domain/state.py) — canonical agent state.

## Runtime safety boundary

The agent chooses the next meaningful action. The runtime owns the invariants:

- exactly one action per cycle;
- typed action validation;
- bounded searches, inspections, clarifications, and total steps;
- duplicate-action suppression;
- selective inspection limits;
- dependency failure is distinct from a legitimate empty result;
- no final result claims definitive eligibility;
- no hidden reasoning, raw provider object, or raw registry record crosses the
  patient-facing API.

In short: **agent owns judgment; runtime owns invariants**.

## Safety evidence

The deterministic, evaluator, invalidation, askability, adversarial, and API
boundaries are exercised by the normal test suite. See
[Evaluation](evaluation.md) for the concise validation summary and
[Privacy and human control](privacy-and-human-control.md) for disclosure and
data-minimisation details.
