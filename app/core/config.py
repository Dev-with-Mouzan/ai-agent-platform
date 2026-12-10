# Application configuration / Settings
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
import os
from functools import lru_cache


class Settings(BaseSettings):
    # GroqAI
    GROQ_API_KEY: str
    GROQ_MODEL: str

    LLM_PROVIDER: str = "groq"
    
    # Database
    DATABASE_URL: str

    # FastAPI
    APP_NAME: str
    DEBUG: bool = False

    # WhatsApp
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    # Extra phone_number_ids we accept inbound messages for (comma-separated)
    WHATSAPP_ALLOWED_PHONE_NUMBER_IDS: str = ""
    # VERIFY_TOKEN is a legacy alias for WEBHOOK_VERIFY_TOKEN
    WEBHOOK_VERIFY_TOKEN: str = Field(
        default="",
        validation_alias=AliasChoices("WEBHOOK_VERIFY_TOKEN", "VERIFY_TOKEN"),
    )
    WHATSAPP_APP_SECRET: str = ""
    WHATSAPP_API_VERSION: str = "v21.0"
    WHATSAPP_BASE_URL: str = "https://graph.facebook.com"
    WEBHOOK_URL: str = ""

    # converation window size
    MEMORY_WINDOW_SIZE: int = 20
    
    # Tool Execution & Checkpointer
    TOOL_EXECUTION_TIMEOUT: int = 15
    MAX_TOOL_ITERATIONS: int = 3
    
    # Personal assistant mode (numbers: international format, digits only, no "+")
    OWNER_PHONE: str = ""
    ASSISTANT_NAME: str = "Hamraaz"
    DO_NOT_REPLY: str = ""  # comma-separated numbers
    AUTO_REPLY_ENABLED: bool = True

    # Monthly outbound WhatsApp budget (Meta's free tier is 1000/month per number)
    MONTHLY_MESSAGE_LIMIT: int = 1000  # hard: nothing is sent at or above this
    MONTHLY_SOFT_LIMIT: int = 950  # soft: auto-reply to non-owners stops

    # Security / rate limiting
    RATE_LIMIT_PER_MIN: int = 20
    HTTP_TOOL_ALLOWED_HOSTS: str = ""  # comma-separated; empty = deny all
    HTTP_TOOL_MAX_BYTES: int = 1_000_000
    HTTP_TOOL_TIMEOUT_SECONDS: int = 10

    # LangSmith
    LANGCHAIN_API_KEY: str = ""
    LANGCHAIN_TRACING_V2: bool = False
    LANGCHAIN_PROJECT: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def allowed_phone_number_ids(self) -> set[str]:
        """WHATSAPP_PHONE_NUMBER_ID plus the optional comma-separated extras."""
        ids = {self.WHATSAPP_PHONE_NUMBER_ID, *self.WHATSAPP_ALLOWED_PHONE_NUMBER_IDS.split(",")}
        return {i.strip() for i in ids if i.strip()}


# It ensures the settings are loaded only once during the application's lifetime instead of reading .env repeatedly.
@lru_cache
def get_settings() -> Settings:
    # SETTINGS_ENV_FILE overrides the dotenv path; an empty value disables .env loading.
    env_file = os.environ.get("SETTINGS_ENV_FILE", ".env") or None
    return Settings(_env_file=env_file)


settings = get_settings()