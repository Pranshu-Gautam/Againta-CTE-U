"""One bounded end-to-end run: HTTP → runtime → Terra → ClinicalTrials.gov.

**Skipped by default.** Everything below is covered deterministically in
``test_api.py``; this exists to prove the wiring holds when nothing is stubbed —
real credentials, a real provider, a real registry.

```bash
CTE_LIVE_MODEL=1 CTE_LIVE_REGISTRY=1 python -m pytest -m live -s \\
    tests/integration/test_live_transport_smoke.py
```

`WAITING_FOR_USER` and `COMPLETED` are both legitimate endings. Nothing here
nudges the agent toward the prettier one.
"""

from __future__ import annotations

import os

import pytest
from app.composition import build_context
from app.config import Settings
from app.main import create_app
from fastapi.testclient import TestClient

from tests.behavior.test_reconciler_behavior import load_env_file

load_env_file()

pytestmark = [
    pytest.mark.live,
    pytest.mark.integration,
    pytest.mark.skipif(
        not (os.getenv("CTE_LIVE_MODEL") and os.getenv("CTE_LIVE_REGISTRY")),
        reason="live transport smoke; set CTE_LIVE_MODEL=1 and CTE_LIVE_REGISTRY=1",
    ),
    pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="no OPENAI_API_KEY available"),
]

PATIENT = (
    "I am a 60 year old woman in Copenhagen with stage 2 breast cancer. "
    "I have already done chemo and tamoxifen and I am looking for new options. "
    "I can travel within Denmark but not abroad."
)


def test_the_whole_stack_answers_a_real_patient() -> None:
    settings = Settings(agent_max_steps=6, inspection_delay_seconds=1.0)
    context = build_context(settings)
    app = create_app(settings, context=context)

    try:
        with TestClient(app) as client:
            assert client.get("/health").json()["status"] == "ok"

            session_id = client.post("/api/sessions").json()["session_id"]
            response = client.post(
                f"/api/sessions/{session_id}/messages?developer=true",
                json={"message": PATIENT},
            )
            assert response.status_code == 200
            body = response.json()

            print(f"\nstatus: {body['status']}")
            print("understanding:")
            for item in body["understanding"]:
                note = f" ({item['note']})" if item["note"] else ""
                print(f"   {item['concept']}: {item['value']}{note}")
            print("trace:")
            for entry in body["trace"]:
                print(f"   {entry['step']} {entry['action']}: {entry['decision_summary']}")
                print(f"       -> {entry['result_summary']}")
            if body["clarification"]:
                print(f"question: {body['clarification']['question']}")
            for result in body["results"]:
                print(f"   {result['nct_id']} [{result['classification']}] {result['title'][:70]}")
            print("metrics:", body["metrics"])

            assert body["status"] in {"WAITING_FOR_USER", "COMPLETED", "BUDGET_EXHAUSTED"}
            assert body["understanding"], "the patient's description was understood"
            assert body["trace"], "the run took at least one action"
            assert "not confirmed eligibility" in body["safety_notice"]

            for result in body["results"]:
                assert result["requires_clinical_confirmation"] is True
    finally:
        import asyncio

        asyncio.run(context.aclose())
