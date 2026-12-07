from __future__ import annotations

import json
from typing import Any

from app.config import settings
from app.llm.base import (
    AssistantMessage,
    ChatRequest,
    LLMProvider,
    LLMProviderError,
    LLMResponse,
    LLMUsage,
    ToolCall,
)


class GroqProvider(LLMProvider):
    """Groq implementation of the provider-neutral completion contract."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key or settings.groq_api_key
        self.model = model or settings.groq_model
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            if not self.api_key:
                raise LLMProviderError("GROQ_API_KEY is not configured")
            try:
                from groq import Groq
            except ImportError as error:  # pragma: no cover - dependency install issue
                raise LLMProviderError("The groq package is not installed") from error
            self._client = Groq(api_key=self.api_key)
        return self._client

    def complete(self, request: ChatRequest) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": request.messages,
            "temperature": request.temperature,
        }
        if request.tools:
            payload["tools"] = request.tools
            payload["tool_choice"] = request.tool_choice
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens

        try:
            response = self.client.chat.completions.create(**payload)
        except Exception as error:
            raise LLMProviderError(f"Groq completion failed: {error}") from error

        try:
            choice = response.choices[0]
            provider_message = choice.message
            tool_calls = []
            for raw_call in provider_message.tool_calls or []:
                raw_arguments = raw_call.function.arguments or "{}"
                try:
                    arguments = json.loads(raw_arguments)
                except json.JSONDecodeError as error:
                    raise LLMProviderError(
                        f"Groq returned invalid JSON arguments for tool {raw_call.function.name}"
                    ) from error
                if not isinstance(arguments, dict):
                    raise LLMProviderError(
                        f"Groq returned non-object arguments for tool {raw_call.function.name}"
                    )
                tool_calls.append(
                    ToolCall(
                        call_id=raw_call.id,
                        name=raw_call.function.name,
                        arguments=arguments,
                    )
                )
            usage_data = getattr(response, "usage", None)
            usage = LLMUsage(
                prompt_tokens=int(getattr(usage_data, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(usage_data, "completion_tokens", 0) or 0),
                total_tokens=int(getattr(usage_data, "total_tokens", 0) or 0),
            )
            return LLMResponse(
                message=AssistantMessage(
                    content=provider_message.content,
                    tool_calls=tool_calls,
                ),
                usage=usage,
                provider_request_id=getattr(response, "id", None),
                finish_reason=getattr(choice, "finish_reason", None),
            )
        except LLMProviderError:
            raise
        except (IndexError, AttributeError, TypeError, ValueError) as error:
            raise LLMProviderError("Groq returned an unusable completion shape") from error
