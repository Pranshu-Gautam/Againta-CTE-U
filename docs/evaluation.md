# Evaluation

## Executive validation summary

The source tree and committed evidence are the authority for this report. These
are the repository's existing verified results; no provider benchmark suite is
required to read or present them.

| Boundary | Evidence | Result |
|---|---|---|
| Backend behavior and invariants | `python -m pytest` | 781 passed; 64 live tests skipped |
| Frontend behavior | `npm --prefix frontend test -- --run` | 36 passed |
| Python quality | Ruff + strict mypy | Clean; 50 source files type-checked |
| Frontend quality | ESLint + TypeScript + production build | Direct ESLint configuration, clean typecheck, successful Next.js build |
| Adaptive trajectories | Recorded fixture runs + behavior tests | Search, refine, inspect selectively, ask, resume, finish, and honest empty |
| Safety boundary | Unit, integration, behavior, and adversarial tests | Hard reject bypasses LLM; unknown stays unknown; correction invalidates targeted work |
| Registry | Mocked contract tests + opt-in live smoke | Field-limited discovery and selective detail fetching |
| Controlled demo | Normal composition root with `REGISTRY_MODE=fixture` | Same API/runtime/evaluator; registry implementation only is replaced |
| Container handoff | Compose config/build/smoke | Both images built and the controlled container path completed in recorded validation |

Raw test count is only one signal; the behavioral evidence below is the more
important one.

## What demonstrates genuine agent behavior

The orchestrator chooses one typed action per cycle from `SEARCH_TRIALS`,
`INSPECT_TRIALS`, `ASK_USER`, and `FINISH`. Runtime guards validate and bound
that choice; they do not prescribe the ordinary sequence.

Observed and regression-tested shapes include:

```mermaid
flowchart LR
    A[Detailed patient] --> A1[SEARCH] --> A2[INSPECT] --> A3[FINISH]
    B[Material gap] --> B1[SEARCH] --> B2[INSPECT] --> B3[ASK USER] --> B4[resume] --> B5[FINISH]
    C[Contradiction] --> C1[ASK USER] --> C2[SEARCH]
    D[Poor first query] --> D1[SEARCH] --> D2[refined SEARCH] --> D3[INSPECT or FINISH]
    E[No candidates] --> E1[SEARCH] --> E2[refined SEARCH] --> E3[FINISH EMPTY]
```

Specific evidence:

- **Ask before search when warranted:** a material contradiction in canonical
  state can make clarification the highest-value first action.
- **Selective inspection:** discovery returns summaries; the model selects a
  bounded subset for full eligibility retrieval.
- **Search broadening:** an over-narrow or unproductive query can be revised
  instead of mechanically repeated.
- **Honest empty result:** the agent can finish with no candidates after useful
  search effort; dependency failure is a different state.
- **Resume and correction:** a user answer continues the same session. A later
  correction creates a new profile version and invalidates only dependent
  assessments.
- **Bounded termination:** duplicate suppression and resource budgets prevent
  unproductive loops without choosing the normal next action for the model.

Behavior suites live under [`tests/behavior`](../tests/behavior). They assert
state transitions and invariants rather than exact model prose.

## Controlled golden evidence

The fixture registry makes the data repeatable while leaving model action choice
live. The committed snapshots contain no patient text, prompts, raw model
output, or hidden reasoning.

| Scenario | Recorded trajectory | What it proves |
|---|---|---|
| `A-strong-shortlist` | `SEARCH → INSPECT → ASK_USER → FINISH` | A selective, multi-turn path to provisional candidates |
| `B1-clarification-asked` | Search/inspect followed by a material question | Questions emerge from inspected criteria |
| `B2-clarification-answered` | Same session resumes after the answer | Conversation state and assessment invalidation survive turns |
| `C-honest-empty` | `SEARCH → refined SEARCH → FINISH` | Empty fixture evidence is reported honestly |

The strongest recorded example is
[`A-strong-shortlist.json`](../demo/run-snapshots/A-strong-shortlist.json):

| Metric | Recorded value |
|---|---:|
| Discovered | 6 |
| Inspected | 2 |
| Semantic evaluations | 2 |
| Clarifications | 1 |
| Provisional candidates | 2 |
| Hard rejects | 0 |
| Avoided semantic calls | 0 |
| Failures | 0 |

Those values describe this snapshot only. They are not claimed as a fixed or
guaranteed trajectory.

## Eligibility and safety evidence

### Deterministic before semantic

A conclusive structured mismatch is rejected without an eligibility-model call.
The executor records both hard rejects and avoided calls. Candidates that pass
or remain unknown proceed to semantic evaluation of the full criteria.

### Registry unknown safety

Malformed or unreadable structured fields are tested at the normalization and
screening boundary. A stated age, sex, or healthy-volunteer value that cannot
be read must not silently become a pass when uncertainty is the only defensible
result.

### Materiality adversarial matrix

Adversarial cases verify that unresolved clinical requirements cannot remain
harmless merely because a model labels them `MINOR`. Administrative criteria
retain their structured materiality judgment, and whether a criterion is
reasonable to ask the patient remains a separate decision.

### Corrections and explicit unknowns

The invalidation tests cover post-completion correction, new answers, and an
explicit “I don't know.” An affected assessment becomes stale and is eligible
for targeted reevaluation; unrelated assessments remain reusable.

See [Eligibility and safety](eligibility-and-safety.md) for the design.

## Registry validation

The ClinicalTrials.gov adapter separates cheap, field-limited discovery from
full-study inspection. Tests cover:

- request parameters and status/location filters;
- pagination and duplicate handling;
- incomplete and malformed payload normalization;
- rate-limit and dependency-failure behavior;
- retention of original eligibility text;
- conservative conversion of unreadable fields.

The opt-in live smoke checks the current external contract without making the
deterministic suite network-dependent:

```bash
CTE_LIVE_REGISTRY=1 python -m pytest -m live tests/integration
```

## Live model validation

The golden suite uses controlled synthetic registry data and the configured
provider. It validates action choice and end-to-end composition without making
exact probabilistic trajectories a test contract:

```bash
CTE_LIVE_MODEL=1 python -m pytest -m live tests/behavior/test_golden_scenarios.py -s
```

Assertions focus on outcomes that must remain true: selected studies were
actually inspected, hard failures do not appear in the shortlist, the session
resumes, and a legitimate empty result remains possible.

## Privacy and API validation

API tests verify that patient-facing responses expose only safe DTOs. They do
not expose prompts, hidden reasoning, raw provider responses, or complete raw
registry records. Run snapshots use summaries and aggregate metrics. Synthetic
records are visibly labelled and have no fabricated ClinicalTrials.gov links.

See [Privacy and human control](privacy-and-human-control.md).

## How to reproduce

Run the deterministic handoff matrix from the repository root:

```bash
python -m pytest
python -m ruff check .
python -m mypy
npm --prefix frontend test -- --run
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
python scripts/check_scaffold.py
```

For the interview flow, use the exact controlled-mode instructions in
[Demo runbook](demo.md).
