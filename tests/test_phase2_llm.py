from __future__ import annotations

from types import SimpleNamespace

from pydantic import BaseModel, Field

from app.agent.harness import ToolCallingHarness
from app.llm.base import (
    AssistantMessage,
    ChatRequest,
    LLMProvider,
    LLMResponse,
    LLMUsage,
    ToolCall,
    ToolDefinition,
)
from app.llm.groq_provider import GroqProvider


class LookupArgs(BaseModel):
    invoice_id: str = Field(min_length=1)


class FakeProvider(LLMProvider):
    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = responses
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return self.responses.pop(0)


def response(*, content=None, calls=None, tokens=3):
    return LLMResponse(
        message=AssistantMessage(content=content, tool_calls=calls or []),
        usage=LLMUsage(prompt_tokens=tokens, completion_tokens=2, total_tokens=tokens + 2),
    )


def test_harness_executes_tool_then_returns_final_answer() -> None:
    provider = FakeProvider([
        response(calls=[ToolCall(call_id="c1", name="lookup_invoice", arguments={"invoice_id": "INV1"})]),
        response(content="Invoice INV1 was found."),
    ])
    tool = ToolDefinition("lookup_invoice", "Look up an invoice", LookupArgs, lambda args: {"invoice_id": args.invoice_id, "found": True})

    result = ToolCallingHarness(provider, [tool], max_iterations=3).run([
        {"role": "user", "content": "Investigate INV1"}
    ])

    assert result.status == "completed"
    assert result.final_content == "Invoice INV1 was found."
    assert result.iterations == 2
    assert len(result.trace) == 1
    assert result.trace[0].success is True
    assert result.usage.total_tokens == 10
    assert provider.requests[1].messages[-1]["role"] == "tool"


def test_harness_rejects_invalid_arguments_without_crashing() -> None:
    provider = FakeProvider([
        response(calls=[ToolCall(call_id="c1", name="lookup_invoice", arguments={})]),
        response(content="The tool reported invalid arguments."),
    ])
    tool = ToolDefinition("lookup_invoice", "Look up an invoice", LookupArgs, lambda args: args.invoice_id)

    result = ToolCallingHarness(provider, [tool]).run([{"role": "user", "content": "Investigate"}])

    assert result.status == "completed"
    assert result.trace[0].success is False
    assert "Invalid arguments" in (result.trace[0].error or "")
    assert '"ok":false' in provider.requests[1].messages[-1]["content"]


def test_harness_prevents_duplicate_calls() -> None:
    provider = FakeProvider([
        response(calls=[ToolCall(call_id="c1", name="lookup_invoice", arguments={"invoice_id": "INV1"})]),
        response(calls=[ToolCall(call_id="c2", name="lookup_invoice", arguments={"invoice_id": "INV1"})]),
        response(content="Stopped after duplicate prevention."),
    ])
    calls = []
    tool = ToolDefinition("lookup_invoice", "Look up an invoice", LookupArgs, lambda args: calls.append(args.invoice_id) or {"found": True})

    result = ToolCallingHarness(provider, [tool], max_iterations=4).run([{"role": "user", "content": "Investigate"}])

    assert result.status == "completed"
    assert calls == ["INV1"]
    assert any("Duplicate" in (event.error or "") for event in result.trace)


def test_harness_returns_explicit_max_iteration_status() -> None:
    provider = FakeProvider([
        response(calls=[ToolCall(call_id="c1", name="lookup_invoice", arguments={"invoice_id": "INV1"})]),
    ])
    tool = ToolDefinition("lookup_invoice", "Look up an invoice", LookupArgs, lambda args: {"found": True})

    result = ToolCallingHarness(provider, [tool], max_iterations=1).run([{"role": "user", "content": "Investigate"}])

    assert result.status == "max_iterations"
    assert result.final_content is None
    assert result.iterations == 1


def test_groq_provider_translates_tool_calls_and_usage() -> None:
    fake_response = SimpleNamespace(
        id="req-123",
        choices=[SimpleNamespace(
            finish_reason="tool_calls",
            message=SimpleNamespace(
                content=None,
                tool_calls=[SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(name="lookup_invoice", arguments='{"invoice_id":"INV1"}'),
                )],
            ),
        )],
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7, total_tokens=18),
    )
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **payload: fake_response)
        )
    )
    provider = GroqProvider(api_key="test-key", model="test-model", client=fake_client)

    result = provider.complete(ChatRequest(messages=[{"role": "user", "content": "Investigate"}]))

    assert result.provider_request_id == "req-123"
    assert result.message.tool_calls[0].name == "lookup_invoice"
    assert result.message.tool_calls[0].arguments == {"invoice_id": "INV1"}
    assert result.usage.total_tokens == 18


def test_groq_provider_does_not_require_key_until_network_call() -> None:
    provider = GroqProvider(api_key=None, client=None)
    try:
        provider.complete(ChatRequest(messages=[{"role": "user", "content": "Ping"}]))
    except Exception as error:
        assert "GROQ_API_KEY" in str(error)
    else:  # pragma: no cover - only possible if an ambient key is configured
        assert True
