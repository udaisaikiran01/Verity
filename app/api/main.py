from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query

from app.agent.orchestrator import ProcurementInvestigationAgent
from app.config import settings
from app.data.investigations import InvestigationRepository
from app.data.repositories import ProcurementRepository
from app.database import initialize_database
from app.llm.base import LLMProviderError
from app.llm.groq_provider import GroqProvider
from app.api.schemas import (
    DashboardResponse,
    ApprovalDecisionRequest,
    ApprovalRecord,
    HealthResponse,
    InvestigationCreateRequest,
    InvestigationDetail,
    InvestigationListItem,
    InvestigationRunResponse,
    InvoiceSummary,
    ReviewApproveRequest,
    ReviewClaimRequest,
    ReviewDeferRequest,
    ReviewRejectRequest,
)
from app.execution.plan_repository import ExecutionPlanRepository
from app.execution.workflow import ExecutionWorkflowService
from app.review.repository import ReviewQueueRepository


def _row_dict(row: Any) -> dict[str, Any]:
    return dict(row)


def _parse_json_field(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def create_app(db_path: Path | None = None, provider: Any | None = None) -> FastAPI:
    resolved_db_path = db_path or settings.db_path
    initialize_database(resolved_db_path)
    llm_provider = provider or GroqProvider()
    agent = ProcurementInvestigationAgent(
        resolved_db_path,
        llm_provider,
        max_iterations=settings.llm_max_iterations,
        max_tokens=settings.llm_max_tokens,
        temperature=settings.llm_temperature,
    )
    procurement_repository = ProcurementRepository(resolved_db_path)
    investigation_repository = InvestigationRepository(resolved_db_path)
    workflow_service = ExecutionWorkflowService(resolved_db_path, llm_provider)
    plan_repository = ExecutionPlanRepository(resolved_db_path)
    review_repository = ReviewQueueRepository(resolved_db_path)

    app = FastAPI(title="VERITY Procurement Investigation API", version="0.1.0")
    app.state.db_path = resolved_db_path

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="verity-api")

    @app.get("/dashboard", response_model=DashboardResponse)
    def dashboard() -> DashboardResponse:
        return DashboardResponse(**investigation_repository.dashboard_counts())

    @app.get("/invoices", response_model=list[InvoiceSummary])
    def invoices(limit: int = Query(default=100, ge=1, le=500)) -> list[InvoiceSummary]:
        from app.database import connect

        with connect(resolved_db_path) as connection:
            rows = connection.execute(
                "SELECT invoice_id, invoice_number, vendor_id, po_id, invoice_date, currency, total_amount, status, scenario_label, expected_outcome FROM invoices ORDER BY invoice_date DESC, invoice_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [InvoiceSummary(**_row_dict(row)) for row in rows]

    @app.post("/investigations", response_model=InvestigationRunResponse, status_code=201)
    def create_investigation(request: InvestigationCreateRequest) -> InvestigationRunResponse:
        try:
            result = agent.investigate(request.invoice_id, request.request_text)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except LLMProviderError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except Exception as error:
            raise HTTPException(status_code=500, detail=f"Investigation failed: {error}") from error
        return InvestigationRunResponse(result=result.model_dump(mode="json"))

    @app.get("/investigations", response_model=list[InvestigationListItem])
    def investigations(limit: int = Query(default=100, ge=1, le=500)) -> list[InvestigationListItem]:
        return [InvestigationListItem(**_row_dict(row)) for row in investigation_repository.list_investigations(limit)]

    @app.get("/investigations/{investigation_id}", response_model=InvestigationDetail)
    def investigation_detail(investigation_id: str) -> InvestigationDetail:
        investigation = investigation_repository.get(investigation_id)
        if investigation is None:
            raise HTTPException(status_code=404, detail=f"Investigation not found: {investigation_id}")
        findings = [_row_dict(row) for row in investigation_repository.list_findings(investigation_id)]
        evidence = [_row_dict(row) for row in investigation_repository.list_evidence(investigation_id)]
        audits = []
        for row in investigation_repository.list_audit_events(investigation_id):
            item = _row_dict(row)
            item["input_summary"] = _parse_json_field(item["input_summary"])
            item["output_summary"] = _parse_json_field(item["output_summary"])
            audits.append(item)
        return InvestigationDetail(investigation=InvestigationListItem(**_row_dict(investigation)), findings=findings, evidence=evidence, audit_events=audits, approval=investigation_repository.get_approval_for_investigation(investigation_id))

    @app.get("/approvals", response_model=list[ApprovalRecord])
    def approvals(status: str | None = Query(default=None)) -> list[ApprovalRecord]:
        try:
            return [ApprovalRecord(**item) for item in investigation_repository.list_approvals(status=status)]
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/approvals/{approval_id}", response_model=ApprovalRecord)
    def approval_detail(approval_id: str) -> ApprovalRecord:
        approval = investigation_repository.get_approval(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail=f"Approval not found: {approval_id}")
        return ApprovalRecord(**approval)

    @app.post("/approvals/{approval_id}/decision", response_model=ApprovalRecord)
    def approval_decision(approval_id: str, request: ApprovalDecisionRequest) -> ApprovalRecord:
        try:
            return ApprovalRecord(**investigation_repository.decide_approval(approval_id, request.decision, request.decided_by, request.decision_note))
        except ValueError as error:
            message = str(error)
            status_code = 409 if "already" in message else 404 if "not found" in message else 400
            raise HTTPException(status_code=status_code, detail=message) from error

    @app.post("/investigations/{investigation_id}/execution-plan", status_code=201)
    def create_execution_plan(investigation_id: str) -> dict[str, Any]:
        try:
            return workflow_service.create_plan(investigation_id)
        except LLMProviderError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/execution-plans/{plan_id}")
    def execution_plan(plan_id: str) -> dict[str, Any]:
        plan = plan_repository.get(plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail=f"Execution plan not found: {plan_id}")
        return plan

    @app.get("/execution-review-queue")
    def execution_review_queue(status: str | None = Query(default=None), queue_name: str | None = Query(default=None), limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
        try:
            return review_repository.list(status=status, queue_name=queue_name, limit=limit)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/execution-review-queue/{review_id}")
    def execution_review_detail(review_id: str) -> dict[str, Any]:
        review = review_repository.get(review_id)
        if review is None:
            raise HTTPException(status_code=404, detail=f"Review request not found: {review_id}")
        return {"review": review, "events": review_repository.events(review_id)}

    @app.post("/execution-review-queue/{review_id}/claim")
    def claim_execution_review(review_id: str, request: ReviewClaimRequest) -> dict[str, Any]:
        try:
            return workflow_service.claim_review(review_id, request.reviewer_id)
        except ValueError as error:
            raise HTTPException(status_code=409 if "already" in str(error) or "assigned" in str(error) else 400, detail=str(error)) from error

    @app.post("/execution-review-queue/{review_id}/approve")
    def approve_execution_review(review_id: str, request: ReviewApproveRequest) -> dict[str, Any]:
        try:
            return workflow_service.approve_review(review_id, request.reviewer_id, request.note)
        except ValueError as error:
            raise HTTPException(status_code=409 if "already" in str(error) or "assigned" in str(error) else 400, detail=str(error)) from error

    @app.post("/execution-review-queue/{review_id}/reject")
    def reject_execution_review(review_id: str, request: ReviewRejectRequest) -> dict[str, Any]:
        try:
            return workflow_service.reject_review(review_id, request.reviewer_id, request.note)
        except ValueError as error:
            raise HTTPException(status_code=409 if "already" in str(error) or "assigned" in str(error) else 400, detail=str(error)) from error

    @app.post("/execution-review-queue/{review_id}/defer")
    def defer_execution_review(review_id: str, request: ReviewDeferRequest) -> dict[str, Any]:
        try:
            return workflow_service.defer_review(review_id, request.reviewer_id, request.reason, request.due_at)
        except ValueError as error:
            raise HTTPException(status_code=409 if "already" in str(error) or "assigned" in str(error) else 400, detail=str(error)) from error

    return app


app = create_app()
