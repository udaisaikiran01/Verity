from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from app.database import connect, seed_database
from app.execution.idempotency import build_idempotency_key
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest, ExecutionStatus
from app.execution.policies import PolicyEngine
from app.execution.repository import ExecutionRepository
from app.generator import generate_dataset


def setup_review(tmp_path, *, action=ActionType.CREATE_EXCEPTION_CASE, target="INV002", approval_status="APPROVED", resolution_status="APPROVED", decided_by="reviewer@example.test", investigation_id="INVEST-7A"):
    db = tmp_path / "phase7a.db"
    seed_database(db, generate_dataset(seed=20261206))
    now = datetime.now(timezone.utc).isoformat()
    with connect(db) as con:
        investigation_invoice = target if target.startswith("INV") else "INV002"
        con.execute("INSERT INTO investigations (investigation_id, invoice_id, request_text, status, created_at) VALUES (?, ?, ?, 'COMPLETED', ?)", (investigation_id, investigation_invoice, "Phase 7A test", now))
        con.execute("INSERT INTO approval_requests (approval_id, investigation_id, status, requested_action, rationale, requested_at, decided_at, decided_by) VALUES ('APP-7A', ?, ?, 'review', 'test', ?, ?, ?)", (investigation_id, approval_status, now, now if decided_by else None, decided_by))
        con.execute("INSERT INTO resolution_records (resolution_id, investigation_id, approval_id, resolution_type, action_type, target_record_id, status, action_description, created_at, decided_at) VALUES ('RES-7A', ?, 'APP-7A', 'PROCUREMENT_EXCEPTION_REVIEW', ?, ?, ?, 'test', ?, ?)", (investigation_id, action.value, target, resolution_status, now, now))
    return db


def request(action=ActionType.CREATE_EXCEPTION_CASE, target="INV002", mode=ExecutionMode.DRY_RUN, requested_by="executor@example.test"):
    return ExecutionRequest(resolution_id="RES-7A", approval_id="APP-7A", investigation_id="INVEST-7A", action_type=action, target_record_id=target, mode=mode, requested_by=requested_by)


def test_all_allowlisted_actions_are_accepted_when_approved(tmp_path):
    for action in ActionType:
        db = setup_review(tmp_path / action.value, action=action)
        decision = PolicyEngine(db).evaluate(request(action=action))
        assert decision.allowed, (action, decision)


def test_non_allowlisted_action_is_rejected_by_model_and_policy(tmp_path):
    with pytest.raises(ValueError):
        ExecutionRequest(resolution_id="r", approval_id="a", investigation_id="i", action_type="DELETE_VENDOR", target_record_id="INV002", requested_by="x")


def test_pending_rejected_and_linkage_mismatches_are_blocked(tmp_path):
    pending = setup_review(tmp_path / "pending", approval_status="PENDING", resolution_status="PROPOSED")
    assert not PolicyEngine(pending).evaluate(request()).allowed
    rejected = setup_review(tmp_path / "rejected", approval_status="REJECTED", resolution_status="REJECTED")
    assert not PolicyEngine(rejected).evaluate(request()).allowed
    mismatch = setup_review(tmp_path / "mismatch", investigation_id="OTHER")
    assert not PolicyEngine(mismatch).evaluate(request()).allowed


def test_action_target_and_invoice_rules_are_enforced(tmp_path):
    db = setup_review(tmp_path / "action", action=ActionType.CREATE_EXCEPTION_CASE)
    assert not PolicyEngine(db).evaluate(request(action=ActionType.PLACE_INVOICE_ON_HOLD)).allowed
    missing = setup_review(tmp_path / "missing", target="DOES-NOT-EXIST", action=ActionType.PLACE_INVOICE_ON_HOLD)
    assert not PolicyEngine(missing).evaluate(request(action=ActionType.PLACE_INVOICE_ON_HOLD, target="DOES-NOT-EXIST")).allowed
    missing_case = setup_review(tmp_path / "missing_case", target="DOES-NOT-EXIST", action=ActionType.CREATE_EXCEPTION_CASE)
    assert not PolicyEngine(missing_case).evaluate(request(target="DOES-NOT-EXIST")).allowed
    paid = setup_review(tmp_path / "paid", action=ActionType.PLACE_INVOICE_ON_HOLD)
    with connect(paid) as con:
        con.execute("UPDATE invoices SET status = 'PAID' WHERE invoice_id = 'INV002'")
    decision = PolicyEngine(paid).evaluate(request(action=ActionType.PLACE_INVOICE_ON_HOLD))
    assert not decision.allowed
    assert decision.code == "INVOICE_NOT_PAID"


def test_reviewer_identity_and_live_mode_are_safe_by_default(tmp_path):
    db = setup_review(tmp_path / "identity")
    with pytest.raises(ValueError):
        request(requested_by="")
    assert not PolicyEngine(db).evaluate(request(mode=ExecutionMode.LIVE)).allowed
    assert PolicyEngine(db, live_execution_enabled=True).evaluate(request(mode=ExecutionMode.LIVE)).allowed


def test_idempotency_is_deterministic_and_duplicate_persistence_is_rejected(tmp_path):
    db = setup_review(tmp_path / "idempotency")
    key = build_idempotency_key("APP-7A", ActionType.CREATE_EXCEPTION_CASE, "INV002")
    assert key == build_idempotency_key("APP-7A", "CREATE_EXCEPTION_CASE", "INV002")
    repo = ExecutionRepository(db)
    first = repo.create_request(request())
    assert first["status"] == "PREVIEWED"
    assert repo.get_by_idempotency_key(key)["execution_id"] == first["execution_id"]
    with pytest.raises(ValueError, match="already exists"):
        repo.create_request(request())
    assert not PolicyEngine(db).evaluate(request()).allowed


def test_execution_attempts_verifications_and_status_are_persisted(tmp_path):
    db = setup_review(tmp_path / "persistence")
    repo = ExecutionRepository(db)
    execution = repo.create_request(request())
    attempt = repo.add_attempt(execution["execution_id"], connector_name="synthetic_erp", operation="preview", request_payload={"invoice_id": "INV002"}, response_payload={"would_change": "exception_case"}, success=True)
    verification = repo.add_verification(execution["execution_id"], record_type="invoice", record_id="INV002", expected_state={"status": "UNCHANGED"}, observed_state={"status": "OPEN"}, verified=True, verification_message="Dry-run preview made no source-record mutation.")
    repo.update_status(execution["execution_id"], ExecutionStatus.COMPLETED)
    saved = repo.get_request(execution["execution_id"])
    assert saved["status"] == "COMPLETED"
    assert attempt.attempt_number == 1
    assert verification.verified is True
    with connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM execution_attempts WHERE execution_id = ?", (execution["execution_id"],)).fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM execution_verifications WHERE execution_id = ?", (execution["execution_id"],)).fetchone()[0] == 1
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_source_procurement_record_is_unchanged(tmp_path):
    db = setup_review(tmp_path / "readonly")
    before = connect(db).execute("SELECT total_amount, status FROM invoices WHERE invoice_id = 'INV002'").fetchone()
    repo = ExecutionRepository(db)
    repo.create_request(request())
    after = connect(db).execute("SELECT total_amount, status FROM invoices WHERE invoice_id = 'INV002'").fetchone()
    assert tuple(after) == tuple(before)
