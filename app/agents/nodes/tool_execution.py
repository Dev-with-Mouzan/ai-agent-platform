"""
Tool execution node.

Executes every tool call requested by the last assistant message and
appends one tool-role message per tool_call id to the conversation.

It never performs LLM reasoning.
"""

import asyncio
import uuid

from langgraph.runtime import Runtime

from app.agents.runtime.context import AgentContext
from app.agents.state.conversation_state import ConversationState
from app.agents.tools.exceptions import ToolError
from app.agents.tools.schemas import ToolCall, ToolResult
from app.core.config import settings
from app.core.roles import Role
from app.llm.schemas import LLMMessage, MessageRole


async def _run_tool(call: ToolCall, runtime: Runtime[AgentContext]) -> ToolResult:
    try:
        tool = runtime.context.tool_registry.get(call.tool_name)

        return await asyncio.wait_for(
            tool.execute(call),
            timeout=float(settings.TOOL_EXECUTION_TIMEOUT),
        )

    except asyncio.TimeoutError:
        return ToolResult(
            success=False,
            output="",
            error=f"Tool '{call.tool_name}' timed out after {settings.TOOL_EXECUTION_TIMEOUT}s.",
        )
    except ToolError as exc:
        return ToolResult(success=False, output="", error=str(exc))
    except Exception as exc:
        return ToolResult(
            success=False,
            output="",
            error=f"Unexpected error executing tool '{call.tool_name}': {exc}",
        )


def _to_tool_message(call: ToolCall, result: ToolResult) -> LLMMessage:
    content = str(result.output) if result.success else f"Error: {result.error}"
    return LLMMessage(
        role=MessageRole.TOOL,
        content=content,
        tool_call_id=call.id or f"call_{uuid.uuid4().hex[:24]}",
    )


async def tool_execution_node(
    state: ConversationState,
    runtime: Runtime[AgentContext],
) -> dict:
    """
    Execute all requested tools and append their results as tool messages.

    Returns the updated `messages` and clears `tool_calls`.
    """

    tool_calls = state.get("tool_calls") or []

    if not tool_calls:
        return {}

    if runtime.context.role is not Role.OWNER:
        # Defence in depth: never execute tools outside the owner context.
        refusal = ToolResult(success=False, output="", error="Tools are not available.")
        return {
            "messages": [
                *state["messages"],
                *(_to_tool_message(c, refusal) for c in tool_calls),
            ],
            "tool_calls": [],
        }

    results = await asyncio.gather(
        *(_run_tool(call, runtime) for call in tool_calls)
    )

    return {
        "messages": [
            *state["messages"],
            *(_to_tool_message(c, r) for c, r in zip(tool_calls, results)),
        ],
        "tool_calls": [],
    }
