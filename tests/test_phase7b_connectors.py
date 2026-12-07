from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.connectors.models import ConnectorCommand, ConnectorErrorCode, ConnectorHealth, ConnectorHealthStatus
from app.connectors.registry import ConnectorRegistry
from app.connectors.synthetic_erp import SyntheticERPConnector
from app.database import connect, seed_database
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest
from app.execution.policies import PolicyEngine
from app.execution.repository import ExecutionRepository
from app.execution.service import ExecutionService
from app.generator import generate_dataset


def setup_db(tmp_path, *, action: ActionType = ActionType.CREATE_EXCEPTION_CASE, approval_status: str = "APPROVED", resolution_status: str = "APPROVED", decided_by: str | None = "reviewer@example.test"):
    db = tmp_path / "phase7b.db"
    seed_database(db, generate_dataset(seed=20261206))
    now = datetime.now(timezone.utc).isoformat()
    with connect(db) as con:
        con.execute("INSERT INTO investigations (investigation_id, invoice_id, request_text, status, created_at) VALUES ('INVEST-7B', 'INV002', 'Phase 7B test', 'COMPLETED', ?)", (now,))
        con.execute("INSERT INTO approval_requests (approval_id, investigation_id, status, requested_action, rationale, requested_at, decided_at, decided_by) VALUES ('APP-7B', 'INVEST-7B', ?, 'review', 'test', ?, ?, ?)", (approval_status, now, now if decided_by else None, decided_by))
        con.execute("INSERT INTO resolution_records (resolution_id, investigation_id, approval_id, resolution_type, action_type, target_record_id, status, action_description, created_at, decided_at) VALUES ('RES-7B', 'INVEST-7B', 'APP-7B', 'PROCUREMENT_EXCEPTION_REVIEW', ?, 'INV002', ?, 'test', ?, ?)", (action.value, resolution_status, now, now))
    return db


def make_request(action: ActionType, *, mode: ExecutionMode = ExecutionMode.LIVE, payload: dict | None = None) -> ExecutionRequest:
    return ExecutionRequest(resolution_id="RES-7B", approval_id="APP-7B", investigation_id="INVEST-7B", action_type=action, target_record_id="INV002", connector_name="synthetic_erp", mode=mode, requested_by="executor@example.test", request_payload=payload or {})


def payload_for(action: ActionType) -> dict:
    return {
        ActionType.PLACE_INVOICE_ON_HOLD: {"reason": "Amount mismatch requires procurement review."},
        ActionType.CREATE_EXCEPTION_CASE: {"title": "Amount mismatch", "description": "Invoice exceeds PO total.", "severity": "HIGH"},
        ActionType.ADD_REVIEW_NOTE: {"note": "Reviewed by procurement operations."},
        ActionType.REQUEST_VENDOR_REVIEW: {"reason": "Vendor confirmation required."},
    }[action]


@pytest.mark.parametrize("action", list(ActionType))
def test_all_four_actions_execute_and_verify_without_mutating_source(tmp_path, action):
    db = setup_db(tmp_path / action.value, action=action)
    before = tuple(connect(db).execute("SELECT total_amount, status, vendor_id FROM invoices WHERE invoice_id = 'INV002'").fetchone())
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(action, payload=payload_for(action)))
    connector = SyntheticERPConnector(db)
    registry = ConnectorRegistry()
    registry.register(connector)
    result = ExecutionService(db, registry=registry, policy_engine=PolicyEngine(db, live_execution_enabled=True)).execute(execution["execution_id"])
    assert result["status"] == "COMPLETED"
    assert result["verification"]["verified"] is True
    after = tuple(connect(db).execute("SELECT total_amount, status, vendor_id FROM invoices WHERE invoice_id = 'INV002'").fetchone())
    assert after == before
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 1
    assert connect(db).execute("PRAGMA foreign_key_check").fetchall() == []


def test_connector_duplicate_operation_replays_original_reference(tmp_path):
    db = setup_db(tmp_path)
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    command = ConnectorCommand(execution_id=execution["execution_id"], idempotency_key=execution["idempotency_key"], action_type=ActionType.CREATE_EXCEPTION_CASE, target_record_id="INV002", requested_by="executor@example.test", payload=payload_for(ActionType.CREATE_EXCEPTION_CASE))
    connector = SyntheticERPConnector(db)
    first = connector.execute(command)
    second = connector.execute(command)
    assert first.success and second.success
    assert second.external_reference == first.external_reference
    assert second.response_payload["idempotent_replay"] is True
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 1


