# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Python 3.12 (3.14 is risky for langchain/psycopg wheels). `requirements.txt` is the dependency source of truth (pinned top-level packages, includes pytest); `pyproject.toml` holds only metadata and pytest config (`asyncio_mode="auto"`). No lint/format config.

```bash
python -m venv .venv   # use py -3.12 on Windows; then activate
pip install -r requirements.txt
cp .env.example .env                                  # then fill in real values
alembic upgrade head                                  # needs DATABASE_URL
alembic revision --autogenerate -m "msg"              # new migration after model changes
uvicorn app.main:app --reload --port 8000             # or: python app/main.py
pytest                                                # unit + fast e2e (no .env needed)
pytest tests/test_selector.py::test_name -v           # single test
pytest -m integration                                 # real Postgres + Groq; skipped without real DATABASE_URL/GROQ_API_KEY
```

`app.core.config.settings` is built at import time; `tests/conftest.py` injects dummy `GROQ_API_KEY`/`GROQ_MODEL`/`DATABASE_URL`/`APP_NAME` so tests run without `.env`. Fast e2e tests (`tests/test_e2e_workflow.py`) override `get_db`/`get_db_session` with SQLite in-memory and `get_llm_provider` with `DummyLLMProvider`.

## Architecture

Request flow: channel webhook → `channels/whatsapp/adapter` (normalize to `IncomingChannelMessage`) → `ChannelService` → `AgentService` (owns the DB transaction; persists user/conversation/message, builds the last `MEMORY_WINDOW_SIZE` messages into `ConversationState`) → `AgentRunner` → LangGraph → reply persisted, then sent via `WhatsAppClient`. `POST /api/v1/chat` enters at `AgentService` directly. Layering rule from the README: routers have no business logic, services own transactions, repositories own data access (no commits), and `app/agents/` must not import FastAPI or SQLAlchemy.

Agent graph (`agents/graph/builder.py`): `START → chat → route_after_chat → (tool_execution → chat) | END`. A tool run is a second pass through `chat_node`, which injects the tool output as a SYSTEM message and clears `tool_call`/`tool_result`. Runtime dependencies (LLM provider, `PromptComposer`, `ToolRegistry` with calculator/datetime/http/search, `ToolDecisionEngine`) are bundled in `AgentContext` by `RuntimeBuilder` and passed as LangGraph `context=`. `thread_id` = `conversation_id`. The checkpointer is a module-level singleton created at import (`CHECKPOINTER_TYPE=postgres` tries `PostgresSaver`, silently falls back to in-memory on any error; `from_conn_string` is a context manager, so postgres mode is likely still broken).

Provider abstraction: `BaseLLMProvider` (`generate()` + `capabilities`) → `LLMFactory` keyed on `LLM_PROVIDER` (only `groq`). `ToolDecisionEngine` picks native / structured-output / fallback strategy from `capabilities`.

Gotchas:
- Native tool calling is effectively not wired: `GroqProvider` never binds tools and `generate()` returns only text, while the decision engine feeds the *user's string* (`latest_message`) to the adapter's `parse_tool_call`, so it always falls through to `ToolSelector`, the `/tool <name> <args>` prefix heuristic. Unknown `/tool` names return no tool call (there is no `echo` tool).
- Webhook verify token: `WEBHOOK_VERIFY_TOKEN` is canonical; `VERIFY_TOKEN` is accepted as an env alias in `config.py`.
- `app/api/routers/admin.py`, `app/agents/workflows/`, `app/channels/telegram/`, `app/utils/` are empty placeholders.
- The only Alembic migration is the initial schema (users/conversations/messages); `alembic/env.py` overrides `sqlalchemy.url` from settings and must import every model module for autogenerate.
