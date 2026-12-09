from typing import NotRequired

from typing_extensions import TypedDict

from app.agents.tools.schemas import ToolCall
from app.llm.schemas import LLMMessage


class ConversationState(TypedDict):
    """
    Shared state flowing through the LangGraph workflow.
    """

    conversation_id: str
    user_id: str

    # Sender role ("owner" | "other"), set server-side. Missing = restricted.
    role: NotRequired[str]

    # Complete conversation history
    messages: list[LLMMessage]

    # Latest user message
    latest_message: str

    # Final assistant response
    response: NotRequired[str]

    # Tools requested by the last assistant message (executed together)
    tool_calls: NotRequired[list[ToolCall]]

    # Tool rounds already run for the current user turn (loop guard)
    tool_iterations: NotRequired[int]