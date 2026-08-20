"""CTE Agent backend application package.

Layer map (see ``docs/foundations-and-domain.md``):

Reusable agent-runtime foundations
    ``agent``          control loop, state projection, action validation,
                       budgets, progress tracking, tool-outcome envelope
    ``observability``  action trace, metrics

CTE-specific domain
    ``domain``         patient / trial / eligibility / action / state models
    ``patient``        profile reconciliation
    ``trials``         ClinicalTrials.gov adapter, normalizer, criteria parser
    ``eligibility``    deterministic screening, semantic evaluation, invalidation
    ``rendering``      patient-facing result rendering

Transport and storage
    ``api``            thin FastAPI surface (no agent logic)
    ``repositories``   in-memory session store
"""
