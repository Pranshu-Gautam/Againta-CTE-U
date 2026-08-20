# Documentation guide

Start with the repository [README](../README.md). Use these documents when an
evaluator wants to go deeper:

| Document | Purpose |
|---|---|
| [Architecture](architecture.md) | Control loop, canonical state, component boundaries, and design decisions |
| [Eligibility and safety](eligibility-and-safety.md) | Deterministic screening, semantic evaluation, unknowns, evidence, and correction |
| [Evaluation](evaluation.md) | Executive validation summary and behavioral evidence |
| [Demo runbook](demo.md) | Controlled-mode setup and interview presentation narrative |
| [Requirements matrix](requirements-matrix.md) | Assignment requirement → implementation → evidence → status |
| [Limitations](limitations.md) | Honest boundaries and prioritized next work |

Supporting material:

- [Privacy and human control](privacy-and-human-control.md)
- [Reusable foundations vs domain logic](foundations-and-domain.md)
- [Architecture decision records](decisions/README.md)
- [Original assignment and design record](reference/README.md)

The source tree and executable tests describe current behavior. Files under
`reference/` are preserved historical inputs, not a second implementation
guide.
