from abc import ABC, abstractmethod

from app.llm.schemas import LLMMessage
from app.llm.schemas import LLMResponse
from app.llm.capabilities import LLMCapabilities


class BaseLLMProvider(ABC):
    """
    Base interface for all LLM providers.
    """

    @abstractmethod
    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        """
        Generate a response from the provider.

        `tools` are provider-formatted tool schemas. When given, the model
        may answer with `LLMResponse.tool_calls` instead of text.
        """
        raise NotImplementedError
    
    @property
    @abstractmethod
    def capabilities(self) -> LLMCapabilities:
        """
        Capabilities supported by this provider.
        """
        raise NotImplementedError
    
    def supports_streaming(self) -> bool:
        return self.capabilities.streaming


    def supports_tool_calling(self) -> bool:
        return self.capabilities.tool_calling


    def supports_structured_output(self) -> bool:
        return self.capabilities.structured_output


    def supports_vision(self) -> bool:
        return self.capabilities.vision