from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import settings
from app.database import connect
from app.execution.idempotency import build_idempotency_key
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest, PolicyCheck, PolicyDecision


ALLOWLIST = frozenset(item.value for item in ActionType)


def _check(code: str, passed: bool, message: str) -> PolicyCheck:
    return PolicyCheck(code=code, passed=passed, message=message)


class PolicyEngine:
    """Purely deterministic authorization gate; it never calls a connector."""

    def __init__(self, db_path: Path, *, live_execution_enabled: bool | None = None) -> None:
        self.db_path = db_path
        self.live_execution_enabled = settings.live_execution_enabled if live_execution_enabled is None else live_execution_enabled

    def evaluate(self, request: ExecutionRequest, *, ignore_execution_id: str | None = None) -> PolicyDecision:
        checks: list[PolicyCheck] = []
        action = request.action_type.value
        checks.append(_check("ACTION_ALLOWLIST", action in ALLOWLIST, "Action is in the Phase 7A execution allowlist." if action in ALLOWLIST else "Action is not allowlisted."))
        checks.append(_check("REVIEWER_IDENTITY", bool(request.requested_by.strip()), "Requester identity is present." if request.requested_by.strip() else "Requester identity is required."))
        expected_key = build_idempotency_key(request.approval_id, request.action_type, request.target_record_id)
        key = request.idempotency_key or expected_key
        checks.append(_check("IDEMPOTENCY_FORMAT", key == expected_key, "Idempotency key is deterministic." if key == expected_key else "Idempotency key does not match the deterministic format."))
        checks.append(_check("EXECUTION_MODE", request.mode == ExecutionMode.DRY_RUN or self.live_execution_enabled, "Dry-run mode is permitted." if request.mode == ExecutionMode.DRY_RUN else "Live execution is explicitly enabled." if self.live_execution_enabled else "Live execution is disabled by the Phase 7A safe default."))

        with connect(self.db_path) as connection:
            approval = connection.execute(
                "SELECT a.status AS approval_status, a.decided_by, a.investigation_id AS approval_investigation_id, r.resolution_id, r.status AS resolution_status, r.action_type AS approved_action, r.target_record_id AS approved_target, r.investigation_id AS resolution_investigation_id FROM approval_requests a JOIN resolution_records r ON r.approval_id = a.approval_id WHERE a.approval_id = ? AND r.resolution_id = ?",
                (request.approval_id, request.resolution_id),
            ).fetchone()
            checks.append(_check("APPROVAL_EXISTS", approval is not None, "Approval and resolution are linked." if approval else "Approval or resolution was not found."))
            if approval:
                checks.append(_check("APPROVAL_APPROVED", approval["approval_status"] == "APPROVED", "Approval is approved." if approval["approval_status"] == "APPROVED" else "Approval must be APPROVED."))
                checks.append(_check("RESOLUTION_APPROVED", approval["resolution_status"] == "APPROVED", "Resolution is approved." if approval["resolution_status"] == "APPROVED" else "Resolution must be APPROVED."))
                same_investigation = approval["approval_investigation_id"] == request.investigation_id == approval["resolution_investigation_id"]
                checks.append(_check("INVESTIGATION_MATCH", same_investigation, "Approval, resolution, and request share an investigation." if same_investigation else "Approval, resolution, and request investigation IDs do not match."))
                action_match = approval["approved_action"] == action
                target_match = approval["approved_target"] in {None, request.target_record_id}
                checks.append(_check("APPROVED_ACTION_MATCH", action_match and target_match, "Requested action and target match the approved resolution." if action_match and target_match else "Requested action or target does not match the approved resolution."))
                reviewer_present = bool(approval["decided_by"] and str(approval["decided_by"]).strip())
                checks.append(_check("DECIDED_BY_PRESENT", reviewer_present, "Reviewer identity is recorded." if reviewer_present else "Reviewer identity is required."))

            invoice = connection.execute("SELECT invoice_id, status FROM invoices WHERE invoice_id = ?", (request.target_record_id,)).fetchone()
            exists = invoice is not None
            checks.append(_check("INVOICE_EXISTS", exists, "Target invoice exists." if exists else "Target invoice does not exist."))
            if request.action_type == ActionType.PLACE_INVOICE_ON_HOLD:
                not_paid = exists and str(invoice["status"]).upper() != "PAID"
                checks.append(_check("INVOICE_NOT_PAID", not_paid, "Invoice is not paid." if not_paid else "A paid invoice cannot be placed on hold."))

            existing = connection.execute("SELECT status FROM execution_requests WHERE idempotency_key = ?", (key,)).fetchone()
            duplicate = existing is not None and existing["status"] in {"COMPLETED", "SUCCEEDED", "EXECUTING", "VERIFYING", "PREVIEWED", "READY", "FAILED_FINAL"}
            if existing is not None and ignore_execution_id is not None:
                owner = connection.execute("SELECT execution_id FROM execution_requests WHERE idempotency_key = ?", (key,)).fetchone()
                if owner is not None and owner["execution_id"] == ignore_execution_id:
                    duplicate = False
            checks.append(_check("IDEMPOTENCY_UNUSED", not duplicate, "Idempotency key has not been used." if not duplicate else f"Idempotency key already has execution status {existing['status']}."))

        failed = next((item for item in checks if not item.passed), None)
        return PolicyDecision(allowed=failed is None, code="ALLOWED" if failed is None else failed.code, message="All deterministic policy checks passed." if failed is None else failed.message, checks=checks)
