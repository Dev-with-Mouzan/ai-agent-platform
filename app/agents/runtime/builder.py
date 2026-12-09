"""
Runtime builder.

Responsible for assembling the runtime dependencies required
by the LangGraph workflow.
"""

from app.agents.composer.prompt_composer import PromptComposer
from app.agents.runtime.context import AgentContext
from app.agents.tools.decision_engine import ToolDecisionEngine
from app.agents.tools.implementations import (
    CalculatorTool,
    DateTimeTool,
    HTTPTool,
    SearchTool,
)
from app.agents.tools.registry import ToolRegistry
from app.core.roles import Role
from app.llm.providers.base import BaseLLMProvider


class RuntimeBuilder:
    """
    Factory responsible for constructing AgentContext.

    This centralizes runtime dependency creation so that
    AgentRunner focuses only on executing the workflow.
    """

    @staticmethod
    def build(
        llm_provider: BaseLLMProvider,
        role: Role = Role.OTHER,
    ) -> AgentContext:
        """
        Build and return a fully initialized AgentContext.
        """

        # Non-owners get an EMPTY registry: the LLM never sees any tool schema.
        tool_registry = ToolRegistry()
        if role is Role.OWNER:
            tool_registry.register(CalculatorTool())
            tool_registry.register(DateTimeTool())
            tool_registry.register(HTTPTool())
            tool_registry.register(SearchTool())

        return AgentContext(
            llm_provider=llm_provider,
            prompt_composer=PromptComposer(role),
            tool_registry=tool_registry,
            tool_decision_engine=ToolDecisionEngine(),
            role=role,
        )