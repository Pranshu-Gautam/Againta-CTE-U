# Demo assets

## `fixtures/`

Representative synthetic registry records used by fixture mode
(`REGISTRY_MODE=fixture`). Purpose: reproducible tests and presentation resilience if
the external API is slow or unreachable during a live demo.

Fixture mode is always labelled in the UI. The system never presents fixture
data as live.

## `run-snapshots/`

Exported JSON snapshots of completed synthetic runs, for reproducibility and
audit review. A snapshot contains state versions, action records, trial IDs,
evidence references, and metrics.

It contains no private model chain-of-thought and no real patient data.

See [`docs/demo.md`](../docs/demo.md) for the controlled interview runbook.
