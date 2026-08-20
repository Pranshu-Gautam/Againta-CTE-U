"""Patient profile reconciliation.

- ``patch``      the ProfilePatch contract and its atomic application
- ``reconciler`` the LLM-backed service that produces a patch

The Profile Reconciler is an intelligent function, not an autonomous agent. It
answers one question -- what did the latest patient message change about what we
know? -- and cannot search, choose the next action, address the patient, or end
the run.

Its output is untrusted input. Everything is validated against the schema, the
provenance rules, the facts actually on file, and the patient's own words before
any of it is applied; a patch either applies whole or not at all.
"""
