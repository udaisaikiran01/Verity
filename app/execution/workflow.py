from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import settings
from app.connectors.registry import ConnectorRegistry
from app.data.investigations import InvestigationRepository
from app.execution.idempotency import build_idempotency_key
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest
from app.execution.plan_repository import ExecutionPlanRepository
from app.execution.planning import ExecutionPlan, ExecutionPlanValidator, ExecutionPlanner, PlanningContext, PlanValidationResult, WorkflowRoute
from app.execution.repository import ExecutionRepository
from app.execution.service import ExecutionService
from app.llm.base import LLMProvider
from app.review.repository import ReviewQueueRepository


class ExecutionWorkflowService:
    def __init__(self, db_path: Path, provider: LLMProvider, *, registry: ConnectorRegistry | None = None) -> None:
        self.db_path = db_path
        self.investigations = InvestigationRepository(db_path)
        self.planner = ExecutionPlanner(provider)
        self.plans = ExecutionPlanRepository(db_path)
        self.reviews = ReviewQueueRepository(db_path)
        self.executions = ExecutionRepository(db_path)
        self.registry = registry or ConnectorRegistry()
        self.validator = ExecutionPlanValidator(db_path, registry=self.registry)
        self.execution_service = ExecutionService(db_path, registry=self.registry)

    def _context(self, investigation_id: str) -> PlanningContext:
        investigation = self.investigations.get(investigation_id)
        if investigation is None:
            raise ValueError(f"Investigation not found: {investigation_id}")
        approval = self.investigations.get_approval_for_investigation(investigation_id)
        if approval is None:
            raise ValueError("Investigation has no approval or resolution")
        return PlanningContext(investigation_id=investigation_id, invoice_id=investigation["invoice_id"], summary=investigation["summary"], recommendation=investigation["recommendation"], confidence=investigation["confidence"], findings=[dict(row) for row in self.investigations.list_findings(investigation_id)], evidence=[dict(row) for row in self.investigations.list_evidence(investigation_id)], approval=approval, available_actions=list(ActionType), connector_name=settings.execution_connector)

    def create_plan(self, investigation_id: str) -> dict[str, Any]:
        context = self._context(investigation_id)
        plan = self.planner.plan(context)
        stored = self.plans.create(plan)
        validation = self.validator.validate(plan)
        self.plans.update_validation(plan.plan_id, validation)
        route = self.route(plan.plan_id, validation=validation)
        return {"plan": self.plans.get(plan.plan_id), "validation": validation.model_dump(mode="json"), "route": route.model_dump(mode="json")}

    def route(self, plan_id: str, *, validation: PlanValidationResult | None = None) -> WorkflowRoute:
        row = self.plans.get(plan_id)
        if row is None:
            raise ValueError(f"Execution plan not found: {plan_id}")
        validation = validation or PlanValidationResult(valid=row["validation_status"] == "VALID", code=row["validation_code"] or "UNKNOWN", message=row["validation_message"] or "Plan has not been validated")
        if not validation.valid:
            return WorkflowRoute(route="BLOCKED", reason=validation.message)
        autonomous = settings.autonomous_execution_enabled and not settings.execution_review_required and row["confidence"] == settings.autonomous_min_confidence and row["risk_level"] in {"LOW", "MEDIUM"} and row["action_type"] in settings.autonomous_allowed_actions and not row["missing_information"]
        mode = ExecutionMode(settings.execution_mode)
        request = ExecutionRequest(resolution_id=row["resolution_id"], approval_id=row["approval_id"], investigation_id=row["investigation_id"], action_type=row["action_type"], target_record_id=row["target_record_id"], connector_name=row["connector_name"], mode=mode, requested_by="verity-workflow", request_payload=row["payload"])
        key = build_idempotency_key(request.approval_id, request.action_type, request.target_record_id)
        existing = self.executions.get_by_idempotency_key(key)
        execution = existing or self.executions.create_request(request)
        if autonomous:
            result = self.execution_service.execute(execution["execution_id"])
            return WorkflowRoute(route="AUTONOMOUS", reason="Plan met the explicit autonomous-execution configuration.", execution_id=execution["execution_id"])
        existing_reviews = self.reviews.list(status=None, limit=500)
        current = next((item for item in existing_reviews if item["plan_id"] == plan_id and item["status"] not in {"APPROVED", "REJECTED", "CANCELLED", "EXPIRED"}), None)
        review = current or self.reviews.enqueue(plan_id, execution_id=execution["execution_id"], priority="HIGH" if row["risk_level"] in {"HIGH", "CRITICAL"} else "NORMAL")
        return WorkflowRoute(route="REVIEW_QUEUE", reason="Human review is required by the safe Phase 7C default.", execution_id=execution["execution_id"], review_id=review["review_id"])

    def claim_review(self, review_id: str, reviewer_id: str) -> dict[str, Any]:
        return self.reviews.claim(review_id, reviewer_id)

    def approve_review(self, review_id: str, reviewer_id: str, note: str | None = None) -> dict[str, Any]:
        review = self.reviews.approve(review_id, reviewer_id, note)
        if not review.get("execution_id"):
            raise ValueError("Review has no execution request")
        result = self.execution_service.execute(review["execution_id"])
        return {"review": self.reviews.get(review_id), "execution": result}

    def reject_review(self, review_id: str, reviewer_id: str, note: str) -> dict[str, Any]:
        return self.reviews.reject(review_id, reviewer_id, note)

    def defer_review(self, review_id: str, reviewer_id: str, reason: str, due_at: str | None = None) -> dict[str, Any]:
        return self.reviews.defer(review_id, reviewer_id, reason, due_at)
