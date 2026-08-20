"""Scripted structured models, so the contract can be tested without a provider.

The entire reconciliation contract -- provenance rules, reference checking,
grounding, retries, atomicity -- is exercised with these. No network, no key, no
cost, no flake. What a real model does with the *prompt* is a separate question,
answered by the live behavioral suite.
"""

from __future__ import annotations

from typing import Any

from app.agent.model import (
    ModelConfig,
    ModelError,
    ModelResult,
    ModelUsage,
)

TEST_CONFIG = ModelConfig(model="test-model", reasoning_effort="medium")


class ScriptedModel:
    """Returns queued payloads in order, recording every call.

    Queue an exception to model a provider failure. Running out of responses is
    an assertion failure rather than a silent repeat, so a test that expects two
    attempts and gets three fails loudly.
    """

    def __init__(self, *responses: dict[str, Any] | ModelError) -> None:
        self._queue: list[dict[str, Any] | ModelError] = list(responses)
        self.calls: list[dict[str, Any]] = []
        self._config = TEST_CONFIG

    @property
    def config(self) -> ModelConfig:
        return self._config

    @property
    def call_count(self) -> int:
        return len(self.calls)

    @property
    def last_input(self) -> str:
        if not self.calls:
            raise AssertionError("the model was never called")
        return str(self.calls[-1]["input_text"])

    @property
    def last_instructions(self) -> str:
        if not self.calls:
            raise AssertionError("the model was never called")
        return str(self.calls[-1]["instructions"])

    async def complete(
        self,
        *,
        instructions: str,
        input_text: str,
        schema_name: str,
        schema: dict[str, Any],
    ) -> ModelResult:
        self.calls.append(
            {
                "instructions": instructions,
                "input_text": input_text,
                "schema_name": schema_name,
                "schema": schema,
            }
        )
        if not self._queue:
            raise AssertionError(
                f"the model was called {len(self.calls)} times but only "
                f"{len(self.calls) - 1} responses were scripted"
            )
        item = self._queue.pop(0)
        if isinstance(item, ModelError):
            raise item
        return ModelResult(
            payload=item,
            usage=ModelUsage(input_tokens=100, output_tokens=50),
            model_version=self._config.version_tag,
        )


def patch_payload(**overrides: Any) -> dict[str, Any]:
    """An empty, schema-shaped patch, ready to be filled in."""
    payload: dict[str, Any] = {
        "add_facts": [],
        "supersede_facts": [],
        "create_conflicts": [],
        "resolve_conflicts": [],
        "resolved_gap_ids": [],
        "summary": "no change",
    }
    payload.update(overrides)
    return payload


def fact_payload(
    *,
    concept: str = "age",
    value: str | None = "60",
    normalized_value: Any = 60,
    source_type: str = "MODEL_NORMALIZATION",
    certainty: str = "HIGH",
    evidence_text: str = "I am 60",
    requires_confirmation: bool = False,
    inference_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "concept": concept,
        "value": value,
        "normalized_value": normalized_value,
        "source_type": source_type,
        "certainty": certainty,
        "evidence_text": evidence_text,
        "requires_confirmation": requires_confirmation,
        "inference_reason": inference_reason,
    }


def assessment_payload(*assessments: dict[str, Any], summary: str = "assessed") -> dict[str, Any]:
    """A schema-shaped evaluator response."""
    return {"criterion_assessments": list(assessments), "summary": summary}


def criterion_payload(
    *,
    criterion_id: str,
    outcome: str = "MATCH",
    materiality: str = "MATERIAL",
    criterion_kind: str = "CLINICAL",
    patient_fact_ids: list[str] | None = None,
    confidence: str = "HIGH",
    explanation: str = "consistent with the recorded evidence",
    missing_information: str | None = None,
    suggested_question: str | None = None,
) -> dict[str, Any]:
    return {
        "criterion_id": criterion_id,
        "outcome": outcome,
        "materiality": materiality,
        "criterion_kind": criterion_kind,
        "patient_fact_ids": patient_fact_ids or [],
        "confidence": confidence,
        "explanation": explanation,
        "missing_information": missing_information,
        "suggested_question": suggested_question,
    }
