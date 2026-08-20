# Requirements matrix

This matrix maps evaluator-visible requirements to the current source tree and
evidence. `PASS` means the submission implements the requirement. `PARTIAL`
means the useful core is present with a clearly stated boundary. `OUT OF SCOPE`
means the prototype intentionally does not claim production infrastructure or
clinical validation.

## Patient and agent experience

| Assignment requirement | Implementation / code | Evidence | Status |
|---|---|---|:---:|
| Accept a natural-language patient description | Next.js intake in [`Intake.tsx`](../frontend/src/components/Intake.tsx); FastAPI session endpoint in [`sessions.py`](../backend/app/api/sessions.py) | Frontend behavior and API integration tests | **PASS** |
| Convert prose into reusable patient state | Provenance-backed models in [`patient.py`](../backend/app/domain/patient.py) and reconciler in [`reconciler.py`](../backend/app/patient/reconciler.py) | Reconciler, conflicts/gaps, and patient-fact tests | **PASS** |
| Preserve uncertainty and contradictions | Explicit unknown/conflict/provenance types in canonical state | Unit tests for conflicts, explicit unknowns, and corrections | **PASS** |
| Let the agent choose the next operation | One-action orchestrator in [`orchestrator.py`](../backend/app/agent/orchestrator.py) with typed actions in [`actions.py`](../backend/app/domain/actions.py) | Adaptive behavior and live golden scenarios | **PASS** |
| Ask decision-relevant follow-up questions | Criterion-driven question generation plus [`askability.py`](../backend/app/eligibility/askability.py) | Askability, question suppression, and resume tests | **PASS** |
| Support answers and later corrections | Same-session resume, typed patching, profile versioning, targeted invalidation | API, runtime, patch, and invalidation tests | **PASS** |
| Make progress understandable | Patient-facing progress plus developer “How it works” action/evidence/metrics view | Frontend tests and controlled demo | **PASS** |

## Trial discovery and inspection

| Assignment requirement | Implementation / code | Evidence | Status |
|---|---|---|:---:|
| Search current trial data | ClinicalTrials.gov v2 adapter in [`client.py`](../backend/app/trials/client.py) | Mocked contract integration tests and opt-in live smoke | **PASS** |
| Model-select search parameters | `SearchTrialsAction` is proposed by the orchestrator and validated by runtime | Search refinement and duplicate-action behavior tests | **PASS** |
| Return recruiting trials | Status/location parameters and normalized recruiting state | Client and normalizer tests | **PASS** |
| Separate discovery from deep reading | Field-limited summaries for search; full study retrieval only for selected IDs | Client request assertions and selective-inspection tests | **PASS** |
| Clean inconsistent registry data | Conservative normalizer and eligibility-section parser in [`normalizer.py`](../backend/app/trials/normalizer.py) and [`eligibility_parser.py`](../backend/app/trials/eligibility_parser.py) | Normal, contaminated, contradictory, and malformed fixtures | **PASS** |
| Preserve source eligibility text | Typed criteria retain original text and section provenance | Parser/normalizer tests | **PASS** |
| Normalize registry dates | Dates are not required by the current matcher and are not normalized | Documented limitation | **PARTIAL** |

## Eligibility and output

