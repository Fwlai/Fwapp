# Fwapp

Fwapp is a Persian-first AI character chat and roleplay bot for Soroush Plus, inspired by the character discovery and roleplay experience of Chai.

## Implemented

- Soroush Plus bot integration with `aiosplus`
- Public character discovery and search
- Character creation with name, tagline, backstory, personality, scenario, first message and visibility
- Private characters accessible only to their creator
- Independent chat history for each user and character
- User persona and explicit per-character memories
- Automatic continuity summaries for long roleplay conversations
- Edit latest user turn, regenerate latest character response and undo latest turn
- Character tags, likes, reports and creator profiles
- SQLite persistence and configurable AI endpoint/model
- GitHub Actions compile and test checks

## Commands

- `/start`, `/help`
- `/discover [query]` - find public characters
- `/create` - create a character using the seven-field format below
- `/mine` - list your characters
- `/chat <id>` - select a character
- `/editchar <id> | <field> | <value>` - edit a character you own
- `/tags <id> tag1,tag2` - set tags on your character
- `/like <id>` - like or unlike a public character
- `/report <id> <reason>` - report a character
- `/profile <name> | <bio>` - set your creator profile
- `/creator <character-id>` - view a character creator's profile
- `/persona <text>` - set your roleplay persona
- `/remember <text>`, `/memory` - manage memories for the active character
- `/edit <text>` - edit your latest user message and regenerate the reply
- `/regenerate` - regenerate the latest character reply
- `/undo` - remove the latest user turn and reply
- `/reset` - clear the active chat history and its continuity summary
- `/delete <id>` - delete a character you created

Character creation uses seven pipe-separated fields:

```text
Name | Short description | Backstory | Personality and voice | Current scenario | First message | public or private
```

Example:

```text
Mira | A stranded astronaut | Raised aboard a remote orbital station | Reserved, observant, quietly funny | The station is losing power | Is someone there? The emergency lights just went out... | private
```

## Configuration

Copy `.env.example` to `.env` and set `SOROUSH_BOT_TOKEN`, `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL`, `DATABASE_PATH` and `MAX_HISTORY_MESSAGES`.

Never commit real bot tokens or provider API keys. Use host environment variables or GitHub Actions secrets.

## Run locally

Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
python -m fwapp
```

The AI adapter currently targets the common `POST /chat/completions` API shape. Providers with different authentication or request formats need a dedicated adapter.

## Not finished yet

This is a substantial bot-side foundation, not a feature-identical Chai clone. Still missing:

- Avatar uploads and rich character cards
- Multi-step guided character creation and richer discovery categories
- Browsing creator profiles and sorting by popularity
- Message-level media, voice and image generation
- Admin moderation workflow for reports
- Rate limits, block lists, data export and account deletion
- Live end-to-end verification with a real Soroush Plus bot token and a configured AI provider

Soroush Plus bot UI limits the experience compared with a native app. GitHub Actions runs checks only; the polling bot must run on an always-on host.
