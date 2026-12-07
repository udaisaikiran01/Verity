from __future__ import annotations

from fastapi.testclient import TestClient

from app.agent.orchestrator import ProcurementInvestigationAgent
from app.api.main import create_app
from app.database import seed_database
from app.generator import generate_dataset
from app.llm.base import AssistantMessage, LLMProvider, LLMResponse, LLMUsage, ToolCall


class ScriptedProvider(LLMProvider):
    def __init__(self) -> None:
        self.responses = [
            LLMResponse(
                message=AssistantMessage(tool_calls=[ToolCall(call_id="api-call-1", name="validate_purchase_order", arguments={"invoice_id": "INV002"})]),
                usage=LLMUsage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
            ),
            LLMResponse(
                message=AssistantMessage(content="API investigation found an amount mismatch and recommends human review."),
                usage=LLMUsage(prompt_tokens=12, completion_tokens=8, total_tokens=20),
            ),
        ]

    def complete(self, request):
        return self.responses.pop(0)


def test_fastapi_health_dashboard_invoices_and_investigation_flow(tmp_path) -> None:
    db_path = tmp_path / "api.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    client = TestClient(create_app(db_path, ScriptedProvider()))

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert dashboard.json()["total_invoices"] == 14

    invoices = client.get("/invoices?limit=5")
    assert invoices.status_code == 200
    assert len(invoices.json()) == 5

    created = client.post("/investigations", json={"invoice_id": "INV002", "request_text": "Check the amount discrepancy."})
    assert created.status_code == 201
    result = created.json()["result"]
    assert result["state"]["status"] == "COMPLETED"
    investigation_id = result["state"]["investigation_id"]

    history = client.get("/investigations")
    assert history.status_code == 200
    assert history.json()[0]["investigation_id"] == investigation_id

    detail = client.get(f"/investigations/{investigation_id}")
    assert detail.status_code == 200
    assert detail.json()["findings"]
    assert detail.json()["audit_events"]


def test_fastapi_returns_404_for_unknown_invoice_and_investigation(tmp_path) -> None:
    db_path = tmp_path / "api.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    client = TestClient(create_app(db_path, ScriptedProvider()))

    missing_invoice = client.post("/investigations", json={"invoice_id": "UNKNOWN"})
    assert missing_invoice.status_code == 404

    missing_investigation = client.get("/investigations/unknown")
    assert missing_investigation.status_code == 404


def test_streamlit_module_imports() -> None:
    import app.web.streamlit_app as streamlit_app

    assert callable(streamlit_app.main)
    assert streamlit_app.API_URL.startswith("http")
