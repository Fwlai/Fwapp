# Fwapp

Fwapp is a Persian-first AI assistant bot for Soroush Plus. The project is designed around a small, replaceable messaging adapter, pluggable AI providers, and isolated per-user conversation history and memories.

## Current foundation

- Soroush Plus integration through `aiosplus`
- Persian and English text conversations
- SQLite storage, separated by platform user ID
- Per-user conversation history and explicit long-term memories
- Commands: `/start`, `/help`, `/reset`, `/memory`, `/remember <text>`, `/forget`
- Configurable OpenAI-compatible chat-completions endpoint
- Secrets supplied through environment variables, never committed

## Run locally

Python 3.11+ is recommended until the dependency stack is verified on newer Python versions.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
```

Set `SOROUSH_BOT_TOKEN`, `AI_API_KEY`, and the provider settings in `.env`, then run:

```bash
python -m fwapp
```

## Configuration

- `SOROUSH_BOT_TOKEN`: Soroush Plus bot token
- `AI_API_KEY`: API key for the selected provider
- `AI_BASE_URL`: provider base URL, including any required API prefix
- `AI_MODEL`: model identifier
- `AI_TIMEOUT_SECONDS`: request timeout
- `DATABASE_PATH`: SQLite database path
- `MAX_HISTORY_MESSAGES`: number of recent messages sent as context

Do not put real tokens or API keys in source files, issues, or logs.

## Notes

The provider adapter currently targets the common `POST /chat/completions` shape. Providers that use a different API need a dedicated adapter. The bot's polling process must run on an always-on host; GitHub Actions is used for checks, not as a permanent bot host.

## Roadmap

1. Verify and harden Soroush Plus adapter behavior.
2. Add provider adapters and model switching commands.
3. Improve memory extraction, editing, and deletion controls.
4. Add rate limits, privacy controls, tests, and deployment configuration.
