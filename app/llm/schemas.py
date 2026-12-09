# LLM data models
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class MessageRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class LLMToolCall(BaseModel):
    """A tool invocation requested by the model (provider-agnostic)."""

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMMessage(BaseModel):
    role: MessageRole
    content: str = Field(default="")
    # assistant messages: the tool calls the model requested
    tool_calls: list[LLMToolCall] = Field(default_factory=list)
    # tool messages: the id of the tool call this message answers
    tool_call_id: str | None = None


class LLMResponse(BaseModel):
    content: str
    model: str
    tool_calls: list[LLMToolCall] = Field(default_factory=list)