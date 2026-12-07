from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.connectors.models import (
    ConnectorCommand,
    ConnectorErrorCode,
    ConnectorHealth,
    ConnectorHealthStatus,
    ConnectorResult,
    VerificationRequest,
    VerificationResult,
)
from app.database import connect
from app.execution.models import ActionType


_CAPABILITIES = list(ActionType)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class SyntheticERPConnector:
    name = "synthetic_erp"

    def __init__(self, db_path: Path, *, available: bool = True, failure_plan: dict[str, int] | None = None) -> None:
        self.db_path = db_path
        self.available = available
        self.failure_plan = dict(failure_plan or {})

    def _consume_failure(self, code: str) -> bool:
        remaining = self.failure_plan.get(code, 0)
        if remaining <= 0:
            return False
        self.failure_plan[code] = remaining - 1
        return True

    def health_check(self) -> ConnectorHealth:
        now = _now()
        if not self.available or self._consume_failure(ConnectorErrorCode.CONNECTOR_UNAVAILABLE.value):
            return ConnectorHealth(connector_name=self.name, status=ConnectorHealthStatus.UNAVAILABLE, checked_at=now, message="Synthetic ERP connector is unavailable.", capabilities=[])
        return ConnectorHealth(connector_name=self.name, status=ConnectorHealthStatus.HEALTHY, checked_at=now, message="Synthetic ERP connector is ready.", capabilities=_CAPABILITIES)

    def _result_failure(self, command: ConnectorCommand, code: ConnectorErrorCode, message: str, *, retryable: bool = False, started_at: str | None = None) -> ConnectorResult:
        now = _now()
        return ConnectorResult(connector_name=self.name, execution_id=command.execution_id, idempotency_key=command.idempotency_key, success=False, operation=command.action_type.value, response_payload={}, retryable=retryable, error_code=code, error_message=message, started_at=started_at or now, completed_at=now)

    def _validate_payload(self, command: ConnectorCommand) -> str | None:
        payload = command.payload
        required: dict[ActionType, set[str]] = {
            ActionType.PLACE_INVOICE_ON_HOLD: {"reason"},
            ActionType.CREATE_EXCEPTION_CASE: {"description"},
            ActionType.ADD_REVIEW_NOTE: {"note"},
            ActionType.REQUEST_VENDOR_REVIEW: set(),
        }
        allowed: dict[ActionType, set[str]] = {
            ActionType.PLACE_INVOICE_ON_HOLD: {"reason"},
            ActionType.CREATE_EXCEPTION_CASE: {"title", "description", "severity"},
            ActionType.ADD_REVIEW_NOTE: {"note"},
            ActionType.REQUEST_VENDOR_REVIEW: {"reason"},
        }
        missing = required[command.action_type] - set(payload)
        if missing:
            return f"Missing required payload fields: {sorted(missing)}"
        unknown = set(payload) - allowed[command.action_type]
        if unknown:
            return f"Unsupported payload fields: {sorted(unknown)}"
        for key, value in payload.items():
            if not isinstance(value, str) or not value.strip():
                return f"Payload field must be a non-empty string: {key}"
        return None

    def execute(self, command: ConnectorCommand) -> ConnectorResult:
        started = _now()
        with connect(self.db_path) as connection:
            existing = connection.execute("SELECT * FROM synthetic_erp_operations WHERE idempotency_key = ?", (command.idempotency_key,)).fetchone()
            if existing is not None:
                response = json.loads(existing["response_payload"])
                response["idempotent_replay"] = True
                return ConnectorResult(connector_name=self.name, execution_id=command.execution_id, idempotency_key=command.idempotency_key, success=existing["status"] == "SUCCEEDED", external_reference=existing["external_reference"], operation=command.action_type.value, response_payload=response, started_at=started, completed_at=_now())

        if not self.available:
            return self._result_failure(command, ConnectorErrorCode.CONNECTOR_UNAVAILABLE, "Synthetic ERP connector is unavailable.", retryable=True, started_at=started)
        if self._consume_failure(ConnectorErrorCode.TRANSIENT_FAILURE.value):
            return self._result_failure(command, ConnectorErrorCode.TRANSIENT_FAILURE, "Deterministic transient connector failure.", retryable=True, started_at=started)
        if self._consume_failure(ConnectorErrorCode.PERMANENT_FAILURE.value):
            return self._result_failure(command, ConnectorErrorCode.PERMANENT_FAILURE, "Deterministic permanent connector failure.", retryable=False, started_at=started)
        payload_error = self._validate_payload(command)
        if payload_error:
            return self._result_failure(command, ConnectorErrorCode.INVALID_PAYLOAD, payload_error, started_at=started)

        operation_id = str(uuid4())
        external_reference = f"SYN-ERP-OP-{uuid4().hex[:12].upper()}"
        response: dict[str, Any] = {"target_record_id": command.target_record_id, "action_type": command.action_type.value}
        with connect(self.db_path) as connection:
            invoice = connection.execute("SELECT invoice_id, vendor_id, status FROM invoices WHERE invoice_id = ?", (command.target_record_id,)).fetchone()
            if invoice is None:
                return self._result_failure(command, ConnectorErrorCode.INVALID_TARGET, "Target invoice does not exist.", started_at=started)
            if command.action_type == ActionType.PLACE_INVOICE_ON_HOLD and str(invoice["status"]).upper() == "PAID":
                return self._result_failure(command, ConnectorErrorCode.INVALID_TARGET, "A paid invoice cannot be placed on hold.", started_at=started)

            now = _now()
            try:
                connection.execute("BEGIN IMMEDIATE")
                if command.action_type == ActionType.PLACE_INVOICE_ON_HOLD:
                    response.update({"hold_status": "ON_HOLD", "reason": command.payload["reason"]})
                elif command.action_type == ActionType.CREATE_EXCEPTION_CASE:
                    response.update({"case_id": f"SYN-CASE-{uuid4().hex[:12].upper()}", "status": "OPEN"})
                elif command.action_type == ActionType.ADD_REVIEW_NOTE:
                    response.update({"note_id": f"SYN-NOTE-{uuid4().hex[:12].upper()}"})
                elif command.action_type == ActionType.REQUEST_VENDOR_REVIEW:
                    response.update({"review_id": f"SYN-REVIEW-{uuid4().hex[:12].upper()}", "status": "REQUESTED", "vendor_id": invoice["vendor_id"]})
                connection.execute("INSERT INTO synthetic_erp_operations (operation_id, execution_id, idempotency_key, action_type, target_record_id, external_reference, status, request_payload, response_payload, created_at) VALUES (?, ?, ?, ?, ?, ?, 'SUCCEEDED', ?, ?, ?)", (operation_id, command.execution_id, command.idempotency_key, command.action_type.value, command.target_record_id, external_reference, _json(command.payload), _json(response), now))
                if command.action_type == ActionType.PLACE_INVOICE_ON_HOLD:
                    connection.execute("INSERT INTO synthetic_erp_invoice_controls (invoice_id, hold_status, hold_reason, source_operation_id, updated_at) VALUES (?, 'ON_HOLD', ?, ?, ?) ON CONFLICT(invoice_id) DO UPDATE SET hold_status = 'ON_HOLD', hold_reason = excluded.hold_reason, source_operation_id = excluded.source_operation_id, updated_at = excluded.updated_at", (command.target_record_id, command.payload["reason"], operation_id, now))
                elif command.action_type == ActionType.CREATE_EXCEPTION_CASE:
                    connection.execute("INSERT INTO synthetic_erp_exception_cases (case_id, invoice_id, status, description, source_operation_id, created_at) VALUES (?, ?, 'OPEN', ?, ?, ?)", (response["case_id"], command.target_record_id, command.payload["description"], operation_id, now))
                elif command.action_type == ActionType.ADD_REVIEW_NOTE:
                    connection.execute("INSERT INTO synthetic_erp_review_notes (note_id, invoice_id, note_text, created_by, source_operation_id, created_at) VALUES (?, ?, ?, ?, ?, ?)", (response["note_id"], command.target_record_id, command.payload["note"], command.requested_by, operation_id, now))
                elif command.action_type == ActionType.REQUEST_VENDOR_REVIEW:
                    connection.execute("INSERT INTO synthetic_erp_vendor_reviews (review_id, invoice_id, status, requested_by, source_operation_id, created_at) VALUES (?, ?, 'REQUESTED', ?, ?, ?)", (response["review_id"], command.target_record_id, command.requested_by, operation_id, now))
                connection.commit()
            except sqlite3.IntegrityError:
                connection.rollback()
                replay = connection.execute("SELECT * FROM synthetic_erp_operations WHERE idempotency_key = ?", (command.idempotency_key,)).fetchone()
                if replay is not None:
                    replay_response = json.loads(replay["response_payload"])
                    replay_response["idempotent_replay"] = True
                    return ConnectorResult(connector_name=self.name, execution_id=command.execution_id, idempotency_key=command.idempotency_key, success=True, external_reference=replay["external_reference"], operation=command.action_type.value, response_payload=replay_response, started_at=started, completed_at=_now())
                raise
        return ConnectorResult(connector_name=self.name, execution_id=command.execution_id, idempotency_key=command.idempotency_key, success=True, external_reference=external_reference, operation=command.action_type.value, response_payload=response, started_at=started, completed_at=_now())

    def verify(self, request: VerificationRequest) -> VerificationResult:
        with connect(self.db_path) as connection:
            operation = connection.execute("SELECT * FROM synthetic_erp_operations WHERE external_reference = ? AND idempotency_key IS NOT NULL", (request.external_reference,)).fetchone()
            if operation is None or operation["target_record_id"] != request.target_record_id or operation["action_type"] != request.action_type.value:
                return VerificationResult(verified=False, record_type="synthetic_erp_operation", record_id=request.target_record_id, expected_state=request.expected_state, observed_state={}, message="Synthetic ERP operation was not found for verification.")
            response = json.loads(operation["response_payload"])
            observed: dict[str, Any]
            if request.action_type == ActionType.PLACE_INVOICE_ON_HOLD:
                row = connection.execute("SELECT hold_status, hold_reason FROM synthetic_erp_invoice_controls WHERE invoice_id = ?", (request.target_record_id,)).fetchone()
                observed = dict(row) if row else {}
            elif request.action_type == ActionType.CREATE_EXCEPTION_CASE:
                row = connection.execute("SELECT status, invoice_id FROM synthetic_erp_exception_cases WHERE case_id = ?", (response.get("case_id"),)).fetchone()
                observed = dict(row) if row else {}
            elif request.action_type == ActionType.ADD_REVIEW_NOTE:
                row = connection.execute("SELECT note_id, invoice_id, note_text FROM synthetic_erp_review_notes WHERE note_id = ?", (response.get("note_id"),)).fetchone()
                observed = dict(row) if row else {}
            else:
                row = connection.execute("SELECT review_id, invoice_id, status FROM synthetic_erp_vendor_reviews WHERE review_id = ?", (response.get("review_id"),)).fetchone()
                observed = dict(row) if row else {}
            if self._consume_failure(ConnectorErrorCode.VERIFICATION_FAILED.value):
                observed = {}
            verified = bool(observed) and all(observed.get(key) == value for key, value in request.expected_state.items())
            return VerificationResult(verified=verified, record_type="synthetic_erp", record_id=request.target_record_id, expected_state=request.expected_state, observed_state=observed, message="Synthetic ERP state matches expected state." if verified else "Synthetic ERP state did not match expected state.")
