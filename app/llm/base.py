from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Callable, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ArgsModelT = TypeVar("ArgsModelT", bound=BaseModel)


class LLMProviderError(RuntimeError):
    """Raised when the provider cannot produce a usable completion."""


class LLMUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)

    def fingerprint(self) -> str:
        return f"{self.name}:{json.dumps(self.arguments, sort_keys=True, separators=(",", ":"), default=str)}"


class AssistantMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: AssistantMessage
    usage: LLMUsage = Field(default_factory=LLMUsage)
    provider_request_id: str | None = None
    finish_reason: str | None = None


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[dict[str, Any]] = Field(min_length=1)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    tool_choice: str | dict[str, Any] = "auto"
    max_tokens: int | None = Field(default=None, gt=0)
    temperature: float = Field(default=0, ge=0, le=2)


class ToolDefinition(Generic[ArgsModelT]):
    """An executable tool exposed to an LLM provider."""

    def __init__(
        self,
        name: str,
        description: str,
        args_model: type[ArgsModelT],
        handler: Callable[[ArgsModelT], Any],
    ) -> None:
        if not name.replace("_", "").isalnum() or not name[0].isalpha():
            raise ValueError("Tool names must start with a letter and contain only letters, numbers, and underscores")
        self.name = name
        self.description = description
        self.args_model = args_model
        self.handler = handler

    def provider_schema(self) -> dict[str, Any]:
        schema = self.args_model.model_json_schema()
        schema.setdefault("additionalProperties", False)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }

    def validate_arguments(self, arguments: dict[str, Any]) -> ArgsModelT:
        return self.args_model.model_validate(arguments)

    def execute(self, arguments: dict[str, Any]) -> Any:
        validated = self.validate_arguments(arguments)
        return self.handler(validated)


class LLMProvider(ABC):
    """Minimal provider contract consumed by the tool-calling harness."""

    @abstractmethod
    def complete(self, request: ChatRequest) -> LLMResponse:
        raise NotImplementedError


def serialize_tool_result(result: Any) -> str:
    """Serialize tool output compactly and safely for the next provider request."""
    if isinstance(result, BaseModel):
        result = result.model_dump(mode="json")
    try:
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return json.dumps({"value": str(result)}, ensure_ascii=False, separators=(",", ":"))


def format_validation_error(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()
    )
