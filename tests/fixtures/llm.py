from dataclasses import dataclass

from app.llm.capabilities import LLMCapabilities
from app.llm.providers.base import BaseLLMProvider
from app.llm.schemas import LLMMessage, LLMResponse


class DummyLLMProvider(BaseLLMProvider):
    """
    Test double for BaseLLMProvider.

    This implementation never calls a real LLM and always
    returns a predictable response.
    """

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            streaming=False,
            tool_calling=False,
            structured_output=False,
            vision=False,
        )

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        return LLMResponse(
            content="Dummy response",
            model="dummy-model",
        )


@dataclass
class RecordedCall:
    messages: list[LLMMessage]
    tools: list[dict] | None


class ScriptedLLMProvider(BaseLLMProvider):
    """
    Test double that replays a fixed list of LLMResponse objects and
    records every call (messages + tool schemas) it receives.
    """

    def __init__(
        self,
        responses: list[LLMResponse],
        tool_calling: bool = True,
    ) -> None:
        self._responses = list(responses)
        self._tool_calling = tool_calling
        self.calls: list[RecordedCall] = []

    @property
    def capabilities(self) -> LLMCapabilities:
        return LLMCapabilities(
            streaming=False,
            tool_calling=self._tool_calling,
            structured_output=False,
            vision=False,
        )

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        self.calls.append(RecordedCall(messages=list(messages), tools=tools))
        return self._responses.pop(0)
