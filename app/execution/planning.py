from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.connectors.registry import ConnectorRegistry
from app.connectors.synthetic_erp import SyntheticERPConnector
from app.database import connect
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest, PolicyCheck
from app.execution.policies import PolicyEngine
from app.llm.base import ChatRequest, LLMProvider, LLMProviderError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlanningModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PlanningContext(PlanningModel):
    investigation_id: str
    invoice_id: str
    summary: str | None = None
    recommendation: str | None = None
    confidence: str | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    approval: dict[str, Any]
    available_actions: list[ActionType]
    connector_name: str


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ExecutionPlanDraft(PlanningModel):
    action_type: ActionType
    target_record_id: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(min_length=1)
    evidence_references: list[str] = Field(default_factory=list)
    confidence: Literal["low", "medium", "high"]
    risk_level: RiskLevel
    requires_human_review: bool = True
    missing_information: list[str] = Field(default_factory=list)


class ExecutionPlan(PlanningModel):
    plan_id: str
    investigation_id: str
    approval_id: str
    resolution_id: str
    action_type: ActionType
    target_record_id: str
    connector_name: str
    payload: dict[str, Any]
    rationale: str
    evidence_references: list[str]
    confidence: Literal["low", "medium", "high"]
    risk_level: RiskLevel
    requires_human_review: bool
    missing_information: list[str]
    planner_model: str
    planner_call_id: str | None = None
    plan_version: int = 1
    created_at: str


class PlanValidationResult(PlanningModel):
    valid: bool
    code: str
    message: str
    checks: list[PolicyCheck] = Field(default_factory=list)


class WorkflowRoute(PlanningModel):
    route: Literal["REVIEW_QUEUE", "AUTONOMOUS", "BLOCKED"]
    reason: str
    execution_id: str | None = None
    review_id: str | None = None


class ExecutionPlanner:
    def __init__(self, provider: LLMProvider, *, max_tokens: int | None = None, model_name: str = "configured-provider") -> None:
        self.provider = provider
        self.max_tokens = max_tokens or settings.execution_plan_max_tokens
        self.model_name = model_name

    def plan(self, context: PlanningContext) -> ExecutionPlan:
        system = ("You are VERITY's execution planner. Return only valid JSON matching the requested schema. "
                  "Select exactly one allowlisted action using only supplied evidence. Never invent identifiers, "
                  "never generate SQL, never call connectors, and set requires_human_review=true when uncertain.")
        user = json.dumps({"context": context.model_dump(mode="json"), "schema": ExecutionPlanDraft.model_json_schema()}, separators=(",", ":"))
        response = self.provider.complete(ChatRequest(messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=self.max_tokens, temperature=0))
        content = response.message.content or ""
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            stripped = content.strip()
            if stripped.startswith("```") and stripped.endswith("```"):
                stripped = stripped[3:-3].strip()
                if stripped.startswith("json"):
                    stripped = stripped[4:].lstrip()
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    raise LLMProviderError(f"Execution planner returned invalid JSON: {exc}") from exc
            else:
                raise LLMProviderError(f"Execution planner returned invalid JSON: {exc}") from exc
        draft = ExecutionPlanDraft.model_validate(parsed)
        return ExecutionPlan(plan_id=str(uuid4()), investigation_id=context.investigation_id, approval_id=str(context.approval["approval_id"]), resolution_id=str(context.approval["resolution_id"]), action_type=draft.action_type, target_record_id=draft.target_record_id, connector_name=context.connector_name, payload=draft.payload, rationale=draft.rationale, evidence_references=draft.evidence_references, confidence=draft.confidence, risk_level=draft.risk_level, requires_human_review=draft.requires_human_review, missing_information=draft.missing_information, planner_model=self.model_name, planner_call_id=response.provider_request_id, created_at=_now())


