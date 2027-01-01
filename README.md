# Fwapp

Fwapp is a Persian-first AI character chat and roleplay bot for Soroush Plus. Its product direction is inspired by character-chat platforms such as Chai: discover fictional characters, create your own, and continue conversations with persistent character context.

## Implemented foundation

- Soroush Plus bot integration through `aiosplus`
- Public character discovery and search
- Character creation with name, tagline, backstory, personality, scenario, first message, and private/public visibility
- Per-user, per-character chat histories
- User persona shared as context across roleplay chats
- Explicit long-term memories scoped to one user and one character
- Character-aware roleplay prompt engine with language matching and continuity instructions
- Edit the last user turn, regenerate the last character reply, or undo the last turn
- Character tags, likes, reports, and creator profiles
- SQLite persistence
- Configurable AI provider endpoint and model
- GitHub Actions CI

## Commands

- `/start` - welcome
- `/help` - command guide
- `/discover [query]` - search public characters
- `/create` - create a character
- `/mine` - list your characters
- `/chat <id>` - select a character
- `/persona <text>` - set your roleplay persona
- `/remember <text>` - save a memory for the active character
- `/memory` - list memories for the active character
- `/reset` - clear the active character chat history
- `/delete <id>` - delete a character you created
- `/editchar <id> | <field> | <value>` - edit a character field (`name`, `tagline`, `description`, `personality`, `scenario`, `first_message`, `visibility`)

Character creation uses seven pipe-separated fields:

```text
Name | Short description | Backstory | Personality and voice | Current scenario | First message | public or private
```

Example:

```text
Mira | A stranded astronaut | Raised aboard a remote orbital station | Reserved, observant, quietly funny | The station is losing power | "Is someone there? The emergency lights just went out..." | private
```

## Configuration

Copy `.env.example` to `.env` and set:

- `SOROUSH_BOT_TOKEN`
- `AI_API_KEY`
- `AI_BASE_URL`
- `AI_MODEL`
- `DATABASE_PATH`
- `MAX_HISTORY_MESSAGES`

Never commit real bot tokens or provider API keys. For deployment, configure them as host environment variables or GitHub Actions secrets.

## Run locally

Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
python -m fwapp
```

The provider currently targets the common `POST /chat/completions` API shape. Provider-specific authentication or request formats may need a dedicated adapter.

## Important status

This is an early functional foundation, not a finished clone of Chai. The bot-side character catalog, creation, roleplay context, per-character history, persona, and explicit memory are implemented. The following still need work and live verification:

- Rich multi-step character creator, avatar uploads, tags, categories, likes, and creator profiles
- Rich multi-step character creator, avatar uploads, categories, and creator discovery
- Automatic continuity summaries for long roleplay chats, plus explicit per-character memories
- Rate limiting, moderation, reporting, and privacy/export controls
- Soroush Plus live integration tests and deployment on an always-on host
- UI limitations of Soroush Plus compared with a native mobile app

GitHub Actions runs checks; it is not a permanent host for the polling bot.
