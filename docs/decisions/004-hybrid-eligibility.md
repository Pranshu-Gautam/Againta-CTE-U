# ADR 004 — Deterministic screening before semantic evaluation

**Status:** Accepted · **Expanded in:** Phases 3 and 5

## Context

The assignment states the point directly: separate hard constraints checkable
from structured fields (age outside range, sex mismatch) from soft constraints
that need the model to read free text (stage, prior treatments, biomarkers), and
filter the obvious non-matches in code before spending LLM calls.

There is also a correctness argument that matters more than cost. A language
model asked whether a 60-year-old fits a trial with `maximumAge: 55` will
sometimes say "possibly, discuss with the study team". That is not a judgment
call. It is arithmetic, and it should not be delegated.

## Decision

Deterministic screening runs first and owns: age bounds, sex, healthy-volunteer
compatibility, recruiting-status enforcement, and geographic/travel
admissibility. It returns `PASS` / `FAIL` / `UNKNOWN` per constraint with the
patient value, the trial requirement, the evidence source, and an explanation.

Two invariants:

1. **A deterministic hard failure may never be overridden by semantic
   reasoning.** No amount of semantic attractiveness rescues a candidate the
   arithmetic already eliminated.
2. **A conclusive hard failure skips semantic evaluation entirely.** Avoided LLM
   calls are tracked as an efficiency metric.

Semantic evaluation then handles what genuinely needs reading: stage, subtype,
biomarkers, treatment history, and the rest of the free-text criteria. It
produces per-criterion assessments with outcome, the patient fact IDs used, an
explanation, and confidence — never a bare verdict.

**Unknown is not pass.** A required-but-unknown criterion is `UNKNOWN`, the
candidate may remain `POSSIBLY_ELIGIBLE`, and a high-impact knowledge gap may be
created. Absence of evidence is not evidence of eligibility.

## Consequences

Good: the expensive, fallible reasoning is spent only where it is the right
tool. Hard rejections are explainable in one line and cannot regress. The
efficiency metric makes selectivity visible to an evaluator.

Costs: the geography check is the weakest deterministic constraint — registry
location data is uneven, so it must return `UNKNOWN` rather than guess.
Structured registry fields are themselves sometimes malformed, which the
normalizer must absorb without fabricating.

Enforced by: unit tests for age hard failure, sex mismatch, unknown-age handling,
unknown-is-not-pass, and hard-failure-bypasses-semantic-evaluation; plus an
adversarial test pairing an attractive semantic match with a hard failure.
