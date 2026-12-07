from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(APIModel):
    status: Literal["ok"]
    service: str


class InvestigationCreateRequest(APIModel):
    invoice_id: str = Field(min_length=1)
    request_text: str | None = Field(default=None, max_length=2000)


class InvoiceSummary(APIModel):
    invoice_id: str
    invoice_number: str
    vendor_id: str | None = None
    po_id: str | None = None
    invoice_date: str
    currency: str
    total_amount: str
    status: str
    scenario_label: str
    expected_outcome: str


class DashboardResponse(APIModel):
    total_invoices: int
    exceptions_detected: int
    resolved_investigations: int
    pending_human_approvals: int


class InvestigationListItem(APIModel):
    investigation_id: str
    invoice_id: str
    request_text: str
    status: str
    summary: str | None = None
    recommendation: str | None = None
    confidence: str | None = None
    llm_call_count: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    created_at: str
    completed_at: str | None = None


class InvestigationDetail(APIModel):
    investigation: InvestigationListItem
    findings: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    audit_events: list[dict[str, Any]]
    approval: dict[str, Any] | None = None


class InvestigationRunResponse(APIModel):
    result: dict[str, Any]


class ApprovalDecisionRequest(APIModel):
    decision: Literal["APPROVE", "REJECT"]
    decided_by: str = Field(min_length=1, max_length=120)
    decision_note: str | None = Field(default=None, max_length=2000)


class ApprovalRecord(APIModel):
    approval_id: str
    investigation_id: str
    status: Literal["PENDING", "APPROVED", "REJECTED"]
    requested_action: str
    rationale: str
    requested_at: str
    decided_at: str | None = None
    decided_by: str | None = None
    decision_note: str | None = None
    resolution_id: str
    resolution_type: str
    action_type: str
    target_record_id: str | None = None
    resolution_status: Literal["PROPOSED", "APPROVED", "REJECTED"]
    action_description: str
    resolution_created_at: str
    resolution_decided_at: str | None = None


class ReviewClaimRequest(APIModel):
    reviewer_id: str = Field(min_length=1, max_length=120)


class ReviewApproveRequest(APIModel):
    reviewer_id: str = Field(min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=2000)


class ReviewRejectRequest(APIModel):
    reviewer_id: str = Field(min_length=1, max_length=120)
    note: str = Field(min_length=1, max_length=2000)


class ReviewDeferRequest(APIModel):
    reviewer_id: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=2000)
    due_at: str | None = None
