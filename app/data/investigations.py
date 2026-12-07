from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.agent.state import InvestigationState
from app.database import connect


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class InvestigationRepository:
    """Persistence boundary for investigation state and audit records."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def create(self, invoice_id: str, request_text: str) -> InvestigationState:
        state = InvestigationState(
            investigation_id=str(uuid4()),
            invoice_id=invoice_id,
            request_text=request_text,
            status="RUNNING",
            created_at=utc_now(),
        )
        with connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO investigations (investigation_id, invoice_id, request_text, status, created_at) VALUES (?, ?, ?, ?, ?)",
                (state.investigation_id, state.invoice_id, state.request_text, state.status, state.created_at),
            )
        return state

    def update(self, investigation_id: str, **fields: Any) -> None:
        allowed = {"status", "summary", "recommendation", "confidence", "llm_call_count", "input_tokens", "output_tokens", "completed_at"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unsupported investigation fields: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{field} = ?" for field in fields)
        with connect(self.db_path) as connection:
            cursor = connection.execute(
                f"UPDATE investigations SET {assignments} WHERE investigation_id = ?",
                (*fields.values(), investigation_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Investigation not found: {investigation_id}")

    def add_audit_event(
        self,
        investigation_id: str,
        event_type: str,
        *,
        tool_name: str | None = None,
        input_summary: Any | None = None,
        output_summary: Any | None = None,
        success: bool = True,
        error_message: str | None = None,
    ) -> str:
        event_id = str(uuid4())
        with connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO audit_events (event_id, investigation_id, event_type, tool_name, input_summary, output_summary, success, error_message, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, investigation_id, event_type, tool_name, _json(input_summary) if input_summary is not None else None, _json(output_summary) if output_summary is not None else None, int(success), error_message, utc_now()),
            )
        return event_id

    def add_finding(self, investigation_id: str, category: str, severity: str, description: str, certainty: str = "verified") -> str:
        finding_id = str(uuid4())
        with connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO investigation_findings (finding_id, investigation_id, category, severity, description, certainty, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (finding_id, investigation_id, category, severity, description, certainty, utc_now()),
            )
        return finding_id

    def add_evidence(self, investigation_id: str, record_type: str, record_id: str, field_name: str | None, evidence_summary: str) -> str:
        evidence_id = str(uuid4())
        with connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO evidence_references (evidence_id, investigation_id, record_type, record_id, field_name, evidence_summary) VALUES (?, ?, ?, ?, ?, ?)",
                (evidence_id, investigation_id, record_type, record_id, field_name, evidence_summary),
            )
        return evidence_id

    def get(self, investigation_id: str) -> sqlite3.Row | None:
        with connect(self.db_path) as connection:
            return connection.execute("SELECT * FROM investigations WHERE investigation_id = ?", (investigation_id,)).fetchone()

    def counts(self, investigation_id: str) -> dict[str, int]:
        with connect(self.db_path) as connection:
            return {
                "findings": connection.execute("SELECT COUNT(*) FROM investigation_findings WHERE investigation_id = ?", (investigation_id,)).fetchone()[0],
                "evidence": connection.execute("SELECT COUNT(*) FROM evidence_references WHERE investigation_id = ?", (investigation_id,)).fetchone()[0],
                "audit_events": connection.execute("SELECT COUNT(*) FROM audit_events WHERE investigation_id = ?", (investigation_id,)).fetchone()[0],
            }

    def list_audit_events(self, investigation_id: str) -> list[sqlite3.Row]:
        with connect(self.db_path) as connection:
            return connection.execute("SELECT * FROM audit_events WHERE investigation_id = ? ORDER BY created_at, event_id", (investigation_id,)).fetchall()

    def list_investigations(self, limit: int = 100) -> list[sqlite3.Row]:
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500")
        with connect(self.db_path) as connection:
            return connection.execute("SELECT * FROM investigations ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()

    def list_findings(self, investigation_id: str) -> list[sqlite3.Row]:
        with connect(self.db_path) as connection:
            return connection.execute("SELECT * FROM investigation_findings WHERE investigation_id = ? ORDER BY created_at, finding_id", (investigation_id,)).fetchall()

    def list_evidence(self, investigation_id: str) -> list[sqlite3.Row]:
        with connect(self.db_path) as connection:
            return connection.execute("SELECT * FROM evidence_references WHERE investigation_id = ? ORDER BY evidence_id", (investigation_id,)).fetchall()

    def dashboard_counts(self) -> dict[str, int]:
        with connect(self.db_path) as connection:
            return {
                "total_invoices": connection.execute("SELECT COUNT(*) FROM invoices").fetchone()[0],
                "exceptions_detected": connection.execute("SELECT COUNT(DISTINCT investigation_id) FROM investigation_findings").fetchone()[0],
                "resolved_investigations": connection.execute("SELECT COUNT(*) FROM investigations WHERE status = 'COMPLETED'").fetchone()[0],
                "pending_human_approvals": connection.execute("SELECT COUNT(*) FROM approval_requests WHERE status = 'PENDING'").fetchone()[0],
            }

    def ensure_review_request(self, investigation_id: str) -> dict[str, Any] | None:
        investigation = self.get(investigation_id)
        if investigation is None:
            raise ValueError(f"Investigation not found: {investigation_id}")
        finding_count = self.counts(investigation_id)["findings"]
        if finding_count == 0:
            return None
        existing = self.get_approval_for_investigation(investigation_id)
        if existing is not None:
            return existing
        approval_id = str(uuid4())
        resolution_id = str(uuid4())
        requested_action = "review_and_authorize_exception_resolution"
        rationale = investigation["summary"] or "Investigation produced findings requiring human review."
        now = utc_now()
        with connect(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO approval_requests (approval_id, investigation_id, status, requested_action, rationale, requested_at) VALUES (?, ?, 'PENDING', ?, ?, ?)",
                (approval_id, investigation_id, requested_action, rationale, now),
            )
            connection.execute(
                "INSERT INTO resolution_records (resolution_id, investigation_id, approval_id, resolution_type, action_type, target_record_id, status, action_description, created_at) VALUES (?, ?, ?, 'PROCUREMENT_EXCEPTION_REVIEW', 'CREATE_EXCEPTION_CASE', ?, 'PROPOSED', ?, ?)",
                (resolution_id, investigation_id, approval_id, investigation["invoice_id"], investigation["recommendation"] or rationale, now),
            )
            connection.execute(
                "INSERT INTO audit_events (event_id, investigation_id, event_type, input_summary, output_summary, success, created_at) VALUES (?, ?, 'approval_requested', ?, ?, 1, ?)",
                (str(uuid4()), investigation_id, _json({"approval_id": approval_id}), _json({"requested_action": requested_action}), now),
            )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT a.*, r.resolution_id, r.resolution_type, r.action_type, r.target_record_id, r.status AS resolution_status, r.action_description, r.created_at AS resolution_created_at, r.decided_at AS resolution_decided_at FROM approval_requests a JOIN resolution_records r ON r.approval_id = a.approval_id WHERE a.approval_id = ?",
                (approval_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_approval_for_investigation(self, investigation_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT a.*, r.resolution_id, r.resolution_type, r.action_type, r.target_record_id, r.status AS resolution_status, r.action_description, r.created_at AS resolution_created_at, r.decided_at AS resolution_decided_at FROM approval_requests a JOIN resolution_records r ON r.approval_id = a.approval_id WHERE a.investigation_id = ?",
                (investigation_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_approvals(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500")
        query = "SELECT a.*, r.resolution_id, r.resolution_type, r.action_type, r.target_record_id, r.status AS resolution_status, r.action_description, r.created_at AS resolution_created_at, r.decided_at AS resolution_decided_at FROM approval_requests a JOIN resolution_records r ON r.approval_id = a.approval_id"
        params: list[Any] = []
        if status:
            if status not in {"PENDING", "APPROVED", "REJECTED"}:
                raise ValueError("Unsupported approval status")
            query += " WHERE a.status = ?"
            params.append(status)
        query += " ORDER BY a.requested_at DESC LIMIT ?"
        params.append(limit)
        with connect(self.db_path) as connection:
            return [dict(row) for row in connection.execute(query, params).fetchall()]

    def decide_approval(self, approval_id: str, decision: str, decided_by: str, decision_note: str | None = None) -> dict[str, Any]:
        if decision not in {"APPROVE", "REJECT"}:
            raise ValueError("decision must be APPROVE or REJECT")
        if not decided_by.strip():
            raise ValueError("decided_by is required")
        status = "APPROVED" if decision == "APPROVE" else "REJECTED"
        resolution_status = status
        now = utc_now()
        with connect(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT investigation_id, status FROM approval_requests WHERE approval_id = ?", (approval_id,)).fetchone()
            if row is None:
                raise ValueError(f"Approval not found: {approval_id}")
            if row["status"] != "PENDING":
                raise ValueError(f"Approval is already {row['status']}")
            connection.execute(
                "UPDATE approval_requests SET status = ?, decided_at = ?, decided_by = ?, decision_note = ? WHERE approval_id = ?",
                (status, now, decided_by.strip(), decision_note, approval_id),
            )
            connection.execute(
                "UPDATE resolution_records SET status = ?, decided_at = ? WHERE approval_id = ?",
                (resolution_status, now, approval_id),
            )
            connection.execute(
                "INSERT INTO audit_events (event_id, investigation_id, event_type, input_summary, output_summary, success, created_at) VALUES (?, ?, 'human_approval_decision', ?, ?, 1, ?)",
                (str(uuid4()), row["investigation_id"], _json({"approval_id": approval_id, "decision": decision, "decided_by": decided_by.strip()}), _json({"resolution_status": resolution_status, "decision_note": decision_note}), now),
            )
        return self.get_approval(approval_id) or {}
