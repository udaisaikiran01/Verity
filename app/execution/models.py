from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExecutionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ActionType(StrEnum):
    PLACE_INVOICE_ON_HOLD = "PLACE_INVOICE_ON_HOLD"
    CREATE_EXCEPTION_CASE = "CREATE_EXCEPTION_CASE"
    ADD_REVIEW_NOTE = "ADD_REVIEW_NOTE"
    REQUEST_VENDOR_REVIEW = "REQUEST_VENDOR_REVIEW"


class ExecutionMode(StrEnum):
    DRY_RUN = "DRY_RUN"
    LIVE = "LIVE"


class ExecutionStatus(StrEnum):
    PREVIEWED = "PREVIEWED"
    READY = "READY"
    EXECUTING = "EXECUTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_FINAL = "FAILED_FINAL"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    BLOCKED = "BLOCKED"


class ExecutionRequest(ExecutionModel):
    resolution_id: str = Field(min_length=1)
    approval_id: str = Field(min_length=1)
    investigation_id: str = Field(min_length=1)
    action_type: ActionType
    target_record_id: str = Field(min_length=1)
    connector_name: str = Field(default="synthetic_erp", min_length=1, max_length=80)
    mode: ExecutionMode = ExecutionMode.DRY_RUN
    requested_by: str = Field(min_length=1, max_length=120)
    idempotency_key: str | None = None
    request_payload: dict[str, Any] = Field(default_factory=dict)


class PolicyCheck(ExecutionModel):
    code: str
    passed: bool
    message: str


class PolicyDecision(ExecutionModel):
    allowed: bool
    code: str
    message: str
    checks: list[PolicyCheck] = Field(default_factory=list)


class ExecutionPreview(ExecutionModel):
    execution_id: str | None = None
    idempotency_key: str
    mode: ExecutionMode
    connector_name: str
    action_type: ActionType
    target_record_id: str
    allowed: bool
    policy: PolicyDecision
    expected_state_change: str
    request_payload: dict[str, Any] = Field(default_factory=dict)


class ExecutionAttempt(ExecutionModel):
    attempt_id: str
    execution_id: str
    attempt_number: int = Field(ge=1)
    connector_name: str
    operation: str
    request_payload: dict[str, Any] = Field(default_factory=dict)
    response_payload: dict[str, Any] | None = None
    external_reference: str | None = None
    success: bool
    retryable: bool = False
    error_code: str | None = None
    error_message: str | None = None
    started_at: str
    completed_at: str | None = None


class ExecutionVerification(ExecutionModel):
    verification_id: str
    execution_id: str
    record_type: str
    record_id: str
    expected_state: dict[str, Any]
    observed_state: dict[str, Any]
    verified: bool
    verification_message: str
    created_at: str
