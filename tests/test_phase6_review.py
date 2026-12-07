from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.database import seed_database
from app.generator import generate_dataset
from app.llm.base import AssistantMessage, LLMProvider, LLMResponse, LLMUsage, ToolCall


class ScriptedProvider(LLMProvider):
    def __init__(self, responses):
        self.responses = list(responses)

    def complete(self, request):
        return self.responses.pop(0)


def tool_response(invoice_id: str) -> LLMResponse:
    return LLMResponse(
        message=AssistantMessage(tool_calls=[ToolCall(call_id="review-call", name="validate_purchase_order", arguments={"invoice_id": invoice_id})]),
        usage=LLMUsage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
    )


def final_response(text: str = "Review complete.") -> LLMResponse:
    return LLMResponse(
        message=AssistantMessage(content=text),
        usage=LLMUsage(prompt_tokens=12, completion_tokens=8, total_tokens=20),
    )


def test_approval_lifecycle_is_explicit_and_does_not_modify_invoice(tmp_path) -> None:
    db_path = tmp_path / "review.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    client = TestClient(create_app(db_path, ScriptedProvider([tool_response("INV002"), final_response()])))

    before = sqlite3.connect(db_path).execute("SELECT total_amount, status FROM invoices WHERE invoice_id = 'INV002'").fetchone()
    created = client.post("/investigations", json={"invoice_id": "INV002"})
    assert created.status_code == 201
    result = created.json()["result"]
    approval_id = result["approval_id"]
    assert approval_id

    pending = client.get("/approvals?status=PENDING")
    assert pending.status_code == 200
    assert len(pending.json()) == 1
    assert pending.json()[0]["approval_id"] == approval_id
    assert pending.json()[0]["resolution_status"] == "PROPOSED"

    detail = client.get(f"/investigations/{result['state']['investigation_id']}")
    assert detail.status_code == 200
    assert detail.json()["approval"]["status"] == "PENDING"

    decided = client.post(f"/approvals/{approval_id}/decision", json={"decision": "APPROVE", "decided_by": "reviewer@example.test", "decision_note": "Evidence reviewed."})
    assert decided.status_code == 200
    assert decided.json()["status"] == "APPROVED"
    assert decided.json()["resolution_status"] == "APPROVED"

    pending_after = client.get("/approvals?status=PENDING")
    assert pending_after.json() == []
    dashboard = client.get("/dashboard").json()
    assert dashboard["pending_human_approvals"] == 0

    after = sqlite3.connect(db_path).execute("SELECT total_amount, status FROM invoices WHERE invoice_id = 'INV002'").fetchone()
    assert after == before

    second_decision = client.post(f"/approvals/{approval_id}/decision", json={"decision": "REJECT", "decided_by": "another-reviewer"})
    assert second_decision.status_code == 409

    audit_count = sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM audit_events WHERE event_type = 'human_approval_decision'").fetchone()[0]
    assert audit_count == 1


def test_rejection_is_persisted_as_a_resolution_outcome(tmp_path) -> None:
    db_path = tmp_path / "review.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    client = TestClient(create_app(db_path, ScriptedProvider([tool_response("INV002"), final_response()])))
    approval_id = client.post("/investigations", json={"invoice_id": "INV002"}).json()["result"]["approval_id"]

    rejected = client.post(f"/approvals/{approval_id}/decision", json={"decision": "REJECT", "decided_by": "reviewer@example.test", "decision_note": "Insufficient evidence for this recommendation."})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "REJECTED"
    assert rejected.json()["resolution_status"] == "REJECTED"


def test_valid_invoice_does_not_create_review_request(tmp_path) -> None:
    db_path = tmp_path / "review.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    client = TestClient(create_app(db_path, ScriptedProvider([final_response("No exception identified.")])))

    response = client.post("/investigations", json={"invoice_id": "INV001"})
    assert response.status_code == 201
    assert response.json()["result"]["approval_id"] is None
    assert client.get("/approvals?status=PENDING").json() == []
