"""
Chat node.

Generates the assistant reply. The LLM decides on tools itself (native
tool calling); the `/tool <name> <args>` prefix is kept as a fallback.

When tools are requested the node stores the assistant message *with its
tool_calls* in the state and routes to tool execution, which appends one
tool message per id. The next pass through this node then sees a valid
assistant(tool_calls) -> tool(s) sequence.
"""

import uuid
from typing import Any

from app.agents.runtime.context import AgentContext
from app.agents.state.conversation_state import ConversationState
from app.agents.tools.adapters.factory import ToolAdapterFactory
from app.agents.tools.schemas import ToolCall
from app.core.config import settings
from app.core.roles import Role
from app.llm.schemas import LLMMessage, LLMToolCall, MessageRole

_TOOL_LIMIT_REPLY = (
    "I couldn't finish that request (tool step limit reached). "
    "Please try rephrasing it."
)


def _new_call_id() -> str:
    return f"call_{uuid.uuid4().hex[:24]}"


async def chat_node(
    state: ConversationState,
    runtime: Any,
) -> dict:
    """
    Generate an AI response, or request tool execution.
    """

    context: AgentContext = runtime.context if hasattr(runtime, "context") else runtime

    if not isinstance(context, AgentContext):
        raise TypeError(
            "Expected runtime context to be an AgentContext instance."
        )

    provider = context.llm_provider
    registry = context.tool_registry
    iterations = state.get("tool_iterations", 0)
    limit_reached = iterations >= settings.MAX_TOOL_ITERATIONS

    tools = None
    if provider.supports_tool_calling() and registry.list_metadata():
        adapter = ToolAdapterFactory.get_adapter(provider)
        tools = adapter.format_tools(registry.list_metadata())

    messages = context.prompt_composer.compose(list(state["messages"]))
    response = await provider.generate(messages, tools=tools)

    requested: list[ToolCall] = []
    # Tools are owner-only, regardless of what the model asks for.
    if not limit_reached and context.role is Role.OWNER:
        requested = [
            ToolCall(id=c.id, tool_name=c.name, arguments=c.arguments)
            for c in response.tool_calls
        ]
        if not requested:
            fallback = context.tool_decision_engine.decide(
                state, provider, registry
            )
            if fallback is not None:
                requested = [fallback.model_copy(update={"id": _new_call_id()})]

    if requested:
        assistant = LLMMessage(
            role=MessageRole.ASSISTANT,
            content=response.content if response.tool_calls else "",
            tool_calls=[
                LLMToolCall(id=c.id, name=c.tool_name, arguments=c.arguments)
                for c in requested
            ],
        )
        return {
            "messages": [*state["messages"], assistant],
            "tool_calls": requested,
            "tool_iterations": iterations + 1,
        }

    final_text = response.content or (_TOOL_LIMIT_REPLY if limit_reached else "")
    return {
        "response": final_text,
        "messages": [
            *state["messages"],
            LLMMessage(role=MessageRole.ASSISTANT, content=final_text),
        ],
        "tool_calls": [],
        "tool_iterations": 0,
    }