def test_invalid_target_and_payload_do_not_create_operations(tmp_path):
    db = setup_db(tmp_path)
    connector = SyntheticERPConnector(db)
    invalid_target = connector.execute(ConnectorCommand(execution_id="E1", idempotency_key="K1", action_type=ActionType.CREATE_EXCEPTION_CASE, target_record_id="MISSING", requested_by="x", payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    invalid_payload = connector.execute(ConnectorCommand(execution_id="E1", idempotency_key="K2", action_type=ActionType.ADD_REVIEW_NOTE, target_record_id="INV002", requested_by="x", payload={"unexpected": "x"}))
    assert invalid_target.error_code == ConnectorErrorCode.INVALID_TARGET
    assert invalid_payload.error_code == ConnectorErrorCode.INVALID_PAYLOAD
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0


def test_retryable_and_permanent_failures_are_persisted_as_distinct_states(tmp_path):
    retry_db = setup_db(tmp_path / "retry")
    retry_repo = ExecutionRepository(retry_db)
    retry_execution = retry_repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    retry_registry = ConnectorRegistry()
    retry_registry.register(SyntheticERPConnector(retry_db, failure_plan={"TRANSIENT_FAILURE": 1}))
    retry_result = ExecutionService(retry_db, registry=retry_registry, policy_engine=PolicyEngine(retry_db, live_execution_enabled=True)).execute(retry_execution["execution_id"])
    assert retry_result["status"] == "FAILED_RETRYABLE"

    final_db = setup_db(tmp_path / "final")
    final_repo = ExecutionRepository(final_db)
    final_execution = final_repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    final_registry = ConnectorRegistry()
    final_registry.register(SyntheticERPConnector(final_db, failure_plan={"PERMANENT_FAILURE": 1}))
    final_result = ExecutionService(final_db, registry=final_registry, policy_engine=PolicyEngine(final_db, live_execution_enabled=True)).execute(final_execution["execution_id"])
    assert final_result["status"] == "FAILED_FINAL"


def test_connector_unavailability_blocks_before_operation(tmp_path):
    db = setup_db(tmp_path)
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    registry = ConnectorRegistry()
    registry.register(SyntheticERPConnector(db, available=False))
    result = ExecutionService(db, registry=registry, policy_engine=PolicyEngine(db, live_execution_enabled=True)).execute(execution["execution_id"])
    assert result["status"] == "FAILED_RETRYABLE"
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0


def test_verification_failure_is_terminal_and_recorded(tmp_path):
    db = setup_db(tmp_path)
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    registry = ConnectorRegistry()
    registry.register(SyntheticERPConnector(db, failure_plan={"VERIFICATION_FAILED": 1}))
    result = ExecutionService(db, registry=registry, policy_engine=PolicyEngine(db, live_execution_enabled=True)).execute(execution["execution_id"])
    assert result["status"] == "VERIFICATION_FAILED"
    assert connect(db).execute("SELECT verified FROM execution_verifications").fetchone()[0] == 0


def test_dry_run_never_mutates_synthetic_erp(tmp_path):
    db = setup_db(tmp_path)
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, mode=ExecutionMode.DRY_RUN, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    registry = ConnectorRegistry()
    registry.register(SyntheticERPConnector(db))
    result = ExecutionService(db, registry=registry).execute(execution["execution_id"])
    assert result["status"] == "PREVIEWED"
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0
    assert connect(db).execute("SELECT COUNT(*) FROM execution_attempts").fetchone()[0] == 1


def test_pending_approval_is_revalidated_and_cannot_execute(tmp_path):
    db = setup_db(tmp_path, approval_status="PENDING", resolution_status="PROPOSED")
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))
    registry = ConnectorRegistry()
    registry.register(SyntheticERPConnector(db))
    result = ExecutionService(db, registry=registry, policy_engine=PolicyEngine(db, live_execution_enabled=True)).execute(execution["execution_id"])
    assert result["status"] == "BLOCKED"
    assert connect(db).execute("SELECT COUNT(*) FROM synthetic_erp_operations").fetchone()[0] == 0


def test_unsupported_connector_capability_fails_without_mutation(tmp_path):
    db = setup_db(tmp_path)
    repo = ExecutionRepository(db)
    execution = repo.create_request(make_request(ActionType.CREATE_EXCEPTION_CASE, payload=payload_for(ActionType.CREATE_EXCEPTION_CASE)))

    class HoldOnlyConnector:
        name = "synthetic_erp"

        def health_check(self):
            return ConnectorHealth(connector_name=self.name, status=ConnectorHealthStatus.HEALTHY, checked_at=datetime.now(timezone.utc).isoformat(), message="hold only", capabilities=[ActionType.PLACE_INVOICE_ON_HOLD])

    registry = ConnectorRegistry()
    registry.register(HoldOnlyConnector())
    result = ExecutionService(db, registry=registry, policy_engine=PolicyEngine(db, live_execution_enabled=True)).execute(execution["execution_id"])
    assert result["status"] == "FAILED_FINAL"
    assert result["error_code"] == ConnectorErrorCode.UNSUPPORTED_ACTION.value
