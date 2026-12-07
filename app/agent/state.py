from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.llm.base import LLMUsage


class InvestigationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    investigation_id: str
    invoice_id: str
    request_text: str
    status: Literal["RUNNING", "COMPLETED", "INCOMPLETE", "FAILED"]
    summary: str | None = None
    recommendation: str | None = None
    confidence: Literal["high", "medium", "low"] | None = None
    llm_call_count: int = Field(default=0, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    created_at: str
    completed_at: str | None = None


class InvestigationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: InvestigationState
    findings_count: int = Field(default=0, ge=0)
    evidence_count: int = Field(default=0, ge=0)
    audit_event_count: int = Field(default=0, ge=0)
    usage: LLMUsage = Field(default_factory=LLMUsage)
    tool_call_count: int = Field(default=0, ge=0)
    final_content: str | None = None
    approval_id: str | None = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