class ExecutionPlanValidator:
    def __init__(self, db_path: Path, *, registry: ConnectorRegistry | None = None, policy_engine: PolicyEngine | None = None) -> None:
        self.db_path = db_path
        self.registry = registry or ConnectorRegistry()
        if "synthetic_erp" not in self.registry.list():
            self.registry.register(SyntheticERPConnector(db_path))
        self.policy_engine = policy_engine or PolicyEngine(db_path)

    def validate(self, plan: ExecutionPlan) -> PlanValidationResult:
        checks: list[PolicyCheck] = []
        with connect(self.db_path) as connection:
            approval = connection.execute("SELECT a.status AS approval_status, a.decided_by, a.investigation_id, r.status AS resolution_status, r.action_type, r.target_record_id FROM approval_requests a JOIN resolution_records r ON r.approval_id = a.approval_id WHERE a.approval_id = ? AND r.resolution_id = ?", (plan.approval_id, plan.resolution_id)).fetchone()
            checks.append(PolicyCheck(code="APPROVAL_LINK", passed=approval is not None, message="Approval and resolution are linked." if approval else "Approval or resolution not found."))
            if approval:
                checks.append(PolicyCheck(code="APPROVAL_STATUS", passed=approval["approval_status"] == "APPROVED" and approval["resolution_status"] == "APPROVED", message="Approval and resolution are approved." if approval["approval_status"] == "APPROVED" and approval["resolution_status"] == "APPROVED" else "Approval and resolution must be approved."))
                matches = approval["investigation_id"] == plan.investigation_id and approval["action_type"] == plan.action_type.value and approval["target_record_id"] in {None, plan.target_record_id}
                checks.append(PolicyCheck(code="APPROVED_PLAN_MATCH", passed=matches, message="Plan matches approved resolution." if matches else "Plan does not match approved resolution."))
            evidence_ids = {row[0] for row in connection.execute("SELECT evidence_id FROM evidence_references WHERE investigation_id = ?", (plan.investigation_id,)).fetchall()}
            evidence_ok = all(item in evidence_ids for item in plan.evidence_references)
            checks.append(PolicyCheck(code="EVIDENCE_REFERENCES", passed=evidence_ok, message="All plan evidence references exist." if evidence_ok else "Plan contains an unknown evidence reference."))
            invoice_exists = connection.execute("SELECT 1 FROM invoices WHERE invoice_id = ?", (plan.target_record_id,)).fetchone() is not None
            checks.append(PolicyCheck(code="TARGET_INVOICE", passed=invoice_exists, message="Target invoice exists." if invoice_exists else "Target invoice does not exist."))
        try:
            connector = self.registry.get(plan.connector_name)
            health = connector.health_check()
            capable = plan.action_type in health.capabilities
            checks.append(PolicyCheck(code="CONNECTOR_CAPABILITY", passed=health.status.value == "HEALTHY" and capable, message="Connector is healthy and supports the action." if health.status.value == "HEALTHY" and capable else "Connector is unavailable or does not support the action."))
        except ValueError as exc:
            checks.append(PolicyCheck(code="CONNECTOR", passed=False, message=str(exc)))
        payload_allowed = {
            ActionType.PLACE_INVOICE_ON_HOLD: {"reason"},
            ActionType.CREATE_EXCEPTION_CASE: {"title", "description", "severity"},
            ActionType.ADD_REVIEW_NOTE: {"note"},
            ActionType.REQUEST_VENDOR_REVIEW: {"reason"},
        }[plan.action_type]
        payload_valid = not (set(plan.payload) - payload_allowed) and all(isinstance(value, str) and value.strip() for value in plan.payload.values())
        checks.append(PolicyCheck(code="PAYLOAD_SCHEMA", passed=payload_valid, message="Action payload is constrained." if payload_valid else "Action payload contains unsupported or invalid fields."))
        missing_ok = not plan.missing_information
        checks.append(PolicyCheck(code="MISSING_INFORMATION", passed=missing_ok, message="Plan has no missing information." if missing_ok else "Plan identifies missing information."))
        # Reuse the authoritative Phase 7A policy engine, in safe dry-run mode.
        if approval:
            decision = self.policy_engine.evaluate(ExecutionRequest(resolution_id=plan.resolution_id, approval_id=plan.approval_id, investigation_id=plan.investigation_id, action_type=plan.action_type, target_record_id=plan.target_record_id, connector_name=plan.connector_name, mode=ExecutionMode.DRY_RUN, requested_by="execution-planner", request_payload=plan.payload))
            checks.extend(decision.checks)
        failed = next((check for check in checks if not check.passed), None)
        return PlanValidationResult(valid=failed is None, code="VALID" if failed is None else failed.code, message="Execution plan passed deterministic validation." if failed is None else failed.message, checks=checks)
