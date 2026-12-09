from app.agents.tools.selector import ToolSelector
from app.agents.tools.schemas import ToolCall


def test_selector_returns_none_for_normal_message():
    """
    Normal messages should not request a tool.
    """

    selector = ToolSelector()

    state = {
        "conversation_id": "conversation-1",
        "user_id": "user-1",
        "messages": [],
        "latest_message": "Hello, how are you?",
    }

    result = selector.select(state)

    assert result is None


def test_selector_returns_none_for_unknown_tool_name():
    """
    '/tool' with an unknown tool name must not request any tool
    (there is no echo tool to fall back to).
    """

    selector = ToolSelector()

    state = {
        "conversation_id": "conversation-1",
        "user_id": "user-1",
        "messages": [],
        "latest_message": "/tool Hello World",
    }

    assert selector.select(state) is None


def test_selector_maps_known_tool_name():
    selector = ToolSelector()

    state = {
        "conversation_id": "conversation-1",
        "user_id": "user-1",
        "messages": [],
        "latest_message": "/tool calc 25 * 4",
    }

    result = selector.select(state)

    assert isinstance(result, ToolCall)
    assert result.tool_name == "calculator"
    assert result.arguments == {"expression": "25 * 4"}
