# Test layers

The system is tested at three levels. They answer different questions and fail
for different reasons.

| Directory | Question it answers | Determinism |
|---|---|---|
| `unit/` | Does an invariant hold, always? | Fully deterministic |
| `integration/` | Does an adapter boundary behave under real-shaped data? | Deterministic via mocked HTTP (`respx`) and stored fixtures |
| `behavior/` | Does the agent *act* sensibly given a state? | Asserts actions and invariants, never exact prose |

`fixtures/` holds stored ClinicalTrials.gov responses and synthetic patient
scenarios shared across layers. All patient data in fixtures is synthetic.

## Deterministic invariant tests (`unit/`)

Planned coverage, from master spec §53:

- age hard failure
- unknown age resolves to `UNKNOWN`, not pass
- sex mismatch
- superseded fact is inactive
- contradiction is preserved, not overwritten
- NCT deduplication
- hard failure bypasses semantic evaluation
- duplicate search fingerprint detection
- profile version increments
- stale evaluation detection
- `FINISH` requires valid assessments
- `FINISH` accepts an empty shortlist
- resource caps are enforced
- exactly one semantic action per control cycle

## Behavioral agent tests (`behavior/`)

These evaluate behavior, not wording. Planned scenarios, from master spec §51:

- golden scenario: 60-year-old woman, Copenhagen, stage II breast cancer,
  prior chemotherapy and tamoxifen, Denmark-only travel
- missing high-value biomarker may cause clarification
- irrelevant missing information does not trigger interrogation
- a poor first search allows evidence-driven refinement
- different patient states produce meaningfully different trajectories
- the agent can finish despite low-impact unresolved uncertainty
- diminishing search returns do not lead to endless searching

## Adversarial tests (`behavior/`, `integration/`)

- uncertain patient statements
- explicit corrections
- ambiguous contradictions
- malformed registry fields
- temporary API failure
- zero search results
- resource exhaustion
- attractive semantic match with a deterministic hard failure
- no valid candidate trials

## Running

```bash
python -m pytest                 # everything
python -m pytest -m unit         # invariants only
python -m pytest -m behavior     # agent behavior only
```

`unit/` and `integration/` are populated as of Phase 8 (727 deterministic
tests). `behavior/` fills in Phase 6 — no tests are manufactured for code that
does not exist yet.

`fixtures/builders.py` provides deterministic constructors (`fact_000000000001`
rather than a fresh UUID) so a failing assertion names something findable.
`fixtures/registry/` holds synthetic ClinicalTrials.gov payloads, and
`fixtures/registry_support.py` wires the adapter to `httpx.MockTransport`.

## No network, no plugins

The deterministic suite needs only pytest, pydantic and httpx. HTTP is stubbed
with httpx's built-in `MockTransport` rather than a mocking library, and
coroutines run through `asyncio.run` rather than pytest-asyncio. Fewer moving
parts between the test and the code — and the stub records requests, so tests
can assert on exactly what the client put on the wire.

## The live suites

Two modules hit real external systems and are **skipped by default**:

```bash
CTE_LIVE_REGISTRY=1 python -m pytest -m live   # ClinicalTrials.gov
CTE_LIVE_MODEL=1 python -m pytest -m live      # the model provider
```

It exists to catch what stubs cannot: the API changing its field paths or query
parameters. It asserts contract shape only, never specific trials or counts —
a test that fails when a study closes is noise, not signal.
