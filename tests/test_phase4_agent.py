from __future__ import annotations

import sqlite3

import pytest

from app.agent.orchestrator import ProcurementInvestigationAgent
from app.database import seed_database
from app.generator import generate_dataset
from app.llm.base import AssistantMessage, ChatRequest, LLMProvider, LLMProviderError, LLMResponse, LLMUsage, ToolCall


class ScriptedProvider(LLMProvider):
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[ChatRequest] = []

    def complete(self, request: ChatRequest) -> LLMResponse:
        self.requests.append(request)
        return self.responses.pop(0)


class FailingProvider(LLMProvider):
    def complete(self, request: ChatRequest) -> LLMResponse:
        raise LLMProviderError("simulated provider outage")


def tool_response(call_id: str, name: str, arguments: dict) -> LLMResponse:
    return LLMResponse(
        message=AssistantMessage(tool_calls=[ToolCall(call_id=call_id, name=name, arguments=arguments)]),
        usage=LLMUsage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
    )


def final_response(text: str) -> LLMResponse:
    return LLMResponse(
        message=AssistantMessage(content=text),
        usage=LLMUsage(prompt_tokens=12, completion_tokens=8, total_tokens=20),
    )


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "phase4.db"
    seed_database(path, generate_dataset(seed=20261206))
    return path


def test_agent_selects_tool_and_persists_completed_state(db_path) -> None:
    provider = ScriptedProvider([
        tool_response("call-1", "validate_purchase_order", {"invoice_id": "INV002"}),
        final_response("Invoice INV002 has a verified amount mismatch; hold for human review."),
    ])
    result = ProcurementInvestigationAgent(db_path, provider, max_iterations=3).investigate("INV002")

    assert result.state.status == "COMPLETED"
    assert result.state.invoice_id == "INV002"
    assert result.state.llm_call_count == 2
    assert result.state.input_tokens == 22
    assert result.state.output_tokens == 12
    assert result.tool_call_count == 1
    assert result.findings_count >= 1
    assert result.evidence_count >= 1
    assert result.audit_event_count >= 3
    assert provider.requests[0].messages[0]["role"] == "system"
    assert provider.requests[0].tools

    connection = sqlite3.connect(db_path)
    row = connection.execute("SELECT status, summary FROM investigations WHERE investigation_id = ?", (result.state.investigation_id,)).fetchone()
    assert row[0] == "COMPLETED"
    assert "amount mismatch" in row[1]
    assert connection.execute("SELECT COUNT(*) FROM audit_events WHERE investigation_id = ? AND event_type = 'tool_call'", (result.state.investigation_id,)).fetchone()[0] == 1
    connection.close()


def test_agent_persists_incomplete_state_when_iteration_budget_is_exhausted(db_path) -> None:
    provider = ScriptedProvider([
        tool_response("call-1", "validate_purchase_order", {"invoice_id": "INV002"}),
    ])
    result = ProcurementInvestigationAgent(db_path, provider, max_iterations=1).investigate("INV002")

    assert result.state.status == "INCOMPLETE"
    assert result.final_content is None
    assert result.state.confidence == "low"
    assert result.findings_count >= 1
    assert result.audit_event_count >= 3


def test_agent_marks_provider_failure_and_persists_error(db_path) -> None:
    with pytest.raises(LLMProviderError, match="simulated provider outage"):
        ProcurementInvestigationAgent(db_path, FailingProvider()).investigate("INV001")

    connection = sqlite3.connect(db_path)
    row = connection.execute("SELECT status, summary FROM investigations ORDER BY created_at DESC LIMIT 1").fetchone()
    assert row[0] == "FAILED"
    assert "simulated provider outage" in row[1]
    assert connection.execute("SELECT COUNT(*) FROM audit_events WHERE event_type = 'provider_error'").fetchone()[0] == 1
    connection.close()


def test_agent_rejects_unknown_invoice_before_creating_state(db_path) -> None:
    with pytest.raises(ValueError, match="Invoice not found"):
        ProcurementInvestigationAgent(db_path, FailingProvider()).investigate("UNKNOWN")

    connection = sqlite3.connect(db_path)
    assert connection.execute("SELECT COUNT(*) FROM investigations").fetchone()[0] == 0
    connection.close()
