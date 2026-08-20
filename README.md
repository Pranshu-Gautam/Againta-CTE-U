# CTE Agent

**Evidence-grounded autonomous clinical-trial candidate matching.**

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)
![Backend tests](https://img.shields.io/badge/backend_tests-781_passing-2E7D32)
![Ruff](https://img.shields.io/badge/Ruff-passing-2E7D32)
![mypy](https://img.shields.io/badge/mypy-strict-2E7D32)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED)

Python 3.12 · FastAPI · Pydantic · OpenAI-compatible structured outputs ·
ClinicalTrials.gov v2 · Next.js 16 · React 19 · Docker Compose

The CTE Agent helps a patient turn a plain-language description into a ranked,
evidence-backed shortlist of recruiting clinical trials to discuss with a
doctor or study team. It returns **candidate matches**, never a definitive
eligibility decision or medical advice.

## What it does

A patient describes their diagnosis, treatment history, test results, and
travel constraints in their own words. A Profile Reconciler converts that
message into canonical facts with provenance: explicit, uncertain, unknown,
inferred, corrected, or conflicting.

One autonomous orchestrator then chooses exactly one action at a time:
`SEARCH_TRIALS`, `INSPECT_TRIALS`, `ASK_USER`, or `FINISH`. It decides the
ClinicalTrials.gov query, which candidates deserve deeper inspection, whether
a missing fact is worth asking about, and when enough evidence exists to stop.

Structured constraints such as age, sex, recruiting status, and travel
compatibility are checked in code. Free-text criteria such as biomarkers,
disease stage, prior treatment, washout periods, and organ function are
interpreted semantically. Code then applies deterministic classification rules
to those findings, preserving uncertainty and preventing semantic reasoning
from overriding a hard mismatch.

## Architecture

```mermaid
flowchart LR
    P[Patient description] --> R[Profile Reconciler]
    R --> S[(Canonical Agent State)]
    S --> X[Decision-relevant projection]
    X --> O[Autonomous Orchestrator]
    O --> A{One action}
    A -->|SEARCH| D[Lightweight discovery]
    A -->|INSPECT| I[Selective deep inspection]
    A -->|ASK| Q[Clarifying question]
    A -->|FINISH| F[Result renderer]
    D --> S
    Q --> R
    I --> H[Deterministic screening]
    H --> E[Semantic evaluator]
    E --> S
    F --> C[Candidate matches]
```

Four rules anchor the design:

- **Agent owns judgment. Runtime owns invariants.**
- **Canonical state owns truth.**
- **Unknown is uncertainty, not eligibility.**
- **Discovery is cheap. Deep inspection is selective.**

The Profile Reconciler and Eligibility Evaluator use models, but they are not
agents: they cannot choose the next action, search, address the patient, or end
the run. The orchestrator alone controls normal sequencing and termination.

## Why this is an agent, not a fixed pipeline

The runtime does not schedule a normal sequence. It validates the action chosen
by the model, executes it, records the observation, updates canonical state,
and asks again. Different state shapes have produced different appropriate
trajectories:

```mermaid
flowchart TB
    A[Detailed, sufficient evidence] --> A1[SEARCH → INSPECT → FINISH]
    B[Material fact missing after inspection] --> B1[SEARCH → INSPECT → ASK_USER]
    B1 --> B2[Patient answer → targeted re-evaluation → FINISH]
    C[Contradictory diagnosis] --> C1[ASK_USER → SEARCH → INSPECT → FINISH]
    D[Over-narrow first query] --> D1[SEARCH → refined SEARCH → FINISH EMPTY]
    E[No useful candidates] --> E1[SEARCH → refined SEARCH → FINISH EMPTY]
```

Runtime guards bound behavior without dictating it: typed actions, recruiting-
only enforcement, duplicate blocking, search/inspection/question budgets,
no-progress detection, and eventual termination. Behavioral tests assert
actions and invariants rather than exact prose or a scripted path.

## Eligibility reasoning

```mermaid
flowchart LR
    D[Discovered candidate] --> S[Structured constraints]
    S --> H{Hard mismatch?}
    H -->|Yes| R[Likely not eligible]
    R --> Z[Zero semantic LLM calls]
    H -->|No or unknown| T[Parsed free-text criteria]
    T --> M[Semantic criterion judgments]
    M --> P[Deterministic policy]
    P --> L[Likely / possibly / likely not eligible]
```

> **The model interprets clinical criteria. Code determines what those findings
> are allowed to mean.**

A material `UNKNOWN` cannot become `LIKELY_ELIGIBLE`. A deterministic hard
failure cannot be overruled. When structured screening settles a candidate,
semantic evaluation is skipped and the avoided call is counted.

Deep detail: [eligibility and safety](docs/eligibility-and-safety.md).

## Evidence, corrections, and targeted invalidation

```mermaid
flowchart LR
    E[Explicit fact] --> P[(Canonical profile vN)]
    U[Uncertain fact] --> P
    K[Explicit unknown] --> P
    C[Conflict] --> P
    I[Grounded inference] --> P
    P --> Q[Clarification or correction]
    Q --> N[(Canonical profile vN+1)]
    N --> T[Invalidate only dependent assessments]
    T --> R[Re-evaluate affected candidates]
```

Facts are never silently overwritten. Corrections supersede earlier evidence;
ambiguous contradictions preserve both claims; explicit “I don't know” remains
unknown. Assessments record their fact dependencies, so a correction reopens
only conclusions that depended on what changed.

## Quickstart

### Prerequisites

- Python 3.12+
- Node.js 20.19+
- An API key for the configured model provider
- Optional: Docker Desktop

### Install

From the repository root:

```bash
python -m pip install -e "backend[dev]"
npm --prefix frontend ci
```

Copy `.env.example` to `.env` and set `OPENAI_API_KEY`.

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

macOS/Linux:

```bash
cp .env.example .env
```

### Run

Terminal 1:

```bash
python -m uvicorn app.main:app --app-dir backend --port 8000
```

Terminal 2:

```bash
npm --prefix frontend run dev
```

Open `http://localhost:3000`. The API is at `http://localhost:8000`, its
interactive documentation at `http://localhost:8000/docs`, and process health
at `http://localhost:8000/health`.

### Docker

After creating `.env`, one command builds and serves both applications:

```bash
docker compose up --build
```

For the controlled demo, set `REGISTRY_MODE=fixture` in `.env` first. Verify
the resolved configuration with `docker compose config`, then open
`http://localhost:3000`. If a locally cached backend layer ever appears stale,
rebuild it once with `docker compose build --no-cache backend`.

### Quality checks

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

## Controlled demo

`REGISTRY_MODE=fixture` switches only the data source. The same frontend, API,
canonical state, orchestrator, runtime, deterministic screener, semantic
evaluator, and result renderer still run. The registry records are controlled;
the model's actions are live. **The registry data is controlled for
reproducibility; the agent still makes its decisions live.** This is not a
scripted UI replay.

Windows PowerShell:

```powershell
$env:REGISTRY_MODE = "fixture"
python -m uvicorn app.main:app --app-dir backend --port 8000
```

macOS/Linux:

```bash
REGISTRY_MODE=fixture python -m uvicorn app.main:app --app-dir backend --port 8000
```

The `/health` response reports `registry_mode: fixture`. Every demonstration
record is marked synthetic, has no ClinicalTrials.gov link, and is labelled
“Demonstration record — not a real study” in the UI.

Recommended synthetic patient:

> I am a 64 year old woman in Copenhagen with hormone-receptor-positive,
> HER2-negative breast cancer. I am postmenopausal. I finished surgery and
> chemotherapy, and I have been taking tamoxifen for three years as adjuvant
> treatment. The cancer was stage 2 and has not spread. I am fully active and
> willing to attend study visits. I can travel within Denmark but not abroad.

The exact trajectory is probabilistic. A useful clarification response, if
asked, is:

> My HER2 immunohistochemistry score was 1+, and I have never taken an
> aromatase inhibitor.

See the [demo runbook](docs/demo.md) for the presenter narrative and fallbacks.

### Recorded synthetic example

This compact trace comes from
[`A-strong-shortlist.json`](demo/run-snapshots/A-strong-shortlist.json); no
patient message, prompt, raw model output, or hidden reasoning is stored.

```text
Patient
  ↓
SEARCH_TRIALS                  6 discovered
  ↓
INSPECT_TRIALS                2 inspected · 2 semantically evaluated
  ↓
ASK_USER                      1 material clarification
  ↓
Patient response              same canonical session resumes
  ↓
FINISH                        2 provisional candidate trials

Hard rejected: 0 · LLM calls avoided: 0 · Failures: 0
```

## Evaluation snapshot

| Evidence | Verified result |
|---|---|
| Backend deterministic suite | 781 passed; 64 opt-in live tests skipped |
| Frontend behavior | 36 tests passed |
| Python static analysis | Ruff clean; mypy strict clean across 50 source files |
| Frontend static/build | TypeScript clean; Next.js production build passed |
| Agent behavior | Search refinement, selective inspection, clarification, honest empty results, correction/resume, bounded termination |
| Deterministic efficiency | Hard-incompatible candidates bypass semantic evaluation; avoided calls are measured |
| Registry validation | Field-limited client tests plus opt-in live ClinicalTrials.gov smoke |
| Controlled demo | Fixture registry at the normal composition root; unchanged agent/runtime path |
| Reproducibility | Synthetic fixtures and privacy-safe run snapshots |

The [evaluation report](docs/evaluation.md) starts with the final validation
summary and keeps detailed behavioral, adversarial, live, and golden evidence
below it.

## Assignment mapping

| Assignment requirement | Implementation |
|---|---|
| Patient free-text interface | Next.js intake, clarification, correction, result, and “How it works” views |
| Agent-controlled process | `agent/orchestrator.py`, `runtime.py`, typed action union, state projector |
| Model-selected queries | `SearchTrialsAction` → field-limited ClinicalTrials.gov client |
| Selective deep reading | Separate discovery and inspection operations; bounded selected IDs |
| Eligibility cleaning | `trials/normalizer.py`, `eligibility_parser.py`, typed criteria with original text retained |
| Hard/soft reasoning split | `eligibility/deterministic.py` before `eligibility/evaluator.py` |
| Ranked provisional output | Deterministically constrained classifications, rationale, relevant recruiting location, verification link |
| Safety and uncertainty | First-class unknowns, provenance, evidence grounding, confirmation language, honest empty/failure states |

The full [requirements matrix](docs/requirements-matrix.md) maps each brief item
to code, evidence, and `PASS` / `PARTIAL` / `OUT OF SCOPE` status.

## Repository structure

```text
backend/app/
  agent/          orchestrator, projector, validator, bounded runtime
  domain/         canonical patient, trial, eligibility, action, and state models
  patient/        provenance-aware profile reconciliation and corrections
  trials/         ClinicalTrials.gov client, fixture registry, cleaning, parsing
  eligibility/    deterministic screening, semantic evaluation, invalidation
  rendering/      patient-facing result projection
  api/            thin FastAPI transport and safe DTOs
  observability/  action trace, run metrics, privacy-safe snapshots
frontend/         Next.js patient UI and evaluator “How it works” view
tests/            unit invariants, agent behavior, adapter integration, live gates
demo/             controlled registry fixtures and safe recorded run evidence
docs/             architecture, safety, evaluation, demo, requirements, limitations
```

## Known limitations

- This is not clinically validated; the study team determines eligibility.
- Sessions are in memory; there is no authentication, database, or durable audit store.
- Semantic eligibility interpretation is approximate and registry records can be incomplete.
- Disease terminology coverage is focused, with hand-built concept families.
- Location selection returns a **relevant recruiting location**, not true distance-ranked nearest-neighbor search.
- Registry dates are not fetched or normalized because the current matcher does not use them.
- Live results and model trajectories vary; controlled mode stabilizes only the registry.

See [limitations and prioritized next work](docs/limitations.md).

## Safety and privacy

Every response frames results as candidates for clinical confirmation. Unknown
never becomes pass, an empty shortlist never means “no treatment options,” and
dependency failures are distinct from valid empty results. The application
does not expose prompts, hidden reasoning, raw provider objects, or raw registry
records through the patient API. Synthetic records cannot produce fake
ClinicalTrials.gov links.

Details: [eligibility and safety](docs/eligibility-and-safety.md) and
[privacy and human control](docs/privacy-and-human-control.md).

## Further reading

- [Documentation guide](docs/README.md)
- [Architecture](docs/architecture.md)
- [Eligibility and safety](docs/eligibility-and-safety.md)
- [Evaluation](docs/evaluation.md)
- [Demo runbook](docs/demo.md)
- [Requirements matrix](docs/requirements-matrix.md)
- [Limitations](docs/limitations.md)
- [Architecture decisions](docs/decisions/README.md)
