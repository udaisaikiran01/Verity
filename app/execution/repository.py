from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.database import connect
from app.execution.idempotency import build_idempotency_key
from app.execution.models import ExecutionAttempt, ExecutionRequest, ExecutionStatus, ExecutionVerification


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    for field in ("request_payload", "response_payload", "expected_state", "observed_state"):
        if result.get(field) is not None:
            result[field] = json.loads(result[field])
    return result


class ExecutionRepository:
    """Persistence boundary for Phase 7A execution intent and evidence."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def create_request(self, request: ExecutionRequest, *, execution_id: str | None = None, status: ExecutionStatus | None = None) -> dict[str, Any]:
        key = request.idempotency_key or build_idempotency_key(request.approval_id, request.action_type, request.target_record_id)
        execution_id = execution_id or str(uuid4())
        now = utc_now()
        initial_status = status or (ExecutionStatus.PREVIEWED if request.mode.value == "DRY_RUN" else ExecutionStatus.READY)
        with connect(self.db_path) as connection:
            try:
                connection.execute(
                    "INSERT INTO execution_requests (execution_id, resolution_id, approval_id, investigation_id, action_type, target_record_id, connector_name, mode, status, idempotency_key, requested_by, request_payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (execution_id, request.resolution_id, request.approval_id, request.investigation_id, request.action_type.value, request.target_record_id, request.connector_name, request.mode.value, initial_status.value, key, request.requested_by, _json(request.request_payload), now),
                )
            except sqlite3.IntegrityError as exc:
                if "idempotency" in str(exc).lower() or "UNIQUE" in str(exc).upper():
                    raise ValueError(f"Execution already exists for idempotency key: {key}") from exc
                raise
        return self.get_request(execution_id) or {}

    def get_request(self, execution_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _row(connection.execute("SELECT * FROM execution_requests WHERE execution_id = ?", (execution_id,)).fetchone())

    def get_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _row(connection.execute("SELECT * FROM execution_requests WHERE idempotency_key = ?", (idempotency_key,)).fetchone())

    def list_requests(self, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with connect(self.db_path) as connection:
            return [_row(row) for row in connection.execute("SELECT * FROM execution_requests ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]

    def update_status(self, execution_id: str, status: ExecutionStatus, *, error_code: str | None = None, error_message: str | None = None) -> None:
        allowed = {item.value for item in ExecutionStatus}
        if status.value not in allowed:
            raise ValueError("Unsupported execution status")
        now = utc_now()
        started_at = now if status == ExecutionStatus.EXECUTING else None
        completed_at = now if status in {ExecutionStatus.COMPLETED, ExecutionStatus.SUCCEEDED, ExecutionStatus.FAILED_FINAL, ExecutionStatus.VERIFICATION_FAILED} else None
        with connect(self.db_path) as connection:
            row = connection.execute("SELECT execution_id FROM execution_requests WHERE execution_id = ?", (execution_id,)).fetchone()
            if row is None:
                raise ValueError(f"Execution not found: {execution_id}")
            connection.execute("UPDATE execution_requests SET status = ?, started_at = COALESCE(?, started_at), completed_at = COALESCE(?, completed_at), error_code = ?, error_message = ? WHERE execution_id = ?", (status.value, started_at, completed_at, error_code, error_message, execution_id))

    def add_attempt(self, execution_id: str, *, connector_name: str, operation: str, request_payload: dict[str, Any], response_payload: dict[str, Any] | None = None, external_reference: str | None = None, success: bool, retryable: bool = False, error_code: str | None = None, error_message: str | None = None, started_at: str | None = None, completed_at: str | None = None) -> ExecutionAttempt:
        with connect(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM execution_requests WHERE execution_id = ?", (execution_id,)).fetchone() is None:
                raise ValueError(f"Execution not found: {execution_id}")
            number = connection.execute("SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM execution_attempts WHERE execution_id = ?", (execution_id,)).fetchone()[0]
            attempt = ExecutionAttempt(attempt_id=str(uuid4()), execution_id=execution_id, attempt_number=number, connector_name=connector_name, operation=operation, request_payload=request_payload, response_payload=response_payload, external_reference=external_reference, success=success, retryable=retryable, error_code=error_code, error_message=error_message, started_at=started_at or utc_now(), completed_at=completed_at)
            connection.execute("INSERT INTO execution_attempts (attempt_id, execution_id, attempt_number, connector_name, operation, request_payload, response_payload, external_reference, success, retryable, error_code, error_message, started_at, completed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (attempt.attempt_id, execution_id, number, connector_name, operation, _json(request_payload), _json(response_payload) if response_payload is not None else None, external_reference, int(success), int(retryable), error_code, error_message, attempt.started_at, completed_at))
        return attempt

    def add_verification(self, execution_id: str, *, record_type: str, record_id: str, expected_state: dict[str, Any], observed_state: dict[str, Any], verified: bool, verification_message: str) -> ExecutionVerification:
        verification = ExecutionVerification(verification_id=str(uuid4()), execution_id=execution_id, record_type=record_type, record_id=record_id, expected_state=expected_state, observed_state=observed_state, verified=verified, verification_message=verification_message, created_at=utc_now())
        with connect(self.db_path) as connection:
            if connection.execute("SELECT 1 FROM execution_requests WHERE execution_id = ?", (execution_id,)).fetchone() is None:
                raise ValueError(f"Execution not found: {execution_id}")
            connection.execute("INSERT INTO execution_verifications (verification_id, execution_id, record_type, record_id, expected_state, observed_state, verified, verification_message, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (verification.verification_id, execution_id, record_type, record_id, _json(expected_state), _json(observed_state), int(verified), verification_message, verification.created_at))
        return verification
