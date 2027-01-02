# Fwapp

Fwapp is a multilingual AI character chat and roleplay bot for Soroush Plus, inspired by the character discovery and roleplay experience of Chai.

## Implemented

- Soroush Plus bot integration with `aiosplus`
- Groq AI integration through its OpenAI-compatible Chat Completions API
- GPT-OSS 120B as the default Groq model, configurable through environment variables
- Public character discovery and search, with a built-in `default model` general-purpose assistant pinned first
- Character creation with name, tagline, backstory, personality, scenario, first message, visibility and an optional mature-mode setting
- Creator-controlled 18+ roleplay mode, with an explicit adult-access confirmation for readers
- Private characters accessible only to their creator
- Independent chat history for each user and character
- User persona and explicit per-character memories
- Automatic continuity summaries for long roleplay conversations
- Edit latest user turn, regenerate latest character response and undo latest turn
- Character tags with tag-based discovery, likes, reports and creator profiles\n- English, casual bot interface with inline glass-button menus\n- Five successfully completed AI replies per user per UTC day across all characters, including default model; commands, buttons, creation and editing are free. @felai has unlimited access\n- Private user messages are not forwarded to @felai; only public-character publication and edit-review requests are sent for moderation
- Supabase PostgreSQL persistence in hosted mode, with SQLite retained for local development
- Configurable AI endpoint/model
- Webhook-based wake-up for sleeping Render free web services
- Wake gate: discard messages received during cold start and send only one welcome panel per chat
- GitHub Actions compile and test checks

## Commands

- `/start`, `/help`
- `/discover [query]` - find public characters
- `/create` - create a character through a persistent, eight-step guided flow (or pass all seven fields at once)
- `/mine` - list your characters, with paginated results and creator-only delete controls
- `/admin` - review pending public character requests (only @felai)
- `/chat <id>` - select a character
- `/editchar <id> | <field> | <value>` - edit a character you own; use `nsfw | on` or `nsfw | off` to toggle mature mode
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
- `/delete <id>` - delete a character you created (or any character as @felai)\n- `/terms` - read the Terms of Service\n- `/usage` - check today's AI chat message count
- `/cancel` - cancel an in-progress guided character creation

Guided creation asks for each field in order and saves progress between messages, then asks whether mature 18+ roleplay should be enabled. `default model` is a built-in public assistant for ordinary everyday questions. Mature mode permits the model to write consensual adult fictional roleplay in direct language; it is restricted to users who confirm they are 18 or older. Provider-level model and API safeguards may still apply. Starting another menu action or selecting a character cancels the active creation flow; stale inline buttons cannot finish a replaced session. Public characters remain private while pending and are sent to @felai for approval before appearing in discovery. Only the character creator or @felai can delete a character. You can cancel creation with `/cancel`. For faster creation, the one-message format is still supported and uses seven pipe-separated fields:

```text
Name | Short description | Backstory | Personality and voice | Current scenario | First message | public or private | optional: nsfw
```

Example:

```text
Mira | A stranded astronaut | Raised aboard a remote orbital station | Reserved, observant, quietly funny | The station is losing power | Is someone there? The emergency lights just went out... | private
```

## Configuration

Copy `.env.example` to `.env` and set:

- `SOROUSH_BOT_TOKEN`: your Soroush Plus bot token
- `AI_API_KEY`: your Groq API key
- `AI_BASE_URL`: Groq's OpenAI-compatible endpoint
- `AI_MODELS`: comma-separated available model IDs
- `DEFAULT_AI_MODEL`: model used by default
- `DATABASE_URL`: Supabase PostgreSQL Session Pooler connection URI for hosted mode. Keep it server-side and set it as a Render secret. Leave empty to use local SQLite.
- `WEBHOOK_BASE_URL`: optional public base URL for non-Render webhook hosting; Render supplies `RENDER_EXTERNAL_URL` automatically
- `WAKE_GRACE_SECONDS`: startup discard window, 30 seconds by default

The default Groq endpoint is `https://api.groq.com/openai/v1`. Set `AI_MODELS` to a comma-separated list of available models and `DEFAULT_AI_MODEL` to the model used for new requests. The default models are `openai/gpt-oss-120b` and `openai/gpt-oss-20b`.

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

GitHub Actions runs checks only. For Render, run the FastAPI webhook service with `uvicorn fwapp.web:app --host 0.0.0.0 --port $PORT`. The service registers its Soroush Plus webhook automatically. Render's inbound webhook request wakes a sleeping free web service. During the first 30 seconds after startup, updates are acknowledged and discarded; Fwapp sends one welcome panel per chat, even if that chat sent multiple messages. The timestamp check also discards delayed deliveries of messages sent before the service started, even if Soroush retries them after the 30-second window. New messages after the wake window are handled normally. Set `WAKE_GRACE_SECONDS` to change the wake window.

## Not finished yet

This is a substantial bot-side foundation, not a feature-identical Chai clone. Still missing:

- Avatar uploads and rich character cards
- Richer discovery categories
- Browsing creator profiles and sorting by popularity
- Message-level media, voice and image generation
- Admin moderation workflow for reports
- Block lists, data export and account deletion
- Persistent database storage for Render free instances (their local filesystem is ephemeral)
- Live end-to-end verification with a real Soroush Plus bot token and Groq API key

Soroush Plus bot UI limits the experience compared with a native app.\n\nThe daily limit applies only to successfully completed AI replies across all character chats, including default model, and resets at 00:00 UTC. Commands, buttons, browsing, character creation and character editing do not use the quota. Failed or cancelled AI requests restore the reserved quota. The @felai owner account has unlimited access. Private user messages are not forwarded to the owner. Only public-character publication and public-character edit requests are sent to @felai for moderation.