| Assignment requirement | Implementation / code | Evidence | Status |
|---|---|---|:---:|
| Apply deterministic hard constraints first | [`deterministic.py`](../backend/app/eligibility/deterministic.py) runs before semantic evaluation | Executor and deterministic-screen tests; hard reject records avoided call | **PASS** |
| Interpret free-text inclusion/exclusion criteria | Criterion-level structured evaluator in [`evaluator.py`](../backend/app/eligibility/evaluator.py) | Evaluator behavior and adversarial tests | **PASS** |
| Keep unknown separate from eligible | Three-valued criterion judgments and conservative aggregation | Normalizer and deterministic-screening tests | **PASS** |
| Prevent unresolved clinical criteria being underweighted | Runtime-derived effective materiality promotes unresolved clinical requirements | Criterion-kind/materiality adversarial tests | **PASS** |
| Ground judgments in patient evidence | Criterion outcomes reference canonical evidence; unsupported additions are rejected | Evaluator grounding tests | **PASS** |
| Produce a concise candidate shortlist | Deterministic safe renderer in [`result_renderer.py`](../backend/app/rendering/result_renderer.py) | Golden scenario and rendering/API tests | **PASS** |
| Explain what may fit and what counts against it | `why_it_may_fit`, `why_it_may_not_fit`, and `needs_confirmation` DTOs | Frontend and API assertions | **PASS** |
| Show a relevant recruiting location | Patient city, reachable country, then locatable-site fallback | Location-selection unit tests | **PASS** |
| Rank by true geographic nearest distance | No geocoding or coordinate-distance calculation is claimed | Honest UI/docs wording | **PARTIAL** |
| Link real studies to verification source | Live records use the real NCT URL; synthetic fixtures omit links | API/rendering tests and fixture safety checks | **PASS** |
| Avoid definitive eligibility claims | Provisional classifications and confirmation language throughout | Renderer, API, frontend, and privacy tests | **PASS** |

## Reliability, safety, and handoff

| Assignment requirement | Implementation / code | Evidence | Status |
|---|---|---|:---:|
| Bound autonomous behavior | Step/search/inspection/clarification budgets, one action per cycle, duplicate suppression | Runtime contract and adversarial tests | **PASS** |
| Distinguish empty result from dependency failure | Typed registry/provider failures and separate patient presentation | Client, runtime, API, and frontend tests | **PASS** |
| Fail safely at provider boundaries | Typed transient/permanent/output failures; dependency failure is distinct from an empty result | Runtime behavior and transport tests | **PASS** |
| Expose useful aggregate metrics safely | Action counts, selectivity, avoided calls, timings, and privacy-safe snapshots | Snapshot safety tests and developer view | **PASS** |
| Do not expose prompts or hidden reasoning | Safe DTO projection and privacy-safe snapshots | API/snapshot/privacy tests | **PASS** |
| Keep synthetic data unmistakable | Synthetic flags, titles, UI warning, and no fake CT.gov links | Fixture and API/frontend tests | **PASS** |
| Provide reproducible controlled mode | `REGISTRY_MODE=fixture` selected in normal [`composition.py`](../backend/app/composition.py) | Composition/API tests and golden fixture suite | **PASS** |
| Provide deterministic quality gates | Pytest, Ruff, strict mypy, Vitest, ESLint, TypeScript, production build, scaffold/link check | README commands revalidated at handoff | **PASS** |
| Containerized local handoff | Backend/frontend Dockerfiles and [`docker-compose.yml`](../docker-compose.yml) | Compose config, image build, controlled smoke when daemon is available | **PASS** |

## Deliberate production boundaries

| Capability | Current boundary | Status |
|---|---|:---:|
| Clinical validation and medical-device assurance | Engineering prototype only; trial team performs final screening | **OUT OF SCOPE** |
| Authentication and authorization | No user accounts in the assessment prototype | **OUT OF SCOPE** |
| Durable database / audit store | Sessions and runtime state are in memory | **OUT OF SCOPE** |
| Production consent, retention, and deletion workflows | Privacy-minimizing API boundary exists; operational governance is not implemented | **OUT OF SCOPE** |
| High availability and multi-provider failover | Typed failure boundary; no silent cross-provider failover | **OUT OF SCOPE** |
| True route/distance optimization | Relevant recruiting location only | **PARTIAL** |

## Status summary

The unresolved `PARTIAL` items are explicit rather than disguised: date
normalization and true distance-based location ranking. They do not weaken the
central assessment claim—adaptive, evidence-grounded, safety-bounded trial
candidate matching—but they are the first data-quality improvements to consider
if those dimensions become product requirements.
