# Evaluator demo runbook

This is an interview rehearsal guide, not a script for the agent. The presenter
controls the patient input and registry mode; the model still chooses each
action live.

## The one-sentence story

> CTE Agent turns a natural-language patient description into a small,
> evidence-grounded set of provisional clinical-trial candidates while keeping
> uncertainty, provenance, and runtime safety visible.

## Start the controlled demo

From the repository root, install once:

```bash
python -m pip install -e "backend[dev]"
npm --prefix frontend ci
```

Copy `.env.example` to `.env`, set `OPENAI_API_KEY`, then run the backend in
fixture mode.

Windows PowerShell:

```powershell
$env:REGISTRY_MODE = "fixture"
python -m uvicorn app.main:app --app-dir backend --port 8000
```

macOS/Linux:

```bash
REGISTRY_MODE=fixture python -m uvicorn app.main:app --app-dir backend --port 8000
```

In another terminal:

```bash
npm --prefix frontend run dev
```

Open `http://localhost:3000`. Confirm `http://localhost:8000/health` reports
`"registry_mode":"fixture"` before presenting.

## What controlled mode changes

```mermaid
flowchart TB
    UI[Same Next.js frontend] --> API[Same FastAPI API]
    API --> C[Same composition root]
    C --> O[Same reconciler, orchestrator,<br/>runtime, screener, evaluator, renderer]
    O --> R{REGISTRY_MODE}
    R -->|live| L[ClinicalTrials.gov registry]
    R -->|fixture| F[Synthetic fixture registry]
```

Only the registry implementation changes. The UI, API, canonical state,
orchestrator, action validator, runtime budgets, deterministic screen, semantic
evaluator, and result renderer are identical. Fixture studies are synthetic,
visibly labelled, and have no fake ClinicalTrials.gov links.

## Recommended demo patient

Use this patient description:

> I am a 64 year old woman in Copenhagen with hormone-receptor-positive,
> HER2-negative breast cancer. I am postmenopausal. I finished surgery and
> chemotherapy, and I have been taking tamoxifen for three years as adjuvant
> treatment. The cancer was stage 2 and has not spread. I am fully active and
> willing to attend study visits. I can travel within Denmark but not abroad.

If the agent asks for biomarker or treatment detail, a safe synthetic answer is:

> My HER2 immunohistochemistry score was 1+, no ISH test was needed, and I have
> never taken an aromatase inhibitor or an antibody-drug conjugate.

If it asks for laboratory or organ-function information, use:

> My recent blood counts and kidney and liver tests were normal according to my
> oncology team, but I do not know the exact values.

The exact question and trajectory are probabilistic. Answer the question that
appears; do not force a memorized path.

## Broad expected flow

Expect discovery followed by selective inspection, then either a clarification
or a finish decision:

```text
Patient → SEARCH_TRIALS → INSPECT_TRIALS → [ASK_USER → resume] → FINISH
```

The agent may clarify before searching, refine an unproductive search, inspect
a different subset, or finish honestly empty. Present those differences as
evidence of live decision-making, not as a failed script.

## Presentation flow

### 1. Patient understanding

**What the screen does**

The profile panel turns prose into explicit facts, uncertainties, conflicts,
and provenance. Corrections remain available after results.

**What the architecture is doing**

The profile reconciler updates a versioned canonical patient state. The raw
message is not treated as an ever-growing prompt transcript.

**What the presenter should explain**

> “Canonical state owns truth. Every useful fact carries evidence, and an
> explicit unknown is different from an absent fact.”

### 2. SEARCH_TRIALS

**What the screen does**

The action timeline shows the query intent and how many summary records were
discovered.

**What the architecture is doing**

The model chooses the ClinicalTrials.gov-style search parameters. Discovery
fetches only cheap summary fields and stores new candidates in canonical state.

**What the presenter should explain**

> “The model chooses this search. There is no predetermined query pipeline.
> Runtime code validates the typed action and enforces budgets.”

If a refined search appears, call it out: the agent is responding to poor recall
or an over-narrow first query, not executing a hard-coded second query.

### 3. INSPECT_TRIALS

