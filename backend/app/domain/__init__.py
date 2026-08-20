"""CTE domain models and canonical agent state.

Layering runs one way, so there are no import cycles:

    common -> patient
    common -> eligibility -> trial -> actions
    (all of the above) + agent.contracts -> state

- ``common``      shared value types, prefixed ID types, coarse scales
- ``patient``     facts with provenance, conflicts, knowledge gaps
- ``eligibility`` cleaned criteria, deterministic checks, semantic evidence
- ``trial``       registry summaries, candidate lifecycle, search records
- ``actions``     the four-action orchestrator surface
- ``state``       canonical ``AgentState``, budgets, progress, completion

Everything is a typed Pydantic v2 model. Raw untyped dictionaries do not cross
module boundaries.
"""
