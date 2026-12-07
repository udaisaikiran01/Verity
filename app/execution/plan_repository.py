from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.database import connect
from app.execution.planning import ExecutionPlan, PlanValidationResult


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _decode(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    for field in ("payload", "evidence_references", "missing_information"):
        result[field] = json.loads(result[field])
    result["requires_human_review"] = bool(result["requires_human_review"])
    return result


class ExecutionPlanRepository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def create(self, plan: ExecutionPlan) -> dict[str, Any]:
        with connect(self.db_path) as connection:
            version = connection.execute("SELECT COALESCE(MAX(plan_version), 0) + 1 FROM execution_plans WHERE investigation_id = ?", (plan.investigation_id,)).fetchone()[0]
            connection.execute("INSERT INTO execution_plans (plan_id, investigation_id, approval_id, resolution_id, action_type, target_record_id, connector_name, payload, rationale, evidence_references, confidence, risk_level, requires_human_review, missing_information, planner_model, planner_call_id, plan_version, validation_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)", (plan.plan_id, plan.investigation_id, plan.approval_id, plan.resolution_id, plan.action_type.value, plan.target_record_id, plan.connector_name, _json(plan.payload), plan.rationale, _json(plan.evidence_references), plan.confidence, plan.risk_level.value, int(plan.requires_human_review), _json(plan.missing_information), plan.planner_model, plan.planner_call_id, version, plan.created_at))
            connection.execute("UPDATE execution_plans SET superseded_at = ? WHERE investigation_id = ? AND plan_id <> ? AND superseded_at IS NULL", (plan.created_at, plan.investigation_id, plan.plan_id))
        return self.get(plan.plan_id) or {}

    def get(self, plan_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _decode(connection.execute("SELECT * FROM execution_plans WHERE plan_id = ?", (plan_id,)).fetchone())

    def update_validation(self, plan_id: str, validation: PlanValidationResult) -> None:
        with connect(self.db_path) as connection:
            connection.execute("UPDATE execution_plans SET validation_status = ?, validation_code = ?, validation_message = ? WHERE plan_id = ?", ("VALID" if validation.valid else "INVALID", validation.code, validation.message, plan_id))

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return [_decode(row) for row in connection.execute("SELECT * FROM execution_plans ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]
