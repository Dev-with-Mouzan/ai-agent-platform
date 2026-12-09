"""Set dummy env vars before any app module imports `settings`."""
import os

# Never read a local .env in tests, so local runs behave like CI.
os.environ["SETTINGS_ENV_FILE"] = ""

_DEFAULTS = {
    "GROQ_API_KEY": "test-key",
    "GROQ_MODEL": "test-model",
    "DATABASE_URL": "postgresql+psycopg://user:pass@localhost:5432/test",
    "APP_NAME": "AI Agent Platform (test)",
}
for _k, _v in _DEFAULTS.items():
    os.environ.setdefault(_k, _v)
