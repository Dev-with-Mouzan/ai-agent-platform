"""
Fallback tool decision.

With native tool calling the LLM chooses tools itself (see chat_node).
This engine only supplies the explicit `/tool <name> <args>` fallback, and
only on the first pass of a turn (never after a tool round has run).
"""

from __future__ import annotations

from app.agents.state.conversation_state import ConversationState
from app.agents.tools.registry import ToolRegistry
from app.agents.tools.schemas import ToolCall
from app.agents.tools.selector import ToolSelector
from app.llm.providers.base import BaseLLMProvider


class ToolDecisionEngine:
    """
    Returns a ToolCall for the `/tool` prefix fallback, otherwise None.
    """

    def __init__(self, fallback_selector: ToolSelector | None = None) -> None:
        self._fallback_selector = fallback_selector or ToolSelector()

    def decide(
        self,
        state: ConversationState,
        provider: BaseLLMProvider,
        registry: ToolRegistry,
    ) -> ToolCall | None:
        """
        Determine whether a tool should be executed.

        Args:
            state: Active conversation state.
            provider: Active LLM provider interface.
            registry: Central tool registry.

        Returns:
            ToolCall if a tool should be invoked, otherwise None.
        """
        if state.get("tool_iterations", 0) > 0:
            return None

        return self._fallback_selector.select(state)
