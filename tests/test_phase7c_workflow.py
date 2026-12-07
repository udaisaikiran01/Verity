from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.database import connect, seed_database
from app.execution.workflow import ExecutionWorkflowService
from app.generator import generate_dataset
from app.llm.base import AssistantMessage, LLMProvider, LLMResponse, LLMUsage
from app.review.repository import ReviewQueueRepository


class PlanningProvider(LLMProvider):
    def __init__(self, payload: dict):
        self.payload = payload

    def complete(self, request):
        return LLMResponse(message=AssistantMessage(content=json.dumps(self.payload)), usage=LLMUsage(prompt_tokens=20, completion_tokens=30, total_tokens=50), provider_request_id="planner-1")


def setup_db(tmp_path, *, approved: bool = True):
    db = tmp_path / "phase7c.db"
    seed_database(db, generate_dataset(seed=20261206))
    now = datetime.now(timezone.utc).isoformat()
    with connect(db) as con:
        con.execute("INSERT INTO investigations (investigation_id, invoice_id, request_text, status, summary, recommendation, confidence, created_at) VALUES ('INVEST-7C', 'INV002', 'Investigate', 'COMPLETED', 'Amount mismatch', 'Create an exception case', 'high', ?)", (now,))
        status = "APPROVED" if approved else "PENDING"
        resolution = "APPROVED" if approved else "PROPOSED"
        con.execute("INSERT INTO approval_requests (approval_id, investigation_id, status, requested_action, rationale, requested_at, decided_at, decided_by) VALUES ('APP-7C', 'INVEST-7C', ?, 'review', 'rationale', ?, ?, ?)", (status, now, now if approved else None, "reviewer@example.test" if approved else None))
        con.execute("INSERT INTO resolution_records (resolution_id, investigation_id, approval_id, resolution_type, action_type, target_record_id, status, action_description, created_at, decided_at) VALUES ('RES-7C', 'INVEST-7C', 'APP-7C', 'PROCUREMENT_EXCEPTION_REVIEW', 'CREATE_EXCEPTION_CASE', 'INV002', ?, 'Create a case', ?, ?)", (resolution, now, now if approved else None))
        con.execute("INSERT INTO evidence_references (evidence_id, investigation_id, record_type, record_id, field_name, evidence_summary) VALUES ('EVID-7C', 'INVEST-7C', 'invoice', 'INV002', 'total_amount', 'Invoice exceeds PO total.')")
    return db


def plan_payload(*, evidence=None, requires_review=True):
    return {"action_type": "CREATE_EXCEPTION_CASE", "target_record_id": "INV002", "payload": {"title": "Amount mismatch", "description": "Invoice exceeds PO total.", "severity": "HIGH"}, "rationale": "Create a case for the verified amount mismatch.", "evidence_references": evidence or ["EVID-7C"], "confidence": "high", "risk_level": "HIGH", "requires_human_review": requires_review, "missing_information": []}


def test_plan_routes_to_review_and_approved_review_executes_dry_run(tmp_path):
    db = setup_db(tmp_path)
    workflow = ExecutionWorkflowService(db, PlanningProvider(plan_payload()))
    result = workflow.create_plan("INVEST-7C")
    assert result["validation"]["valid"] is True
    assert result["route"]["route"] == "REVIEW_QUEUE"
    review_id = result["route"]["review_id"]
    workflow.claim_review(review_id, "reviewer@example.test")
    approved = workflow.approve_review(review_id, "reviewer@example.test", "Approved after evidence review.")
    assert approved["review"]["status"] == "APPROVED"
    assert approved["execution"]["status"] == "PREVIEWED"
    with connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM execution_review_events WHERE review_id = ?", (review_id,)).fetchone()[0] == 3


def test_invalid_evidence_blocks_plan_without_queue_or_execution(tmp_path):
    db = setup_db(tmp_path)
    workflow = ExecutionWorkflowService(db, PlanningProvider(plan_payload(evidence=["UNKNOWN"])))
    result = workflow.create_plan("INVEST-7C")
    assert result["validation"]["valid"] is False
    assert result["route"]["route"] == "BLOCKED"
    assert ReviewQueueRepository(db).list(status=None) == []
    with connect(db) as con:
        assert con.execute("SELECT validation_status FROM execution_plans").fetchone()[0] == "INVALID"
        assert con.execute("SELECT COUNT(*) FROM execution_requests").fetchone()[0] == 0


def test_pending_investigation_approval_cannot_become_executable(tmp_path):
    db = setup_db(tmp_path, approved=False)
    workflow = ExecutionWorkflowService(db, PlanningProvider(plan_payload()))
    result = workflow.create_plan("INVEST-7C")
    assert result["validation"]["valid"] is False
    assert result["route"]["route"] == "BLOCKED"


def test_review_rejection_is_terminal_and_does_not_execute(tmp_path):
    db = setup_db(tmp_path)
    workflow = ExecutionWorkflowService(db, PlanningProvider(plan_payload()))
    result = workflow.create_plan("INVEST-7C")
    review_id = result["route"]["review_id"]
    workflow.claim_review(review_id, "reviewer@example.test")
    rejected = workflow.reject_review(review_id, "reviewer@example.test", "Need additional evidence.")
    assert rejected["status"] == "REJECTED"
    with connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM execution_attempts").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0


def test_queue_claim_is_exclusive(tmp_path):
    db = setup_db(tmp_path)
    workflow = ExecutionWorkflowService(db, PlanningProvider(plan_payload()))
    review_id = workflow.create_plan("INVEST-7C")["route"]["review_id"]
    workflow.claim_review(review_id, "reviewer-one")
    try:
        workflow.claim_review(review_id, "reviewer-two")
        assert False, "second claim should fail"
    except ValueError as error:
        assert "already" in str(error) or "assigned" in str(error)


def test_phase7c_api_plan_and_queue_endpoints(tmp_path):
    db = setup_db(tmp_path)
    client = TestClient(create_app(db, PlanningProvider(plan_payload())))
    created = client.post("/investigations/INVEST-7C/execution-plan")
    assert created.status_code == 201
    body = created.json()
    assert body["route"]["route"] == "REVIEW_QUEUE"
    review_id = body["route"]["review_id"]
    queue = client.get("/execution-review-queue")
    assert queue.status_code == 200 and queue.json()[0]["review_id"] == review_id
    detail = client.get(f"/execution-review-queue/{review_id}")
    assert detail.status_code == 200
    assert client.post(f"/execution-review-queue/{review_id}/claim", json={"reviewer_id": "reviewer@example.test"}).status_code == 200
    approved = client.post(f"/execution-review-queue/{review_id}/approve", json={"reviewer_id": "reviewer@example.test"})
    assert approved.status_code == 200
    assert approved.json()["execution"]["status"] == "PREVIEWED"
