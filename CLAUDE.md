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

Agent graph (`agents/graph/builder.py`): `START → chat → route_after_chat → (tool_execution → chat) | END`. Tools are chosen natively by the LLM: `chat_node` passes tool schemas to the provider and, if the response has `tool_calls`, stores the assistant message *with its tool_calls (ids)* in `messages`, sets `tool_calls` and bumps `tool_iterations`; `tool_execution_node` runs all calls concurrently and appends one TOOL-role message per `tool_call_id`, then the graph loops back to `chat_node`. `MAX_TOOL_ITERATIONS` caps the loop. The `/tool <name> <args>` prefix (`ToolDecisionEngine` -> `ToolSelector`) is a fallback used only when the model requests no tools on the first pass. Only the final assistant text is persisted to the DB. Runtime dependencies (LLM provider, `PromptComposer`, `ToolRegistry` with calculator/datetime/http/search, `ToolDecisionEngine`) are bundled in `AgentContext` by `RuntimeBuilder` and passed as LangGraph `context=`. Memory has ONE source: DB history (`AgentService` builds the last `MEMORY_WINDOW_SIZE` messages). The graph is compiled without a checkpointer and is stateless between requests.

Provider abstraction: `BaseLLMProvider` (`generate(messages, tools=None)` returning `LLMResponse` with `tool_calls` + `capabilities`) → `LLMFactory` keyed on `LLM_PROVIDER` (only `groq`). `ToolDecisionEngine` now only supplies the `/tool` fallback.

Gotchas:
- Groq/OpenAI reject a TOOL message that is not preceded by an assistant message carrying the matching `tool_calls` ids; keep that ordering when touching `chat_node`/`tool_execution_node`. Unknown `/tool` names return no tool call (there is no `echo` tool). The LLM can still request an unknown tool by name; that yields an `Error:` tool message, not a crash.
- Webhook verify token: `WEBHOOK_VERIFY_TOKEN` is canonical; `VERIFY_TOKEN` is accepted as an env alias in `config.py`.
- The only Alembic migration is the initial schema (users/conversations/messages); `alembic/env.py` overrides `sqlalchemy.url` from settings and must import every model module for autogenerate.
