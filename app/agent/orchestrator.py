from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agent.harness import HarnessResult, ToolCallingHarness, ToolExecutionTrace
from app.agent.state import InvestigationResult, InvestigationState
from app.data.investigations import InvestigationRepository, utc_now
from app.data.repositories import ProcurementRepository
from app.llm.base import LLMProvider, LLMProviderError
from app.tools.registry import procurement_tool_definitions


SYSTEM_PROMPT = (
    "You are VERITY, a procurement exception investigation agent. "
    "Use only registered read-only tools and only evidence returned by those tools. "
    "Select the minimum tools needed to verify the request. "
    "Do not invent records, calculations, statuses, or approvals. "
    "When evidence is sufficient, stop and provide a concise evidence-backed conclusion, "
    "recommendation, uncertainty, and whether human review is required."
)


class ProcurementInvestigationAgent:
    """Run one bounded procurement investigation and persist its lifecycle."""

    def __init__(
        self,
        db_path: Path,
        provider: LLMProvider,
        *,
        max_iterations: int = 5,
        max_tokens: int | None = None,
        temperature: float = 0,
    ) -> None:
        self.db_path = db_path
        self.provider = provider
        self.max_iterations = max_iterations
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.procurement_repository = ProcurementRepository(db_path)
        self.investigation_repository = InvestigationRepository(db_path)

    def investigate(self, invoice_id: str, request_text: str | None = None) -> InvestigationResult:
        invoice = self.procurement_repository.get_invoice(invoice_id)
        if not invoice:
            raise ValueError(f"Invoice not found: {invoice_id}")
        request_text = request_text or f"Investigate procurement exceptions for invoice {invoice_id}."
        state = self.investigation_repository.create(invoice_id, request_text)
        self.investigation_repository.add_audit_event(state.investigation_id, "investigation_started", input_summary={"invoice_id": invoice_id, "request": request_text})
        trace: list[ToolExecutionTrace] = []

        def persist_trace(event: ToolExecutionTrace) -> None:
            trace.append(event)
            self.investigation_repository.add_audit_event(
                state.investigation_id,
                "tool_call",
                tool_name=event.tool_name,
                input_summary=event.arguments,
                output_summary=event.result,
                success=event.success,
                error_message=event.error,
            )
            self._persist_result_findings(state.investigation_id, event.result)

        context = {
            "invoice_id": invoice["invoice_id"],
            "invoice_number": invoice["invoice_number"],
            "vendor_id": invoice["vendor_id"],
            "po_id": invoice["po_id"],
            "invoice_status": invoice["status"],
            "currency": invoice["currency"],
            "total_amount": invoice["total_amount"],
            "scenario_label": invoice["scenario_label"],
        }
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"request": request_text, "invoice_context": context}, separators=(",", ":"))},
        ]
        harness = ToolCallingHarness(
            self.provider,
            procurement_tool_definitions(self.db_path),
            max_iterations=self.max_iterations,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
        )
        try:
            harness_result = harness.run(messages, on_trace=persist_trace)
        except LLMProviderError as error:
            self.investigation_repository.add_audit_event(state.investigation_id, "provider_error", success=False, error_message=str(error))
            self.investigation_repository.update(state.investigation_id, status="FAILED", summary=str(error), completed_at=utc_now())
            raise
        except Exception as error:
            self.investigation_repository.add_audit_event(state.investigation_id, "agent_error", success=False, error_message=f"{type(error).__name__}: {error}")
            self.investigation_repository.update(state.investigation_id, status="FAILED", summary=f"Agent failed: {error}", completed_at=utc_now())
            raise

        status = "COMPLETED" if harness_result.status == "completed" else "INCOMPLETE"
        summary = harness_result.final_content or "Investigation reached its configured iteration limit without a final conclusion."
        self.investigation_repository.add_audit_event(state.investigation_id, "investigation_completed", output_summary={"status": status, "summary": summary})
        self.investigation_repository.update(
            state.investigation_id,
            status=status,
            summary=summary,
            recommendation=summary,
            confidence="medium" if status == "COMPLETED" else "low",
            llm_call_count=harness_result.iterations,
            input_tokens=harness_result.usage.prompt_tokens,
            output_tokens=harness_result.usage.completion_tokens,
            completed_at=utc_now(),
        )
        final_row = self.investigation_repository.get(state.investigation_id)
        persisted_state = InvestigationState.model_validate(dict(final_row)) if final_row else state
        counts = self.investigation_repository.counts(state.investigation_id)
        approval = self.investigation_repository.ensure_review_request(state.investigation_id)
        return InvestigationResult(
            state=persisted_state,
            findings_count=counts["findings"],
            evidence_count=counts["evidence"],
            audit_event_count=counts["audit_events"],
            usage=harness_result.usage,
            tool_call_count=len(trace),
            final_content=harness_result.final_content,
            approval_id=approval["approval_id"] if approval else None,
            trace=[event.model_dump(mode="json") for event in trace],
        )

    def _persist_result_findings(self, investigation_id: str, result: Any) -> None:
        if result is None:
            return
        payload = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        if not isinstance(payload, dict):
            return
        for finding in payload.get("discrepancies", []) + payload.get("inconsistencies", []):
            self.investigation_repository.add_finding(
                investigation_id,
                finding.get("category", "unknown"),
                finding.get("severity", "medium"),
                finding.get("description", "Unspecified finding"),
                "verified" if finding.get("evidence") else "potential",
            )
            for evidence in finding.get("evidence", []):
                self.investigation_repository.add_evidence(
                    investigation_id,
                    evidence.get("record_type", "unknown"),
                    evidence.get("record_id", "unknown"),
                    evidence.get("field_name"),
                    json.dumps(evidence.get("value"), default=str),
                )
        for evidence in payload.get("evidence", []):
            self.investigation_repository.add_evidence(
                investigation_id,
                evidence.get("record_type", "unknown"),
                evidence.get("record_id", "unknown"),
                evidence.get("field_name"),
                json.dumps(evidence.get("value"), default=str),
            )
