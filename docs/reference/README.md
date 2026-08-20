# Reference inputs

The two authoritative source documents, kept here so the implementation can be
checked against them at any point.

| File | Authority |
|---|---|
| `CTE-Agent specification.pdf` | **Priority 1.** Againta's assignment. Authoritative for product requirements, scope, deliverables, evaluation rubric, and safety. |
| `master-implementation-spec.md` | **Priority 2.** Architecture and implementation design, unless it conflicts with the PDF. |

Below those, in order: repository documentation derived from these two, then
existing code, then assumptions.

If the PDF and the master specification materially conflict, the conflict is
raised and resolved explicitly — never silently.

## Note on the PDF

`CTE-Agent specification.pdf` is Againta's document and is **git-ignored** — it
is not mine to redistribute. It is present on disk for local reference. Anyone
cloning this repository will not receive it, and nothing in the build depends on
it being there.
