from __future__ import annotations

from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.llm.base import (
    AssistantMessage,
    ChatRequest,
    LLMProvider,
    LLMProviderError,
    LLMUsage,
    ToolDefinition,
    format_validation_error,
    serialize_tool_result,
)


class ToolExecutionTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    iteration: int = Field(ge=1)
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    success: bool
    result: Any | None = None
    error: str | None = None


class HarnessResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "max_iterations"]
    final_content: str | None = None
    trace: list[ToolExecutionTrace] = Field(default_factory=list)
    usage: LLMUsage = Field(default_factory=LLMUsage)
    iterations: int = Field(default=0, ge=0)
    messages: list[dict[str, Any]] = Field(default_factory=list)


class ToolCallingHarness:
    """Run a bounded OpenAI-compatible tool-calling conversation."""

    def __init__(
        self,
        provider: LLMProvider,
        tools: list[ToolDefinition[Any]],
        *,
        max_iterations: int = 5,
        max_tokens: int | None = None,
        temperature: float = 0,
    ) -> None:
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        if max_tokens is not None and max_tokens < 1:
            raise ValueError("max_tokens must be positive when supplied")
        names = [tool.name for tool in tools]
        if len(names) != len(set(names)):
            raise ValueError("Tool names must be unique")
        self.provider = provider
        self.tools = {tool.name: tool for tool in tools}
        self.max_iterations = max_iterations
        self.max_tokens = max_tokens
        self.temperature = temperature

    def run(
        self,
        messages: list[dict[str, Any]],
        on_trace: Callable[[ToolExecutionTrace], None] | None = None,
    ) -> HarnessResult:
        if not messages:
            raise ValueError("At least one initial message is required")
        conversation = [dict(message) for message in messages]
        provider_tools = [tool.provider_schema() for tool in self.tools.values()]
        trace: list[ToolExecutionTrace] = []
        seen_calls: set[str] = set()
        total_usage = LLMUsage()

        for iteration in range(1, self.max_iterations + 1):
            response = self.provider.complete(
                ChatRequest(
                    messages=conversation,
                    tools=provider_tools,
                    tool_choice="auto",
                    max_tokens=self.max_tokens,
                    temperature=self.temperature,
                )
            )
            total_usage = self._add_usage(total_usage, response.usage)
            assistant_message = self._assistant_message(response.message)
            conversation.append(assistant_message)

            if not response.message.tool_calls:
                return HarnessResult(
                    status="completed",
                    final_content=response.message.content,
                    trace=trace,
                    usage=total_usage,
                    iterations=iteration,
                    messages=conversation,
                )

            for call in response.message.tool_calls:
                fingerprint = call.fingerprint()
                if fingerprint in seen_calls:
                    event = ToolExecutionTrace(
                        iteration=iteration,
                        call_id=call.call_id,
                        tool_name=call.name,
                        arguments=call.arguments,
                        success=False,
                        error="Duplicate tool call prevented",
                    )
                    trace.append(event)
                    if on_trace:
                        on_trace(event)
                    tool_content = serialize_tool_result({"ok": False, "error": "Duplicate tool call prevented"})
                else:
                    seen_calls.add(fingerprint)
                    tool_content, event = self._execute_call(iteration, call)
                    trace.append(event)
                    if on_trace:
                        on_trace(event)
                conversation.append({
                    "role": "tool",
                    "tool_call_id": call.call_id,
                    "content": tool_content,
                })

        return HarnessResult(
            status="max_iterations",
            final_content=None,
            trace=trace,
            usage=total_usage,
            iterations=self.max_iterations,
            messages=conversation,
        )

    def _execute_call(self, iteration: int, call: Any) -> tuple[str, ToolExecutionTrace]:
        tool = self.tools.get(call.name)
        if tool is None:
            error = f"Unknown tool: {call.name}"
            return serialize_tool_result({"ok": False, "error": error}), ToolExecutionTrace(
                iteration=iteration,
                call_id=call.call_id,
                tool_name=call.name,
                arguments=call.arguments,
                success=False,
                error=error,
            )
        try:
            result = tool.execute(call.arguments)
            return serialize_tool_result({"ok": True, "result": result}), ToolExecutionTrace(
                iteration=iteration,
                call_id=call.call_id,
                tool_name=call.name,
                arguments=call.arguments,
                success=True,
                result=result,
            )
        except ValidationError as error:
            message = f"Invalid arguments: {format_validation_error(error)}"
        except Exception as error:  # tool failures become explicit evidence for the model
            message = f"Tool execution failed: {type(error).__name__}: {error}"
        return serialize_tool_result({"ok": False, "error": message}), ToolExecutionTrace(
            iteration=iteration,
            call_id=call.call_id,
            tool_name=call.name,
            arguments=call.arguments,
            success=False,
            error=message,
        )

    @staticmethod
    def _assistant_message(message: AssistantMessage) -> dict[str, Any]:
        tool_calls = [
            {
                "id": call.call_id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": serialize_tool_result(call.arguments),
                },
            }
            for call in message.tool_calls
        ]
        payload: dict[str, Any] = {"role": "assistant", "content": message.content}
        if tool_calls:
            payload["tool_calls"] = tool_calls
        return payload

    @staticmethod
    def _add_usage(left: LLMUsage, right: LLMUsage) -> LLMUsage:
        return LLMUsage(
            prompt_tokens=left.prompt_tokens + right.prompt_tokens,
            completion_tokens=left.completion_tokens + right.completion_tokens,
            total_tokens=left.total_tokens + right.total_tokens,
        )
