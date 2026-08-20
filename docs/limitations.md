# Limitations and next work

This is a strong assessment prototype, not a clinically validated or
production-operated matching service. The limits below are intentional and
evaluator-visible.

## Current limitations

### Clinical assurance

- Results are provisional candidates for discussion with a trial team, never a
  definitive eligibility decision.
- Semantic interpretation can be wrong, especially when registry prose is
  ambiguous, contradictory, or incomplete.
- The system has engineering evaluation, not prospective clinical validation,
  medical-device assurance, or measured patient-outcome evidence.
- Patient statements are not independently verified against medical records.

### Data and retrieval

- ClinicalTrials.gov records can lag real site status or omit eligibility
  detail. The application cannot repair missing source data.
- Disease terminology support uses explicit concept families, not a complete
  biomedical ontology service.
- Registry dates are not fetched or normalized because the current matcher does
  not use them.
- Location logic returns a **relevant recruiting location**: patient city first,
  then a reachable country, then a locatable fallback. It is not geocoded,
  distance-ranked nearest-neighbor search.
- Live registry requests are exposed to network latency, availability, and rate
  limits. Detail retrieval is paced, but there is no distributed cache.

### Model behavior

- Exact action trajectories and wording vary by model run. Runtime invariants
  are deterministic; judgment is not.
- Provider failures are surfaced safely rather than silently switching judgment
  models. Automatic cross-provider failover is not implemented.
- Recorded usage counters are observability signals, not a billing system.
- A bounded agent may stop before exhausting every remotely plausible search.
  That tradeoff protects latency, cost, and termination.

### Product and operations

- Sessions are in memory. A restart loses them, and multiple backend replicas
  would need shared state.
- There is no authentication, authorization, durable audit database, encrypted
  patient store, consent workflow, retention policy engine, or deletion API.
- The frontend is designed for the assessment flow rather than localization,
  assistive-technology certification, or a full design-system rollout.
- The fixture registry is controlled synthetic evidence, not a substitute for
  live-registry validation.

## With more time, in priority order

1. **Clinical evaluation protocol.** Define clinician-reviewed cases, error
   taxonomy, adjudication, subgroup analysis, and thresholds for safe use.
2. **Durable provenance store.** Add authenticated sessions, encryption,
   explicit consent, retention/deletion controls, and an append-only audit
   model without storing hidden reasoning.
3. **Registry change resilience.** Add contract monitoring, cached summary
   retrieval, respectful backoff, and replayable real-response fixtures.
4. **Terminology normalization.** Integrate a governed disease/intervention
   vocabulary while retaining original user and registry text.
5. **True location ranking.** Geocode patient and site locations, calculate
   testable distances or travel times, and preserve a non-geographic fallback.
6. **Date semantics.** Fetch, parse, and present registry dates only after the
   product defines how freshness should affect ranking.
7. **Evaluation observability.** Add longitudinal quality/cost dashboards using
   privacy-safe aggregates, with provider usage treated as optional metadata.
8. **Operational hardening.** Shared state, idempotency, tracing, rate controls,
   deployment health objectives, and a reviewed incident/fallback policy.

## What should not be added casually

- A vector database: the registry is already the current authoritative corpus,
  and this task is structured discovery plus selective inspection.
- A multi-agent swarm: there is one coherent decision problem and one canonical
  state; extra agents would add coordination failure modes without a distinct
  capability.
- Silent provider failover: switching judgment models during a clinical
  screening session should be an explicit, evaluated product decision.
- Numerical “patient confidence”: the evidence supports provisional criterion
  judgments and transparent uncertainty, not a calibrated clinical probability.

See [Requirements matrix](requirements-matrix.md) for `PASS` / `PARTIAL` /
`OUT OF SCOPE` mapping and [Eligibility and safety](eligibility-and-safety.md)
for the implemented safety boundary.