**What the screen does**

The timeline shows a subset of discovered IDs moving through full eligibility
inspection.

**What the architecture is doing**

The model selects which candidates justify a detail request. Structured
deterministic constraints run before semantic free-text evaluation.

**What the presenter should explain**

> “Discovery is cheap; deep inspection is selective. The agent does not read
> every full study merely because it was discovered.”

When a hard reject appears:

> “An obvious structured mismatch never reaches the semantic LLM. The avoided
> call is measured.”

### 4. ASK_USER

**What the screen does**

A single material clarification interrupts the run, while the session and prior
work remain available.

**What the architecture is doing**

The question emerged after inspected criteria exposed a decision-relevant gap.
Askability is checked separately from whether the criterion is satisfied.

**What the presenter should explain**

> “This question was not predetermined. It became valuable because a real
> candidate criterion depends on the missing fact.”

After answering, point out that the same canonical session resumes and only
dependent assessments are invalidated.

### 5. FINISH and results

**What the screen does**

Results show provisional classifications, what may fit, what counts against the
patient, what needs confirmation, and a relevant recruiting location.

**What the architecture is doing**

The model proposes `FINISH`; the runtime accepts it only when the state and
budgets make that action valid. A deterministic renderer converts assessments
to patient-safe DTOs.

**What the presenter should explain**

> “The model interprets clinical criteria. Code determines what those findings
> are allowed to mean. These are candidates to discuss with the trial team, not
> eligibility decisions.”

The location is a relevant recruiting location, not a claim of geographic
nearest-neighbor ranking.

### 6. “How it works” mode

Point out:

- discovered versus inspected candidates;
- hard rejects and semantic evaluations;
- model calls avoided by deterministic screening;
- the adaptive action timeline;
- evidence behind criterion judgments;
- unresolved uncertainty and clarifications.

This view is for evaluator trust. It exposes decisions and evidence summaries,
not hidden chain-of-thought, prompts, or raw provider output.

## Correction example

After results, choose **Add or correct something** and correct one synthetic
fact—for example, change a biomarker result. Explain that the new message is
reconciled into a new canonical profile version. Assessments that depended on
the superseded fact are reopened; unrelated assessments remain reusable. The
system updates state selectively instead of replaying the conversation as one
ever-growing transcript.

## Recorded example, not a guarantee

The committed `A-strong-shortlist` snapshot recorded:

```text
Patient
  ↓
SEARCH_TRIALS                  6 discovered
  ↓
INSPECT_TRIALS                2 inspected · 2 semantic evaluations
  ↓
ASK_USER                      1 material clarification
  ↓
patient response              same canonical session resumes
  ↓
FINISH                        2 provisional candidate trials

Hard rejected: 0 · LLM calls avoided: 0 · Failures: 0
```

The figures come directly from
[`A-strong-shortlist.json`](../demo/run-snapshots/A-strong-shortlist.json). They
must not be generalized to every run.

## Fallbacks during an interview

- **The action differs from rehearsal:** explain why the current state could
  make that action useful. The variation is evidence of live agency.
- **The agent asks another reasonable question:** answer synthetically and keep
  going; do not claim an exact sequence was expected.
- **Provider is slow or unavailable:** show the privacy-safe recorded snapshots
  and clearly label them as prior evidence, not a live run.
- **Live registry is slow or rate-limited:** switch to `REGISTRY_MODE=fixture`.
  This changes data only, not the agent path.
- **No candidates are returned:** show the honest empty state and explain that a
  dependency error has a separate failure presentation.
- **A fixture link is absent:** that is intentional; synthetic studies never
  receive fabricated ClinicalTrials.gov URLs.

## Five-minute evaluator sequence

1. State the one-sentence story.
2. Paste the synthetic patient.
3. Narrate SEARCH and selective INSPECT from the timeline.
4. Answer one material question if asked.
5. Open a result, then “How it works.”
6. End on the boundary: agent judgment, runtime invariants, provisional output.

For deeper questions, open [Architecture](architecture.md),
[Eligibility and safety](eligibility-and-safety.md), or the
[Evaluation summary](evaluation.md).
