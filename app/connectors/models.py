from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.execution.models import ActionType


class ConnectorModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConnectorHealthStatus(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"


class ConnectorHealth(ConnectorModel):
    connector_name: str
    status: ConnectorHealthStatus
    checked_at: str
    message: str
    capabilities: list[ActionType] = Field(default_factory=list)


class ConnectorErrorCode(StrEnum):
    CONNECTOR_UNAVAILABLE = "CONNECTOR_UNAVAILABLE"
    UNSUPPORTED_ACTION = "UNSUPPORTED_ACTION"
    INVALID_TARGET = "INVALID_TARGET"
    INVALID_PAYLOAD = "INVALID_PAYLOAD"
    DUPLICATE_OPERATION = "DUPLICATE_OPERATION"
    TRANSIENT_FAILURE = "TRANSIENT_FAILURE"
    PERMANENT_FAILURE = "PERMANENT_FAILURE"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ConnectorCommand(ConnectorModel):
    execution_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    action_type: ActionType
    target_record_id: str = Field(min_length=1)
    requested_by: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)


class ConnectorResult(ConnectorModel):
    connector_name: str
    execution_id: str
    idempotency_key: str
    success: bool
    external_reference: str | None = None
    operation: str
    response_payload: dict[str, Any] = Field(default_factory=dict)
    retryable: bool = False
    error_code: ConnectorErrorCode | None = None
    error_message: str | None = None
    started_at: str
    completed_at: str


class VerificationRequest(ConnectorModel):
    execution_id: str
    external_reference: str
    action_type: ActionType
    target_record_id: str
    expected_state: dict[str, Any] = Field(default_factory=dict)


class VerificationResult(ConnectorModel):
    verified: bool
    record_type: str
    record_id: str
    expected_state: dict[str, Any]
    observed_state: dict[str, Any]
    message: str


class ConnectorException(Exception):
    def __init__(self, code: ConnectorErrorCode, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
