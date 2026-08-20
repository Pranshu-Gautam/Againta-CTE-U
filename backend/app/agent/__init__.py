"""The agent runtime.

Reusable foundations (no clinical concepts):
    ``contracts``   ToolOutcome envelope, failure taxonomy, budgets, ActionRecord
    ``model``       the StructuredModel seam and its provider adapter
    ``progress``    action fingerprints and no-progress detection
    ``projector``   canonical state to a minimised decision context
    ``validator``   runtime policy: what the agent may not do
    ``runtime``     the control loop and its termination guarantees
    ``orchestrator`` the one autonomous component

CTE-specific:
    ``executor``    carrying actions out against the registry, screener and evaluator
    ``prompts/``    the reconciler, evaluator and orchestrator prompts

The division the whole package exists to hold: **the agent owns judgment, the
runtime owns invariants.** The orchestrator chooses one semantic action per
cycle and never sees canonical state directly. The runtime enforces budgets,
blocks duplicates, detects stalls, and guarantees the run ends -- but never
substitutes a different action for a valid one.
"""
