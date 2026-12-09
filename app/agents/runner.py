"""
AgentRunner.

Responsible for executing the compiled LangGraph workflow.

This class should remain independent of:
- FastAPI
- SQLAlchemy
- Messaging channels
- Business services
"""

from app.agents.graph.builder import GraphBuilder
from app.agents.state.conversation_state import ConversationState
from app.llm.providers.base import BaseLLMProvider
from app.agents.runtime.builder import RuntimeBuilder
from app.core.roles import Role

class AgentRunner:
    """
    Executes the AI workflow.
    """

    def __init__(self, llm_provider: BaseLLMProvider) -> None:
        
        self._contexts = {
            role: RuntimeBuilder.build(llm_provider=llm_provider, role=role)
            for role in Role
        }
        
        self._graph = GraphBuilder.build()


    async def run(
        self,
        state: ConversationState,
    ) -> ConversationState:
        """
        Execute the LangGraph workflow.
        """

        # Unknown/missing role falls back to the restricted context.
        try:
            role = Role(state.get("role", Role.OTHER.value))
        except ValueError:
            role = Role.OTHER

        result = await self._graph.ainvoke(
            state,
            context=self._contexts[role],
        )

        return result