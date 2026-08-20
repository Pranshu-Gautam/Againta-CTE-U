"""ClinicalTrials.gov adapter and data cleaning.

- ``client``             async v2 adapter: search_studies and get_study only
- ``normalizer``         registry JSON to typed domain models
- ``eligibility_parser`` free-text criteria blob to typed criteria

**This package is the only place that knows the registry's JSON shape.** No
code outside it may index into ``protocolSection.*``; an integration test walks
the rest of the backend to enforce that.

Two rules run through all three modules:

*Discovery and inspection are physically different requests.* ``SEARCH_FIELDS``
cannot return eligibility criteria, so a summary cannot accidentally carry
inspection-weight data.

*Unreadable becomes absent, never defaulted.* An unparseable age is ``None``
plus a recorded issue, not ``0``. An unstated sex restriction is ``None``, not
``ALL``. Both substitutions would quietly turn an unknown into a pass.
"""
