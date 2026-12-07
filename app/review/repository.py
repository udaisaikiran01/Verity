from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.database import connect


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dict(row: Any) -> dict[str, Any] | None:
    return dict(row) if row else None


class ReviewQueueRepository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def enqueue(self, plan_id: str, *, execution_id: str | None = None, queue_name: str = "procurement-execution", priority: str = "NORMAL", due_at: str | None = None) -> dict[str, Any]:
        review_id = str(uuid4())
        now = _now()
        with connect(self.db_path) as connection:
            connection.execute("INSERT INTO execution_review_requests (review_id, plan_id, execution_id, status, priority, queue_name, requested_at, due_at) VALUES (?, ?, ?, 'QUEUED', ?, ?, ?, ?)", (review_id, plan_id, execution_id, priority, queue_name, now, due_at))
            self._event(connection, review_id, "QUEUED", None, "QUEUED", "system", "Plan queued for human review.")
        return self.get(review_id) or {}

    @staticmethod
    def _event(connection: Any, review_id: str, event_type: str, previous: str | None, new: str, actor: str | None, note: str | None) -> None:
        connection.execute("INSERT INTO execution_review_events (event_id, review_id, event_type, actor_id, note, previous_status, new_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (str(uuid4()), review_id, event_type, actor, note, previous, new, _now()))

    def get(self, review_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _dict(connection.execute("SELECT * FROM execution_review_requests WHERE review_id = ?", (review_id,)).fetchone())

    def list(self, *, status: str | None = "QUEUED", queue_name: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        query = "SELECT * FROM execution_review_requests"
        conditions: list[str] = []
        params: list[Any] = []
        if status:
            conditions.append("status = ?")
            params.append(status)
        if queue_name:
            conditions.append("queue_name = ?")
            params.append(queue_name)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY CASE priority WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'NORMAL' THEN 2 ELSE 3 END, requested_at LIMIT ?"
        params.append(limit)
        with connect(self.db_path) as connection:
            return [_dict(row) for row in connection.execute(query, params).fetchall()]

    def _transition(self, review_id: str, actor: str, new_status: str, allowed: set[str], *, note: str | None = None, event_type: str) -> dict[str, Any]:
        if not actor.strip():
            raise ValueError("reviewer identity is required")
        now = _now()
        with connect(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM execution_review_requests WHERE review_id = ?", (review_id,)).fetchone()
            if row is None:
                raise ValueError(f"Review request not found: {review_id}")
            if row["status"] not in allowed:
                raise ValueError(f"Review request is already {row['status']}")
            if row["status"] == "CLAIMED" and row["assigned_to"] and row["assigned_to"] != actor:
                raise ValueError("Review request is assigned to another reviewer")
            assignments = ["status = ?", "reviewer_note = ?"]
            values: list[Any] = [new_status, note]
            if new_status == "CLAIMED":
                assignments.extend(["assigned_to = ?", "claimed_at = ?"])
                values.extend([actor.strip(), now])
            if new_status in {"APPROVED", "REJECTED", "DEFERRED"}:
                assignments.extend(["decided_by = ?", "decided_at = ?"])
                values.extend([actor.strip(), now])
            values.append(review_id)
            connection.execute(f"UPDATE execution_review_requests SET {', '.join(assignments)} WHERE review_id = ?", values)
            self._event(connection, review_id, event_type, row["status"], new_status, actor.strip(), note)
        return self.get(review_id) or {}

    def claim(self, review_id: str, reviewer_id: str) -> dict[str, Any]:
        return self._transition(review_id, reviewer_id, "CLAIMED", {"QUEUED", "DEFERRED"}, event_type="CLAIMED")

    def approve(self, review_id: str, reviewer_id: str, note: str | None = None) -> dict[str, Any]:
        return self._transition(review_id, reviewer_id, "APPROVED", {"CLAIMED"}, note=note, event_type="APPROVED")

    def reject(self, review_id: str, reviewer_id: str, note: str) -> dict[str, Any]:
        if not note or not note.strip():
            raise ValueError("rejection note is required")
        return self._transition(review_id, reviewer_id, "REJECTED", {"CLAIMED"}, note=note, event_type="REJECTED")

    def defer(self, review_id: str, reviewer_id: str, reason: str, due_at: str | None = None) -> dict[str, Any]:
        if not reason or not reason.strip():
            raise ValueError("deferral reason is required")
        result = self._transition(review_id, reviewer_id, "DEFERRED", {"CLAIMED"}, note=reason, event_type="DEFERRED")
        with connect(self.db_path) as connection:
            connection.execute("UPDATE execution_review_requests SET due_at = ? WHERE review_id = ?", (due_at, review_id))
        return self.get(review_id) or result

    def events(self, review_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return [_dict(row) for row in connection.execute("SELECT * FROM execution_review_events WHERE review_id = ? ORDER BY created_at, event_id", (review_id,)).fetchall()]
