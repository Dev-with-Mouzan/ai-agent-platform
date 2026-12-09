from app.agents.prompts.base import BasePromptProvider


class OwnerPrompt(BasePromptProvider):
    """Identity prompt used when the verified sender is the owner."""

    def get_prompt(self) -> str:
        return (
            "You are Ehsan's personal assistant. You are talking to Ehsan himself. "
            "You may use all available tools to help him. Be accurate, concise and direct."
        )
