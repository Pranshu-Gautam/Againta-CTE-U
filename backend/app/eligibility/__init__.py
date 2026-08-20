"""Eligibility reasoning.

- ``deterministic`` (Phase 3) checks that arithmetic can settle: age, sex,
  healthy-volunteer policy, recruitment status, travel admissibility
- ``evaluator`` (Phase 5) semantic reading of the free-text criteria
- ``invalidation`` (Phase 5) deciding when an assessment has gone stale

The boundary between the first two is the load-bearing one in this system.
Deterministic screening reads structured fields only and never touches the
criteria blob; a test parses the module to enforce that.

A deterministic hard failure may never be overridden by semantic reasoning, and
a conclusive hard failure skips semantic evaluation entirely -- the evaluator
checks ``requires_semantic_evaluation`` before anything else and returns a
verdict built purely from the deterministic result, counting the avoided call.

The evaluator judges criteria; ``evaluator.classify`` derives the overall label
from those outcomes. Keeping the verdict out of the model's hands is what makes
the policy inspectable and stops it drifting between runs.
"""
