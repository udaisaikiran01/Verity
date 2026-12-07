from __future__ import annotations

from pathlib import Path
from typing import Any

from app.connectors.models import ConnectorCommand, ConnectorErrorCode, ConnectorHealthStatus, ConnectorResult, VerificationRequest
from app.connectors.registry import ConnectorRegistry
from app.connectors.synthetic_erp import SyntheticERPConnector
from app.data.investigations import InvestigationRepository
from app.execution.models import ActionType, ExecutionMode, ExecutionRequest, ExecutionStatus
from app.execution.policies import PolicyEngine
from app.execution.repository import ExecutionRepository


class ExecutionService:
    """Application service for approved execution intent; the LLM is never involved."""

    def __init__(self, db_path: Path, *, registry: ConnectorRegistry | None = None, policy_engine: PolicyEngine | None = None, live_execution_enabled: bool | None = None) -> None:
        self.db_path = db_path
        self.repository = ExecutionRepository(db_path)
        self.policy_engine = policy_engine or PolicyEngine(db_path, live_execution_enabled=live_execution_enabled)
        self.audit = InvestigationRepository(db_path)
        self.registry = registry or ConnectorRegistry()
        if "synthetic_erp" not in self.registry.list():
            self.registry.register(SyntheticERPConnector(db_path))

    def _audit(self, investigation_id: str, event_type: str, *, output: Any = None, success: bool = True, error: str | None = None) -> None:
        self.audit.add_audit_event(investigation_id, event_type, tool_name="execution_service", output_summary=output, success=success, error_message=error)

    @staticmethod
    def _request(row: dict[str, Any]) -> ExecutionRequest:
        return ExecutionRequest(resolution_id=row["resolution_id"], approval_id=row["approval_id"], investigation_id=row["investigation_id"], action_type=row["action_type"], target_record_id=row["target_record_id"], connector_name=row["connector_name"], mode=row["mode"], requested_by=row["requested_by"], idempotency_key=row["idempotency_key"], request_payload=row.get("request_payload") or {})

    @staticmethod
    def _expected_state(request: ExecutionRequest) -> dict[str, Any]:
        if request.action_type == ActionType.PLACE_INVOICE_ON_HOLD:
            return {"hold_status": "ON_HOLD"}
        if request.action_type == ActionType.CREATE_EXCEPTION_CASE:
            return {"status": "OPEN", "invoice_id": request.target_record_id}
        if request.action_type == ActionType.ADD_REVIEW_NOTE:
            return {"invoice_id": request.target_record_id}
        return {"status": "REQUESTED", "invoice_id": request.target_record_id}

    @staticmethod
    def _command(request: ExecutionRequest, execution_id: str) -> ConnectorCommand:
        return ConnectorCommand(execution_id=execution_id, idempotency_key=request.idempotency_key or "", action_type=request.action_type, target_record_id=request.target_record_id, requested_by=request.requested_by, payload=request.request_payload)

    def _record_result(self, execution_id: str, request: ExecutionRequest, result: ConnectorResult) -> None:
        self.repository.add_attempt(execution_id, connector_name=request.connector_name, operation=result.operation, request_payload=request.request_payload, response_payload=result.response_payload, external_reference=result.external_reference, success=result.success, retryable=result.retryable, error_code=result.error_code.value if result.error_code else None, error_message=result.error_message, started_at=result.started_at, completed_at=result.completed_at)

    def execute(self, execution_id: str) -> dict[str, Any]:
        row = self.repository.get_request(execution_id)
        if row is None:
            raise ValueError(f"Execution not found: {execution_id}")
        request = self._request(row)
        decision = self.policy_engine.evaluate(request, ignore_execution_id=execution_id)
        if not decision.allowed:
            self.repository.update_status(execution_id, ExecutionStatus.BLOCKED, error_code=decision.code, error_message=decision.message)
            self._audit(request.investigation_id, "execution_blocked", output=decision.model_dump(mode="json"), success=False, error=decision.message)
            return {"execution_id": execution_id, "status": ExecutionStatus.BLOCKED.value, "policy": decision.model_dump(mode="json")}

        connector = self.registry.get(request.connector_name)
        health = connector.health_check()
        self._audit(request.investigation_id, "connector_health_checked", output=health.model_dump(mode="json"), success=health.status == ConnectorHealthStatus.HEALTHY)
        if health.status != ConnectorHealthStatus.HEALTHY:
            result = ConnectorResult(connector_name=request.connector_name, execution_id=execution_id, idempotency_key=request.idempotency_key or "", success=False, operation=request.action_type.value, retryable=True, error_code=ConnectorErrorCode.CONNECTOR_UNAVAILABLE, error_message=health.message, started_at=health.checked_at, completed_at=health.checked_at)
            self._record_result(execution_id, request, result)
            self.repository.update_status(execution_id, ExecutionStatus.FAILED_RETRYABLE, error_code=result.error_code.value, error_message=result.error_message)
            self._audit(request.investigation_id, "connector_operation_failed", output=result.model_dump(mode="json"), success=False, error=result.error_message)
            return {"execution_id": execution_id, "status": ExecutionStatus.FAILED_RETRYABLE.value, "connector_result": result.model_dump(mode="json")}
        if request.action_type not in health.capabilities:
            message = f"Connector does not support action: {request.action_type.value}"
            self.repository.update_status(execution_id, ExecutionStatus.FAILED_FINAL, error_code=ConnectorErrorCode.UNSUPPORTED_ACTION.value, error_message=message)
            self._audit(request.investigation_id, "connector_operation_failed", output={"error_code": ConnectorErrorCode.UNSUPPORTED_ACTION.value}, success=False, error=message)
            return {"execution_id": execution_id, "status": ExecutionStatus.FAILED_FINAL.value, "error_code": ConnectorErrorCode.UNSUPPORTED_ACTION.value, "error_message": message}

        if request.mode == ExecutionMode.DRY_RUN:
            response = {"dry_run": True, "would_execute": request.action_type.value, "target_record_id": request.target_record_id}
            result = ConnectorResult(connector_name=request.connector_name, execution_id=execution_id, idempotency_key=request.idempotency_key or "", success=True, operation="preview", response_payload=response, started_at=health.checked_at, completed_at=health.checked_at)
            self._record_result(execution_id, request, result)
            expected = {"source_record_unchanged": True}
            self.repository.add_verification(execution_id, record_type="procurement_source", record_id=request.target_record_id, expected_state=expected, observed_state=expected, verified=True, verification_message="Dry-run performed no connector mutation.")
            self._audit(request.investigation_id, "execution_previewed", output=response)
            return {"execution_id": execution_id, "status": ExecutionStatus.PREVIEWED.value, "connector_result": result.model_dump(mode="json")}

        self.repository.update_status(execution_id, ExecutionStatus.EXECUTING)
        self._audit(request.investigation_id, "execution_started", output={"action_type": request.action_type.value, "target_record_id": request.target_record_id})
        try:
            result = connector.execute(self._command(request, execution_id))
            self._record_result(execution_id, request, result)
            if not result.success:
                status = ExecutionStatus.FAILED_RETRYABLE if result.retryable else ExecutionStatus.FAILED_FINAL
                self.repository.update_status(execution_id, status, error_code=result.error_code.value if result.error_code else None, error_message=result.error_message)
                self._audit(request.investigation_id, "connector_operation_failed", output=result.model_dump(mode="json"), success=False, error=result.error_message)
                return {"execution_id": execution_id, "status": status.value, "connector_result": result.model_dump(mode="json")}
            self.repository.update_status(execution_id, ExecutionStatus.SUCCEEDED)
            self.repository.update_status(execution_id, ExecutionStatus.VERIFYING)
            verification = connector.verify(VerificationRequest(execution_id=execution_id, external_reference=result.external_reference or "", action_type=request.action_type, target_record_id=request.target_record_id, expected_state=self._expected_state(request)))
            self.repository.add_verification(execution_id, record_type=verification.record_type, record_id=verification.record_id, expected_state=verification.expected_state, observed_state=verification.observed_state, verified=verification.verified, verification_message=verification.message)
            final_status = ExecutionStatus.COMPLETED if verification.verified else ExecutionStatus.VERIFICATION_FAILED
            self.repository.update_status(execution_id, final_status, error_code=None if verification.verified else ConnectorErrorCode.VERIFICATION_FAILED.value, error_message=None if verification.verified else verification.message)
            self._audit(request.investigation_id, "execution_verification_succeeded" if verification.verified else "execution_verification_failed", output=verification.model_dump(mode="json"), success=verification.verified, error=None if verification.verified else verification.message)
            return {"execution_id": execution_id, "status": final_status.value, "connector_result": result.model_dump(mode="json"), "verification": verification.model_dump(mode="json")}
        except Exception as exc:
            message = str(exc)
            self.repository.add_attempt(execution_id, connector_name=request.connector_name, operation=request.action_type.value, request_payload=request.request_payload, success=False, retryable=False, error_code=ConnectorErrorCode.INTERNAL_ERROR.value, error_message=message)
            self.repository.update_status(execution_id, ExecutionStatus.FAILED_FINAL, error_code=ConnectorErrorCode.INTERNAL_ERROR.value, error_message=message)
            self._audit(request.investigation_id, "execution_failed", success=False, error=message)
            return {"execution_id": execution_id, "status": ExecutionStatus.FAILED_FINAL.value, "error_code": ConnectorErrorCode.INTERNAL_ERROR.value, "error_message": message}
