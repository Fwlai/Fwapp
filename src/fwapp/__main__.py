import asyncio
import logging
from datetime import datetime, timezone
from uuid import uuid4

from aiosplus import Bot, Dispatcher, F
from aiosplus.types import BotCommand, CallbackQuery, Message
from aiosplus.utils import InlineKeyboardBuilder

from fwapp.character_engine import build_character_prompt
from fwapp.character_store import CharacterLimitReached, CharacterStore
from fwapp.config import load_settings
from fwapp.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("fwapp")

class DailyLimitReached(Exception):
    def __init__(self, count: int):
        self.count = count


class MissingChatTurn(Exception):
    pass


OWNER_USERNAME = "felai"
DAILY_MESSAGE_LIMIT = 5

WELCOME = "Pick what you want to do"
CREATE_PROMPTS = [
    "What's the character's name?",
    "Give them a short description",
    "What's their backstory?",
    "How should they act and speak?",
    "What's the current scenario?",
    "Write their opening message",
]

CHARACTER_FIELD_LIMITS = {
    "name": 50,
    "tagline": 200,
    "description": 2000,
    "personality": 1500,
    "scenario": 1000,
    "first_message": 1500,
    "prompt": 4000,
}
CHARACTER_FIELD_LABELS = {
    "name": "Name",
    "tagline": "Short description",
    "description": "Backstory",
    "personality": "Personality",
    "scenario": "Scenario",
    "first_message": "Opening message",
    "prompt": "System prompt",
}

def character_field_limit_message(field: str, value: str) -> str | None:
    limit = CHARACTER_FIELD_LIMITS.get(field)
    if limit is not None and len(value) > limit:
        label = CHARACTER_FIELD_LABELS.get(field, field)
        return f"{label} is too long ({len(value)}/{limit} characters). Please shorten it and send again."
    return None


def user_id_of(message: Message) -> str | None:
    user = getattr(message, "from_user", None)
    value = getattr(user, "id", None) if user else None
    return str(value) if value is not None else None


def username_of(message: Message) -> str:
    user = getattr(message, "from_user", None)
    return (getattr(user, "username", None) or "").strip().lstrip("@").lower()


def main_menu_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="default model", callback_data="menu:default")
    builder.button(text="Discover", callback_data="menu:discover")
    builder.button(text="Create character", callback_data="menu:create")
    builder.button(text="My characters · Edit", callback_data="menu:mine")
    builder.button(text="Chat tools", callback_data="menu:tools")
    builder.button(text="Creator profile", callback_data="menu:profile")
    builder.button(text="Help", callback_data="menu:help")
    builder.button(text="Announcements", url="https://splus.ir/Fwapp")
    builder.adjust(2, 2, 2, 2)
    return builder.as_markup()


def visibility_keyboard(session_token: str):
    builder = InlineKeyboardBuilder()
    builder.button(text="Public", callback_data=f"create:visibility:public:{session_token}")
    builder.button(text="Private", callback_data=f"create:visibility:private:{session_token}")
    builder.adjust(2)
    return builder.as_markup()


def nsfw_keyboard(visibility: str, session_token: str):
    builder = InlineKeyboardBuilder()
    builder.button(text="Enable 18+ mode", callback_data=f"create:finish:{visibility}:on:{session_token}")
    builder.button(text="Keep standard mode", callback_data=f"create:finish:{visibility}:off:{session_token}")
    builder.adjust(1)
    return builder.as_markup()


def character_keyboard(characters, uid: str, owner: bool = False, page_kind: str | None = None,
                       offset: int = 0, has_next: bool = False):
    builder = InlineKeyboardBuilder()
    for character in characters:
        marker = "🔞 " if character.nsfw_enabled else ("💬 " if character.name.casefold() == "default model" and character.creator_id == "__fwapp_system__" else "")
        label = f"{marker}{character.name} · {character.tagline[:32]}".strip(" ·")
        builder.button(text=label[:64], callback_data=f"pick:{character.id}")
        if page_kind == "discover":
            builder.button(text=f"Like · {character.name[:18]}", callback_data=f"like:{character.id}")
            builder.button(text=f"Report · {character.name[:18]}", callback_data=f"report:{character.id}")
        if character.creator_id == uid and character.creator_id != "__fwapp_system__":
            builder.button(text=f"Edit · {character.name[:24]}", callback_data=f"edit:open:{character.id}")
        if character.creator_id != "__fwapp_system__" and (owner or character.creator_id == uid):
            builder.button(text=f"Delete · {character.name[:24]}", callback_data=f"delete:ask:{character.id}")
    if page_kind:
        if offset > 0:
            builder.button(text="Previous", callback_data=f"page:{page_kind}:{max(0, offset - 20)}")
        if has_next:
            builder.button(text="Next", callback_data=f"page:{page_kind}:{offset + 20}")
    builder.button(text="Main menu", callback_data="menu:home")
    builder.adjust(1)
    return builder.as_markup()


def tools_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Undo", callback_data="tool:undo")
    builder.button(text="Redo", callback_data="tool:redo")
    builder.button(text="Reset", callback_data="tool:reset")
    builder.adjust(3)
    return builder.as_markup()


def reset_confirmation_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Confirm clear history", callback_data="tool:reset-confirm")
    builder.button(text="Cancel", callback_data="menu:tools")
    builder.adjust(1)
    return builder.as_markup()


def edit_fields_keyboard(character_id: int, nsfw_enabled: bool = False):
    builder = InlineKeyboardBuilder()
    nsfw_label = "18+ mode: ON" if nsfw_enabled else "18+ mode: OFF"
    labels = [
        ("Name", "name"), ("Short description", "tagline"),
        ("Backstory", "description"), ("Personality", "personality"),
        ("Scenario", "scenario"), ("Opening message", "first_message"),
        ("System prompt", "prompt"), (nsfw_label, "nsfw"),
        ("Visibility", "visibility"), ("Tags", "tags"),
    ]
    for label, field in labels:
        builder.button(text=label, callback_data=f"edit:field:{character_id}:{field}")
    builder.button(text="Back to my characters", callback_data="menu:mine")
    builder.adjust(2, 2, 2, 2, 1)
    return builder.as_markup()


def edit_value_keyboard(character_id: int, field: str, enabled: bool):
    builder = InlineKeyboardBuilder()
    if field == "nsfw":
        action = "off" if enabled else "on"
        label = "🔞 Turn 18+ off" if enabled else "🔞 Turn 18+ on"
        builder.button(text=label, callback_data=f"edit:set:{character_id}:nsfw:{action}")
    elif field == "visibility":
        builder.button(text="Make private", callback_data=f"edit:set:{character_id}:visibility:private")
        builder.button(text="Request public", callback_data=f"edit:set:{character_id}:visibility:public")
    builder.button(text="Back", callback_data=f"edit:open:{character_id}")
    builder.adjust(1)
    return builder.as_markup()


def edit_review_keyboard(request_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="Approve edit", callback_data=f"editreview:approve:{request_id}")
    builder.button(text="Reject edit", callback_data=f"editreview:reject:{request_id}")
    builder.adjust(2)
    return builder.as_markup()


def adult_access_keyboard(character_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="I'm 18 or older", callback_data=f"adult:confirm:{character_id}")
    builder.button(text="Cancel", callback_data="adult:cancel")
    builder.adjust(1)
    return builder.as_markup()


def moderation_keyboard(character_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="Approve public", callback_data=f"review:approve:{character_id}")
    builder.button(text="Reject", callback_data=f"review:reject:{character_id}")
    builder.adjust(2)
    return builder.as_markup()


def delete_confirmation_keyboard(character_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="Confirm delete", callback_data=f"delete:confirm:{character_id}")
    builder.button(text="Cancel", callback_data=f"delete:cancel:{character_id}")
    builder.adjust(2)
    return builder.as_markup()


def pending_keyboard(characters, offset: int = 0, has_next: bool = False):
    builder = InlineKeyboardBuilder()
    for character in characters:
        marker = "🔞 " if character.nsfw_enabled else ""
        builder.button(
            text=f"{marker}{character.name[:48]} · ID {character.id}",
            callback_data=f"review:open:{character.id}",
        )
    if offset > 0:
        builder.button(text="Previous", callback_data=f"page:pending:{max(0, offset - 20)}")
    if has_next:
        builder.button(text="Next", callback_data=f"page:pending:{offset + 20}")
    builder.adjust(1)
    return builder.as_markup()


def review_decision_keyboard(character_id: int):
    builder = InlineKeyboardBuilder()
    builder.button(text="Publish", callback_data=f"review:publish:{character_id}")
    builder.button(text="Decline", callback_data=f"review:decline:{character_id}")
    builder.adjust(2)
    return builder.as_markup()


async def character_list_text(characters, store: CharacterStore) -> str:
    lines = []
    for character in characters:
        tags = await store.tags(character.id)
        tag_text = " ".join(f"#{tag}" for tag in tags)
        suffix = f"  {tag_text}" if tag_text else ""
        status = " · Pending review" if character.publication_status == "pending" else ""
        if character.publication_status == "rejected":
            status = " · Not approved"
        marker = "🔞 " if character.nsfw_enabled else ("💬 " if character.name.casefold() == "default model" and character.creator_id == "__fwapp_system__" else "")
        lines.append(f"{marker}{character.name} · {character.tagline}{suffix}{status}")
    return "\n".join(lines)


async def _replace_last_message(store: CharacterStore, chat_id: int, text: str) -> None:
    if not await store.replace_last_user_message(chat_id, text):
        raise MissingChatTurn()


async def create_runtime():
    settings = load_settings()
    store = CharacterStore(settings.database_path, settings.database_url)
    await store.initialize()
    await store.ensure_default_character()

    provider = OpenAICompatibleProvider(
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
    )
    bot = Bot(token=settings.soroush_bot_token)
    dispatcher = Dispatcher()
    active_actions: dict[str, asyncio.Task] = {}
    free_redo_turns: set[int] = set()

    async def cancel_active_action(uid: str) -> None:
        task = active_actions.get(uid)
        current = asyncio.current_task()
        if task is None or task is current:
            return
        if task.done():
            active_actions.pop(uid, None)
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.debug("Previous action for user %s ended with an error", uid, exc_info=True)
        if active_actions.get(uid) is task:
            active_actions.pop(uid, None)

    async def start_new_action(uid: str) -> None:
        await cancel_active_action(uid)
        await store.delete_creation_draft(uid)
        await store.clear_edit_session(uid)

    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Open the main menu"),
                BotCommand(command="discover", description="Find public characters"),
                BotCommand(command="search", description="Find a character by five-digit ID"),
                BotCommand(command="redo", description="Redo the last character reply"),
                BotCommand(command="create", description="Create a character"),
                BotCommand(command="mine", description="Show your characters"),
                BotCommand(command="help", description="Show all commands"),
                BotCommand(command="cancel", description="Cancel the current action"),
                BotCommand(command="usage", description="Check AI reply usage"),
            ]
        )
    except Exception:
        logger.warning("Could not update the Soroush command menu", exc_info=True)

    async def is_owner_user(user, chat_id=None) -> bool:
        username = (getattr(user, "username", None) or "").strip().lstrip("@").lower()
        if username == OWNER_USERNAME:
            return True
        owner_user_id = await store.get_owner_user_id()
        user_id = getattr(user, "id", None) if user is not None else None
        return bool(owner_user_id and user_id is not None and str(user_id) == owner_user_id)

    async def is_owner(message: Message) -> bool:
        return await is_owner_user(message.from_user, message.chat.id)

    async def generate_reply(uid: str, character, chat_id: int) -> str:
        all_history = await store.full_history(chat_id)
        summary = await store.get_summary(chat_id)
        limit = settings.max_history_messages
        if len(all_history) > limit * 2 and len(all_history) % 10 == 0:
            older = all_history[:-limit]
            summary_input = [
                {
                    "role": "system",
                    "content": (
                        "Summarize this roleplay history for continuity. Preserve events in order, "
                        "relationships, emotional changes, important objects, promises and unresolved "
                        "plot threads. Do not invent details. Be concise."
                    ),
                },
                {
                    "role": "user",
                    "content": (summary + "\n\n" if summary else "")
                    + "\n".join(m["role"] + ": " + m["content"] for m in older),
                },
            ]
            try:
                summary = await provider.complete(summary_input)
                await store.set_summary(chat_id, summary)
                await store.trim_history(chat_id, limit)
            except ProviderError:
                logger.warning("Conversation summarization failed")
        memories = await store.memories(uid, character.id)
        persona = await store.get_persona(uid)
        prompt = build_character_prompt(
            character, persona, memories, all_history[-limit:], summary
        )
        return await provider.complete(prompt)

    async def run_ai_request(
        uid: str,
        character,
        chat_id: int,
        owner: bool,
        before_generate=None,
    ) -> str:
        await cancel_active_action(uid)
        task = asyncio.current_task()
        active_actions[uid] = task
        usage_date = datetime.now(timezone.utc).date().isoformat()
        reserved = False
        try:
            if not owner and not await store.is_premium(uid):
                reservation_task = asyncio.create_task(
                    store.consume_daily_message(
                        uid, limit=DAILY_MESSAGE_LIMIT, usage_date=usage_date
                    )
                )
                try:
                    allowed, count = await asyncio.shield(reservation_task)
                except asyncio.CancelledError:
                    try:
                        allowed, _ = await asyncio.shield(reservation_task)
                    except Exception:
                        pass
                    else:
                        if allowed:
                            await asyncio.shield(
                                store.refund_daily_message(uid, usage_date=usage_date)
                            )
                    raise
                if not allowed:
                    raise DailyLimitReached(count)
                reserved = True
            if before_generate is not None:
                await before_generate()
            answer = await generate_reply(uid, character, chat_id)
            if not answer or not answer.strip():
                raise ProviderError("The AI provider returned an empty response")
            return answer
        except asyncio.CancelledError:
            if reserved:
                await asyncio.shield(store.refund_daily_message(uid, usage_date=usage_date))
            raise
        except Exception:
            if reserved:
                await store.refund_daily_message(uid, usage_date=usage_date)
            raise
        finally:
            if active_actions.get(uid) is task:
                active_actions.pop(uid, None)

    async def finish_creation(
        message: Message, uid: str, draft: list[str], visibility: str, session_token: str,
        nsfw_enabled: bool = False,
    ):
        if len(draft) != 6 or visibility not in {"public", "private"}:
            await message.answer("I couldn't finish that character. Please try /create again")
            return
        if not await store.can_create_character(uid, visibility):
            await message.answer(
                "You have reached your character limit. Delete one of your existing characters before creating another.",
                reply_markup=tools_keyboard(),
            )
            return
        consumed_draft = await store.consume_creation_draft(uid, session_token)
        if consumed_draft is None:
            await message.answer("This creation session was cancelled or replaced")
            return
        draft = consumed_draft
        is_public_request = visibility == "public"
        try:
            character_id = await store.create_character(
                creator_id=uid,
                premium=await store.is_premium(uid),
                name=draft[0],
                tagline=draft[1],
                description=draft[2],
                personality=draft[3],
                scenario=draft[4],
                first_message=draft[5],
                visibility="private",
                publication_status="pending" if is_public_request else "approved",
                nsfw_enabled=nsfw_enabled,
            )
        except CharacterLimitReached:
            await message.answer(
                "You have reached your character limit. Delete one of your existing characters before creating another.",
                reply_markup=tools_keyboard(),
            )
            return
        await store.set_active_character(uid, character_id)
        chat_id = await store.get_chat_id(uid, character_id)
        await store.add_chat_message(chat_id, "assistant", draft[5])
        if is_public_request:
            owner_chat_id = await store.get_owner_chat_id()
            destination = owner_chat_id or f"@{OWNER_USERNAME}"
            review_text = (
                "New public character request\n\n"
                f"Name: {draft[0]}\nShort description: {draft[1]}\n"
                f"Backstory: {draft[2]}\nPersonality: {draft[3]}\n"
                f"Scenario: {draft[4]}\nOpening message: {draft[5]}\n\n"
                f"Character ID: {character_id}\nCreator ID: {uid}\n18+ mode: {'enabled' if nsfw_enabled else 'disabled'}"
            )
            try:
                await bot.send_message(
                    chat_id=destination,
                    text=review_text,
                    reply_markup=moderation_keyboard(character_id),
                )
            except Exception:
                logger.exception("Could not deliver the public character review request to @felai")
            await message.answer(
                f"{draft[0]} is ready and selected\nID: {character_id}\n"
                "Publication status: Pending admin approval. It will stay private until approved.\n\n"
                f"{draft[5]}",
                reply_markup=tools_keyboard(),
            )
        else:
            await message.answer(
                f"{draft[0]} is ready and selected\nID: {character_id}\nVisibility: private\n\n{draft[5]}",
                reply_markup=tools_keyboard(),
            )

    @dispatcher.callback_query(F.data.startswith("menu:"))
    async def menu_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't open that menu", show_alert=True)
            return
        action = callback.data.split(":", 1)[1]
        await callback.answer()
        await start_new_action(uid)
        if action == "home":
            await callback.message.answer(WELCOME, reply_markup=main_menu_keyboard())
        elif action == "default":
            character_id = await store.ensure_default_character()
            await store.set_active_character(uid, character_id)
            chat_id = await store.get_chat_id(uid, character_id)
            history = await store.history(chat_id, 1)
            character = await store.get_character(character_id)
            if not history and character and character.first_message:
                await store.add_chat_message(chat_id, "assistant", character.first_message)
                await callback.message.answer(character.first_message, reply_markup=tools_keyboard())
            else:
                await callback.message.answer("default model is selected", reply_markup=tools_keyboard())
        elif action == "discover":
            owner = await is_owner_user(callback.from_user, callback.message.chat.id)
            characters = await store.discover(limit=21)
            has_next = len(characters) > 20
            characters = characters[:20]
            if not characters:
                await callback.message.answer(
                    "No public characters yet. Be the first to create one",
                    reply_markup=tools_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await callback.message.answer(
                    "Pick a character\n\n" + details,
                    reply_markup=character_keyboard(characters, uid, owner, "discover", 0, has_next),
                )
        elif action == "create":
            if not await store.can_create_character(uid):
                await callback.message.answer(
                    "You have reached your character limit. Delete one of your existing characters before creating another.",
                    reply_markup=tools_keyboard(),
                )
                return
            session_token = uuid4().hex[:12]
            await store.save_creation_draft(uid, [], session_token)
            await callback.message.answer(CREATE_PROMPTS[0])
        elif action == "mine":
            owner = await is_owner_user(callback.from_user, callback.message.chat.id)
            characters = await store.mine(uid, limit=21)
            has_next = len(characters) > 20
            characters = characters[:20]
            if not characters:
                await callback.message.answer(
                    "You haven't created any characters yet",
                    reply_markup=tools_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await callback.message.answer(
                    "Your characters\n\n" + details,
                    reply_markup=character_keyboard(characters, uid, owner, "mine", 0, has_next),
                )
        elif action == "tools":
            await callback.message.answer("Chat tools", reply_markup=tools_keyboard())
        elif action == "profile":
            name, bio = await store.creator_profile(uid)
            await store.set_edit_session(uid, 0, "user:profile")
            await callback.message.answer(
                f"Creator profile\\nCurrent name: {name or 'Not set'}\\nCurrent bio: {bio or 'Not set'}\\n\\nSend: display name | short bio",
                reply_markup=tools_keyboard(),
            )
        elif action == "help":
            await callback.message.answer(help_text(), reply_markup=tools_keyboard())

    @dispatcher.callback_query(F.data.startswith("page:"))
    async def page_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't open that page", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[1] not in {"discover", "mine", "pending"} or not parts[2].isdigit():
            await callback.answer("Invalid page", show_alert=True)
            return
        kind, offset = parts[1], int(parts[2])
        owner = await is_owner_user(callback.from_user, callback.message.chat.id)
        if kind == "pending" and not owner:
            await callback.answer("Only @felai can review public requests", show_alert=True)
            return
        await start_new_action(uid)
        if kind == "mine":
            characters = await store.mine(uid, limit=21, offset=offset)
        elif kind == "pending":
            characters = await store.pending_public(limit=21, offset=offset)
        else:
            characters = await store.discover(limit=21, offset=offset)
        has_next = len(characters) > 20
        characters = characters[:20]
        await callback.answer()
        if not characters and offset:
            await callback.message.answer("No more characters on this page")
            return
        details = await character_list_text(characters, store) if kind != "pending" else ""
        await callback.message.answer(
            ("Your characters" if kind == "mine" else "Pending public characters" if kind == "pending" else "Public characters")
            + f" · Page {offset // 20 + 1}"
            + (f"\n\n{details}" if details else ""),
            reply_markup=(
                pending_keyboard(characters, offset, has_next)
                if kind == "pending"
                else character_keyboard(characters, uid, owner, kind, offset, has_next)
            ),
        )

    @dispatcher.callback_query(F.data.startswith("tool:"))
    async def chat_tools_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        action = callback.data.split(":", 1)[1]
        await start_new_action(uid)
        if action == "usage":
            count = await store.daily_message_count(uid)
            await callback.answer()
            await callback.message.answer(
                "Your account has unlimited AI replies." if await store.is_premium(uid) or await is_owner_user(callback.from_user, callback.message.chat.id) else f"Today's completed AI replies: {count}/{DAILY_MESSAGE_LIMIT}. Commands, buttons, character setup and editing are free.",
                reply_markup=tools_keyboard(),
            )
            return
        active_id = await store.get_active_character(uid)
        if not active_id:
            await callback.answer("Pick a character first", show_alert=True)
            return
        character = await store.get_character(active_id)
        if not character:
            await callback.answer("Active character not found", show_alert=True)
            return
        if character.nsfw_enabled and not await store.has_mature_access(uid):
            await callback.answer()
            await callback.message.answer(
                "This character is for adults only. Confirm that you are 18 or older to continue.",
                reply_markup=adult_access_keyboard(character.id),
            )
            return
        chat_id = await store.get_chat_id(uid, active_id)
        if action == "memory":
            memories = await store.memories(uid, active_id)
            await callback.answer()
            await callback.message.answer(
                "Saved memories\n" + ("\n".join(f"• {item}" for item in memories) if memories else "No memories yet"),
                reply_markup=tools_keyboard(),
            )
            return
        if action in {"remember", "persona", "profile"}:
            await store.set_edit_session(uid, active_id, f"user:{action}")
            await callback.answer()
            prompts = {
                "remember": "Send the memory you want to save.",
                "persona": "Send your persona text.",
                "profile": "Send your creator profile as Display name | About you.",
            }
            await callback.message.answer(prompts[action])
            return
        if action == "reset":
            await callback.answer()
            await callback.message.answer("Reset this chat and its conversation context?", reply_markup=reset_confirmation_keyboard())
            return
        if action == "reset-cancel":
            await callback.answer("Cancelled")
            return
        if action == "reset-confirm":
            await store.reset_chat(chat_id)
            await callback.answer("Reset")
            await callback.message.answer("Chat reset.", reply_markup=tools_keyboard())
            return
        if action == "undo":
            history = await store.history(chat_id, 2)
            billed_turn = len(history) == 2 and history[0]["role"] == "user" and history[1]["role"] == "assistant"
            changed = await store.remove_last_turn(chat_id)
            if changed and billed_turn and chat_id not in free_redo_turns and not await is_owner_user(callback.from_user, callback.message.chat.id):
                await store.refund_daily_message(uid)
            free_redo_turns.discard(chat_id)
            await callback.answer("Undone" if changed else "Nothing to undo")
            await callback.message.answer("Last turn undone." if changed else "Nothing to undo.", reply_markup=tools_keyboard())
            return
        if action in {"redo", "regenerate"}:
            async def remove_previous_reply() -> None:
                if not await store.remove_last_assistant_message(chat_id):
                    raise MissingChatTurn()
            try:
                answer = await run_ai_request(
                    uid, character, chat_id,
                    owner=True,
                    before_generate=remove_previous_reply,
                )
            except DailyLimitReached as exc:
                await callback.answer("Daily AI limit reached", show_alert=True)
                await callback.message.answer(
                    f"You've used {exc.count}/{DAILY_MESSAGE_LIMIT} AI replies today. Commands and editing remain available.",
                    reply_markup=tools_keyboard(),
                )
                return
            except MissingChatTurn:
                await callback.answer("Nothing to regenerate", show_alert=True)
                return
            except ProviderError:
                logger.exception("AI provider request failed during button regeneration")
                await callback.answer("AI is temporarily unavailable. The quota was restored.", show_alert=True)
                return
            except asyncio.CancelledError:
                return
            await store.add_chat_message(chat_id, "assistant", answer)
            free_redo_turns.add(chat_id)
            await callback.answer("Redone")
            await callback.message.answer(answer, reply_markup=tools_keyboard())
            return
        await callback.answer("Unknown action", show_alert=True)

    @dispatcher.callback_query(F.data.startswith("like:"))
    async def like_character_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        raw_id = callback.data.split(":", 1)[1]
        if not raw_id.isdigit():
            await callback.answer("Invalid character", show_alert=True)
            return
        character = await store.get_character(int(raw_id))
        if not character or character.visibility != "public" or character.publication_status != "approved":
            await callback.answer("Character unavailable", show_alert=True)
            return
        await start_new_action(uid)
        liked = await store.toggle_like(uid, character.id)
        count = await store.like_count(character.id)
        await callback.answer(("Liked" if liked else "Like removed") + f" · {count}")

    @dispatcher.callback_query(F.data.startswith("report:"))
    async def report_character_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        raw_id = callback.data.split(":", 1)[1]
        if not raw_id.isdigit():
            await callback.answer("Invalid character", show_alert=True)
            return
        character = await store.get_character(int(raw_id))
        if not character or character.visibility != "public" or character.publication_status != "approved":
            await callback.answer("Character unavailable", show_alert=True)
            return
        await start_new_action(uid)
        await store.set_edit_session(uid, character.id, "report")
        await callback.answer()
        await callback.message.answer("Briefly describe why you are reporting this character. Send /cancel to stop.")

    @dispatcher.callback_query(F.data.startswith("edit:"))
    async def edit_character_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) < 3 or not parts[2].isdigit():
            await callback.answer("Invalid edit action", show_alert=True)
            return
        character_id = int(parts[2])
        character = await store.get_character(character_id)
        if not character or character.creator_id != uid or character.creator_id == "__fwapp_system__":
            await callback.answer("Only the creator can edit this character", show_alert=True)
            return
        await start_new_action(uid)
        if parts[1] == "open":
            await callback.answer()
            await callback.message.answer(
                f"Edit {character.name}\nChoose a field. Current 18+ mode: {'ON' if character.nsfw_enabled else 'OFF'}.",
                reply_markup=edit_fields_keyboard(character_id, character.nsfw_enabled),
            )
            return
        if parts[1] == "field" and len(parts) == 4:
            field = parts[3]
            if field == "tags":
                await store.set_edit_session(uid, character_id, "tags")
                await callback.answer()
                await callback.message.answer("Send comma-separated tags. Send /cancel to stop.")
                return
            if field == "nsfw":
                await callback.answer()
                await callback.message.answer(
                    f"NSFW / 18+ mode: {'🔞 ON' if character.nsfw_enabled else 'OFF'}.",
                    reply_markup=edit_value_keyboard(character_id, field, character.nsfw_enabled),
                )
                return
            if field == "visibility":
                await callback.answer()
                await callback.message.answer(
                    f"Visibility is currently {character.visibility}.",
                    reply_markup=edit_value_keyboard(character_id, field, character.visibility == "public"),
                )
                return
            if field not in {"name", "tagline", "description", "personality", "scenario", "first_message", "prompt"}:
                await callback.answer("Unknown field", show_alert=True)
                return
            await store.set_edit_session(uid, character_id, field)
            await callback.answer()
            prompt_label = "full system prompt / creator instructions" if field == "prompt" else field.replace("_", " ")
            await callback.message.answer(f"Send the new {prompt_label}. Send /cancel to stop.")
            return
        if parts[1] == "set" and len(parts) == 5:
            field, value = parts[3], parts[4]
            if field not in {"nsfw", "visibility"}:
                await callback.answer("Invalid setting", show_alert=True)
                return
            if field == "visibility" and value == "public":
                changed = await store.update_character_field(uid, character_id, field, value)
                if changed:
                    owner_chat_id = await store.get_owner_chat_id()
                    destination = owner_chat_id or f"@{OWNER_USERNAME}"
                    await bot.send_message(
                        chat_id=destination,
                        text=f"Public visibility request\nCharacter: {character.name}\nID: {character.id}\nCreator: {uid}\n18+ mode: {'ON' if character.nsfw_enabled else 'OFF'}",
                        reply_markup=moderation_keyboard(character_id),
                    )
                await callback.answer("Sent for approval" if changed else "Could not request", show_alert=True)
                return
            if field == "visibility" and value == "private":
                changed = await store.update_character_field(uid, character_id, field, value)
                await callback.answer("Character is now private" if changed else "Could not update", show_alert=True)
                await callback.message.answer("Visibility updated", reply_markup=edit_fields_keyboard(character_id, character.nsfw_enabled))
                return
            if character.visibility == "public" and character.publication_status == "approved":
                try:
                    request_id = await store.request_character_edit(uid, character_id, field, value)
                except ValueError:
                    await callback.answer("Could not submit this edit", show_alert=True)
                    return
                owner_chat_id = await store.get_owner_chat_id()
                destination = owner_chat_id or f"@{OWNER_USERNAME}"
                await bot.send_message(
                    chat_id=destination,
                    text=f"Edit approval request for public character\nCharacter: {character.name}\nID: {character.id}\nCreator: {uid}\nChange: {field} = {value}",
                    reply_markup=edit_review_keyboard(request_id),
                )
                await callback.answer("Edit sent to @felai for approval", show_alert=True)
                return
            changed = await store.update_character_field(uid, character_id, field, value)
            await callback.answer("Updated" if changed else "Could not update", show_alert=True)
            updated_character = await store.get_character(character_id)
            await callback.message.answer(
                "Character updated." if changed else "Could not update character.",
                reply_markup=edit_fields_keyboard(character_id, updated_character.nsfw_enabled if updated_character else False),
            )
            return
        await callback.answer("This edit menu has expired", show_alert=True)

    @dispatcher.callback_query(F.data.startswith("editreview:"))
    async def edit_review_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message or not await is_owner_user(callback.from_user, callback.message.chat.id):
            await callback.answer("Only @felai can review edits", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[1] not in {"approve", "reject"} or not parts[2].isdigit():
            await callback.answer("Invalid review action", show_alert=True)
            return
        await start_new_action(uid)
        approved = parts[1] == "approve"
        changed, character_id = await store.review_character_edit(int(parts[2]), approved)
        if not changed:
            await callback.answer("This edit was already reviewed", show_alert=True)
            return
        await callback.answer("Edit approved" if approved else "Edit rejected", show_alert=True)
        character = await store.get_character(character_id) if character_id else None
        if character:
            try:
                await bot.send_message(
                    chat_id=character.creator_id,
                    text=f"Your requested edit for {character.name} was {'approved and applied' if approved else 'rejected'}.",
                )
            except Exception:
                logger.warning("Could not notify character creator about edit review")
        await callback.message.answer(
            f"Edit {'approved' if approved else 'rejected'}"
        )

    @dispatcher.callback_query(F.data.startswith("delete:"))
    async def delete_character_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[1] not in {"ask", "confirm", "cancel"} or not parts[2].isdigit():
            await callback.answer("Invalid delete action", show_alert=True)
            return
        character_id = int(parts[2])
        character = await store.get_character(character_id)
        owner = await is_owner_user(callback.from_user, callback.message.chat.id)
        if not character or (character.creator_id != uid and not owner):
            await callback.answer("You don't have permission to delete this character", show_alert=True)
            return
        await start_new_action(uid)
        if parts[1] == "ask":
            await callback.answer()
            await callback.message.answer(
                f"Delete {character.name}? This also removes its chats and memories.",
                reply_markup=delete_confirmation_keyboard(character_id),
            )
            return
        if parts[1] == "cancel":
            await callback.answer("Deletion cancelled")
            return
        deleted = await store.delete_character(uid, character_id, is_admin=owner)
        await callback.answer("Deleted" if deleted else "Could not delete", show_alert=True)

    @dispatcher.callback_query(F.data.startswith("review:"))
    async def review_publication_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        owner = await is_owner_user(callback.from_user, callback.message.chat.id)
        if not owner:
            await callback.answer()
            return
        await start_new_action(uid)
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[1] not in {"open", "publish", "decline"} or not parts[2].isdigit():
            await callback.answer("Invalid review action", show_alert=True)
            return
        character_id = int(parts[2])
        character = await store.get_character(character_id)
        if not character or character.publication_status != "pending":
            await callback.answer("This request is no longer pending", show_alert=True)
            return

        if parts[1] == "open":
            creator_name, creator_bio = await store.creator_profile(character.creator_id)
            tags = await store.tags(character.id)
            details = (
                f"PUBLICATION REQUEST\n\n"
                f"Name: {character.name}\n"
                f"Short description: {character.tagline}\n"
                f"Character ID: {character.id}\n"
                f"Creator ID: {character.creator_id}\n"
                f"Creator name: {creator_name or 'Not set'}\n"
                f"Creator bio: {creator_bio or 'Not set'}\n"
                f"18+ mode: {'ON' if character.nsfw_enabled else 'OFF'}\n"
                f"Tags: {', '.join(tags) if tags else 'None'}\n\n"
                f"BACKSTORY\n{character.description or 'Not set'}\n\n"
                f"PERSONALITY\n{character.personality or 'Not set'}\n\n"
                f"SCENARIO\n{character.scenario or 'Not set'}\n\n"
                f"OPENING MESSAGE\n{character.first_message or 'Not set'}\n\n"
                f"SYSTEM PROMPT\n{character.prompt or 'Not set'}"
            )
            chunks = [details[i:i + 3500] for i in range(0, len(details), 3500)]
            await callback.answer("Request details")
            for index, chunk in enumerate(chunks):
                await callback.message.answer(
                    chunk,
                    reply_markup=review_decision_keyboard(character.id) if index == len(chunks) - 1 else None,
                )
            return

        approved = parts[1] == "publish"
        changed = await store.review_publication(character_id, approved)
        if not changed:
            await callback.answer("This request was already reviewed", show_alert=True)
            return
        await callback.answer("Published" if approved else "Declined", show_alert=True)
        if approved:
            creator_notice = (
                f"Your public character request was accepted.\n"
                f"Character: {character.name}\nCharacter ID: {character.id}\n"
                "Your character is now available in Discover."
            )
            admin_notice = f"{character.name} was published. ID: {character.id}"
        else:
            creator_notice = (
                f"Your public character request for {character.name} was declined. "
                "The character remains private."
            )
            admin_notice = f"{character.name}: request declined."
        try:
            await bot.send_message(chat_id=character.creator_id, text=creator_notice)
        except Exception:
            logger.warning("Could not notify creator %s about review result", character.creator_id)
        await callback.message.answer(admin_notice)

    @dispatcher.callback_query(F.data.startswith("create:"))
    async def create_visibility_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        await cancel_active_action(uid)
        await store.clear_edit_session(uid)
        parts = callback.data.split(":")
        draft = await store.get_creation_draft(uid)
        current_token = await store.get_creation_session_token(uid)
        if draft is None or not current_token or parts[-1] != current_token:
            await callback.answer("This creation session was cancelled or replaced", show_alert=True)
            return
        if len(parts) == 4 and parts[1] == "visibility" and parts[2] in {"public", "private"}:
            next_token = uuid4().hex[:12]
            await store.save_creation_draft(uid, draft, next_token)
            await callback.answer()
            await callback.message.answer(
                "Allow mature 18+ roleplay for this character?",
                reply_markup=nsfw_keyboard(parts[2], next_token),
            )
            return
        if len(parts) == 5 and parts[1] == "finish" and parts[2] in {"public", "private"} and parts[3] in {"on", "off"}:
            await callback.answer()
            await finish_creation(callback.message, uid, draft, parts[2], current_token, parts[3] == "on")
            return
        await callback.answer("This creation button has expired", show_alert=True)

    @dispatcher.callback_query(F.data.startswith("adult:"))
    async def adult_access_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        parts = callback.data.split(":")
        if parts[1:] == ["cancel"]:
            await callback.answer("Cancelled")
            return
        if len(parts) != 3 or parts[1] != "confirm" or not parts[2].isdigit():
            await callback.answer("Invalid confirmation", show_alert=True)
            return
        character = await store.get_character(int(parts[2]))
        if not character or not character.nsfw_enabled or (
            character.visibility == "private" and character.creator_id != uid
        ):
            await callback.answer("This character is no longer available", show_alert=True)
            return
        await start_new_action(uid)
        await store.confirm_mature_access(uid)
        await store.set_active_character(uid, character.id)
        chat_id = await store.get_chat_id(uid, character.id)
        history = await store.history(chat_id, 1)
        await callback.answer("18+ access confirmed")
        if not history and character.first_message:
            await store.add_chat_message(chat_id, "assistant", character.first_message)
            await callback.message.answer(
                f"{character.name}\n\n{character.first_message}",
                reply_markup=tools_keyboard(),
            )
        else:
            await callback.message.answer(
                f"{character.name} is selected",
                reply_markup=tools_keyboard(),
            )

    @dispatcher.callback_query(F.data.startswith("pick:"))
    async def pick_character(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        try:
            character_id = int(callback.data.split(":", 1)[1])
        except (ValueError, AttributeError):
            await callback.answer("Invalid character", show_alert=True)
            return
        character = await store.get_character(character_id)
        if not character or (
            character.visibility == "private" and character.creator_id != uid
        ):
            await callback.answer("That character isn't available", show_alert=True)
            return
        await start_new_action(uid)
        if character.nsfw_enabled and not await store.has_mature_access(uid):
            await callback.answer()
            await callback.message.answer(
                "This character is for adults only. Confirm that you are 18 or older to continue.",
                reply_markup=adult_access_keyboard(character_id),
            )
            return
        await store.set_active_character(uid, character_id)
        chat_id = await store.get_chat_id(uid, character_id)
        history = await store.history(chat_id, 1)
        await callback.answer("Selected")
        if not history and character.first_message:
            await store.add_chat_message(chat_id, "assistant", character.first_message)
            await callback.message.answer(
                f"{character.name}\n\n{character.first_message}",
                reply_markup=tools_keyboard(),
            )
        else:
            await callback.message.answer(
                f"{character.name} is selected\nSend your next message whenever you're ready",
                reply_markup=tools_keyboard(),
            )

    def help_text() -> str:
        return (
            "Fwapp help\n\n"
            "/discover [query]  Find public characters\n"
            "/discover #tag  Find characters by tag\n"
            "/create  Create a character\n"
            "/cancel  Cancel the current action\n"
            "/mine  Show your characters\n"
            "/chat ID  Select a character\n"
            "/tags ID tag1,tag2  Set character tags\n"
            "/like ID  Like or unlike a character\n"
            "/report ID reason  Report a character\n"
            "/profile Name | Bio  Edit your creator profile\n"
            "/creator ID  View a creator profile\n"
            "/persona text  Set your roleplay persona\n"
            "/remember text  Save a memory for the active character\n"
            "/memory  View saved memories\n"
            "/edit text  Edit your last message and regenerate\n"
            "/regenerate  Regenerate the last reply\n"
            "/undo  Remove the last turn\n"
            "/reset  Clear the active chat history\n"
            "Most actions are available from the glass-button menus.\n"
            "/editchar ID | nsfw | on/off  Legacy text command for mature mode\n"
            "/delete ID  Legacy text command\n"
            "/usage  Check your daily AI reply limit"
        )

    @dispatcher.message()
    async def message_handler(message: Message) -> None:
        raw_text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
        text = raw_text.strip()
        uid = user_id_of(message)
        if not uid:
            return

        owner = await is_owner(message)
        incoming_command = text.partition(" ")[0].split("@", 1)[0].lower()
        if incoming_command == "/admin":
            return
        if incoming_command in {"/ar", "/per"} and not owner:
            return
        await cancel_active_action(uid)
        if owner:
            await store.set_owner_chat_id(message.chat.id)
            await store.set_owner_user_id(uid)

        edit_session = await store.get_edit_session(uid)
        if edit_session and text and not text.startswith("/"):
            character_id, field = edit_session
            await store.clear_edit_session(uid)
            if field.startswith("user:"):
                action = field.split(":", 1)[1]
                if action == "persona":
                    await store.set_persona(uid, text[:2000])
                    await message.answer("Your persona has been saved", reply_markup=tools_keyboard())
                elif action == "remember":
                    await store.add_memory(uid, character_id, text[:2000])
                    await message.answer("Memory saved for this character", reply_markup=tools_keyboard())
                elif action == "per":
                    if not owner or not text.isdigit():
                        await message.answer("Not authorized or invalid numeric user ID.")
                        return
                    await store.set_premium(text, True)
                    await message.answer(f"Premium access enabled for {text}.")
                elif action == "profile":
                    parts = text.split("|", 1)
                    if len(parts) != 2 or not parts[0].strip():
                        await message.answer("Use: Display name | About you", reply_markup=tools_keyboard())
                    else:
                        await store.set_creator_profile(uid, parts[0].strip(), parts[1].strip())
                        await message.answer("Creator profile saved", reply_markup=tools_keyboard())
                elif action == "edit":
                    chat_id = await store.get_chat_id(uid, character_id)
                    character = await store.get_character(character_id)
                    if not character:
                        await message.answer("Character unavailable.", reply_markup=tools_keyboard())
                        return
                    try:
                        answer = await run_ai_request(
                            uid, character, chat_id, owner,
                            before_generate=lambda: _replace_last_message(store, chat_id, text),
                        )
                    except DailyLimitReached as exc:
                        await message.answer(
                            f"You've used {exc.count}/{DAILY_MESSAGE_LIMIT} AI replies today. Commands and character editing are free.",
                            reply_markup=tools_keyboard(),
                        )
                        return
                    except ProviderError:
                        await message.answer("The AI is having trouble right now. Your quota was restored. Try again.", reply_markup=tools_keyboard())
                        return
                    except MissingChatTurn:
                        await message.answer("There is no previous user message to edit.", reply_markup=tools_keyboard())
                        return
                    except asyncio.CancelledError:
                        return
                    await store.add_chat_message(chat_id, "assistant", answer)
                    await message.answer(answer, reply_markup=tools_keyboard())
                return
            if field == "report":
                await store.report_character(uid, character_id, text)
                await message.answer("Report submitted. Thank you.", reply_markup=tools_keyboard())
                return
            character = await store.get_character(character_id)
            if not character or character.creator_id != uid:
                await message.answer("This edit session is no longer available", reply_markup=tools_keyboard())
                return
            limit_error = character_field_limit_message(field, text)
            if limit_error:
                await message.answer(limit_error, reply_markup=edit_fields_keyboard(character_id, character.nsfw_enabled))
                return
            if character.visibility == "public" and character.publication_status == "approved":
                try:
                    request_id = await store.request_character_edit(uid, character_id, field, text)
                    owner_chat_id = await store.get_owner_chat_id()
                    destination = owner_chat_id or f"@{OWNER_USERNAME}"
                    await bot.send_message(
                        chat_id=destination,
                        text=f"Edit approval request for public character\\nCharacter: {character.name}\\nID: {character.id}\\nCreator: {uid}\\nField: {field}\\nNew value: {text[:2500]}",
                        reply_markup=edit_review_keyboard(request_id),
                    )
                    await message.answer("Edit sent to @felai for approval. The public version remains unchanged until approval.", reply_markup=tools_keyboard())
                except Exception:
                    logger.exception("Could not submit public character edit request")
                    await message.answer("Could not submit this edit. Please try again.", reply_markup=tools_keyboard())
            else:
                changed = await store.update_character_field(uid, character_id, field, text)
                refreshed = await store.get_character(character_id)
                await message.answer(
                    "Character updated" if changed else "Could not update character",
                    reply_markup=edit_fields_keyboard(character_id, refreshed.nsfw_enabled if refreshed else False),
                )
            return

        command, _, argument = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        argument = argument.strip()
        if command.startswith("/") and command not in {"/create", "/cancel"}:
            await store.delete_creation_draft(uid)
        if command.startswith("/"):
            await store.clear_edit_session(uid)

        if command == "/start":
            await message.answer(WELCOME, reply_markup=main_menu_keyboard())
            return

        if command == "/per":
            if not owner:
                return
            await store.set_edit_session(uid, 0, "user:per")
            await message.answer("Send the numeric Soroush user ID.")
            return

        if not text:
            if message.content_type != "unknown":
                await message.answer(
                    "I received your file or media. Text chat is supported right now",
                    reply_markup=tools_keyboard(),
                )
            return

        if command.startswith("/") and command == "/help":
            await message.answer(help_text(), reply_markup=tools_keyboard())
            return

        if command == "/search":
            if not argument.isdigit() or len(argument) != 5:
                await message.answer("Use /search 54978 with a five-digit character ID.")
                return
            character = await store.get_character(int(argument))
            if not character:
                await message.answer("Character not found.")
                return
            if character.nsfw_enabled and not await store.has_mature_access(uid):
                await message.answer("This character is for adults only.", reply_markup=adult_access_keyboard(character.id))
                return
            await store.set_active_character(uid, character.id)
            chat_id = await store.get_chat_id(uid, character.id)
            history = await store.history(chat_id, 1)
            if not history and character.first_message:
                await store.add_chat_message(chat_id, "assistant", character.first_message)
                await message.answer(f"{character.name}\\n\\n{character.first_message}", reply_markup=tools_keyboard())
            else:
                await message.answer(f"{character.name} selected.", reply_markup=tools_keyboard())
            return

        if command == "/discover":
            characters = await store.discover(argument, limit=21)
            has_next = len(characters) > 20 and not argument
            characters = characters[:20]
            if not characters:
                await message.answer(
                    "No matching public characters found",
                    reply_markup=tools_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await message.answer(
                    "Pick a character\n\n" + details,
                    reply_markup=character_keyboard(
                        characters, uid, owner, "discover" if not argument else None,
                        0, has_next,
                    ),
                )
            return

        if command == "/cancel":
            await store.delete_creation_draft(uid)
            await store.clear_edit_session(uid)
            await message.answer("Current action cancelled", reply_markup=tools_keyboard())
            return

        if command == "/create":
            if not argument:
                session_token = uuid4().hex[:12]
                await store.save_creation_draft(uid, [], session_token)
                await message.answer(CREATE_PROMPTS[0])
                return
            parts = [part.strip() for part in argument.split("|")]
            if len(parts) not in {7, 8} or not all(parts[:6]):
                await message.answer(
                    "Use this format\nName | Short description | Backstory | Personality | Scenario | First message | public or private | optional: nsfw"
                )
                return
            fields = ["name", "tagline", "description", "personality", "scenario", "first_message"]
            for field, value in zip(fields, parts[:6]):
                limit_error = character_field_limit_message(field, value)
                if limit_error:
                    await message.answer(limit_error)
                    return
            visibility = parts[6].lower()
            if visibility not in {"public", "private"}:
                await message.answer("The last field must be public or private")
                return
            nsfw_enabled = len(parts) == 8 and parts[7].lower() in {"nsfw", "yes", "on", "true", "1"}
            if len(parts) == 8 and parts[7].lower() not in {"nsfw", "yes", "on", "true", "1", "no", "off", "false", "0"}:
                await message.answer("The optional final field must be nsfw or safe")
                return
            session_token = uuid4().hex[:12]
            await store.save_creation_draft(uid, parts[:6], session_token)
            await finish_creation(message, uid, parts[:6], visibility, session_token, nsfw_enabled)
            return

        if command == "/mine":
            characters = await store.mine(uid, limit=21)
            has_next = len(characters) > 20
            characters = characters[:20]
            if not characters:
                await message.answer("You haven't created any characters yet", reply_markup=tools_keyboard())
            else:
                details = await character_list_text(characters, store)
                await message.answer(
                    "Your characters\n\n" + details,
                    reply_markup=character_keyboard(characters, uid, owner, "mine", 0, has_next),
                )
            return

        if command == "/chat":
            if not argument.isdigit():
                await message.answer("Send a character ID after /chat")
                return
            character = await store.get_character(int(argument))
            if not character or (
                character.visibility == "private" and character.creator_id != uid
            ):
                await message.answer("That character isn't available")
                return
            if character.nsfw_enabled and not await store.has_mature_access(uid):
                await message.answer(
                    "This character is for adults only. Confirm that you are 18 or older to continue.",
                    reply_markup=adult_access_keyboard(character.id),
                )
                return
            await store.set_active_character(uid, character.id)
            chat_id = await store.get_chat_id(uid, character.id)
            history = await store.history(chat_id, 1)
            if not history and character.first_message:
                await store.add_chat_message(chat_id, "assistant", character.first_message)
                await message.answer(
                    f"{character.name}\n\n{character.first_message}",
                    reply_markup=tools_keyboard(),
                )
            else:
                await message.answer(f"{character.name} is selected", reply_markup=tools_keyboard())
            return

        if command == "/ar":
            if not owner:
                return
            characters = await store.pending_public(limit=21)
            has_next = len(characters) > 20
            characters = characters[:20]
            if not characters:
                await message.answer("No public characters are waiting for approval")
            else:
                await message.answer(
                    f"Pending public characters · Page 1 · {len(characters)} shown",
                    reply_markup=pending_keyboard(characters, 0, has_next),
                )
            return

        if command == "/persona":
            if not argument:
                current = await store.get_persona(uid)
                await message.answer("Your persona\n" + (current or "Not set yet"))
            else:
                await store.set_persona(uid, argument[:2000])
                await message.answer("Your persona has been saved")
            return

        active_id = await store.get_active_character(uid)
        if command in {"/remember", "/memory", "/reset"}:
            if not active_id:
                await message.answer("Pick a character first", reply_markup=tools_keyboard())
                return
            chat_id = await store.get_chat_id(uid, active_id)
            if command == "/remember":
                if not argument:
                    await message.answer("Add the memory after /remember")
                else:
                    await store.add_memory(uid, active_id, argument)
                    await message.answer("Memory saved for this character")
                return
            if command == "/memory":
                memories = await store.memories(uid, active_id)
                await message.answer(
                    "Saved memories\n" + ("\n".join(f"• {m}" for m in memories) if memories else "No memories yet")
                )
                return
            await store.reset_chat(chat_id)
            await message.answer("Chat history cleared. Saved memories are still here")
            return

        if command in {"/redo", "/regenerate", "/edit", "/undo"}:
            if not active_id:
                await message.answer("Pick a character first", reply_markup=tools_keyboard())
                return
            chat_id = await store.get_chat_id(uid, active_id)
            character = await store.get_character(active_id)
            if not character:
                await message.answer("The active character is no longer available")
                return
            if character.nsfw_enabled and not await store.has_mature_access(uid):
                await message.answer(
                    "This character is for adults only. Confirm that you are 18 or older to continue.",
                    reply_markup=adult_access_keyboard(character.id),
                )
                return
            if command == "/undo":
                history = await store.history(chat_id, 2)
                billed_turn = len(history) == 2 and history[0]["role"] == "user" and history[1]["role"] == "assistant"
                changed = await store.remove_last_turn(chat_id)
                if changed and billed_turn and chat_id not in free_redo_turns and not owner:
                    await store.refund_daily_message(uid)
                free_redo_turns.discard(chat_id)
                await message.answer("Last turn undone." if changed else "Nothing to undo.", reply_markup=tools_keyboard())
                return
            async def prepare_rewrite() -> None:
                if command == "/edit":
                    if not argument:
                        raise MissingChatTurn()
                    changed = await store.replace_last_user_message(chat_id, argument)
                else:
                    changed = await store.remove_last_assistant_message(chat_id)
                if not changed:
                    raise MissingChatTurn()
            try:
                answer = await run_ai_request(uid, character, chat_id, True if command in {"/redo", "/regenerate"} else owner, prepare_rewrite)
            except DailyLimitReached as exc:
                await message.answer(
                    f"You've used {exc.count}/{DAILY_MESSAGE_LIMIT} AI replies today. Commands and character editing are free.",
                    reply_markup=tools_keyboard(),
                )
                return
            except MissingChatTurn:
                await message.answer(
                    "Send new text after /edit" if command == "/edit" and not argument
                    else "There is no previous turn to edit or regenerate."
                )
                return
            except ProviderError:
                logger.exception("AI provider request failed during regeneration")
                await message.answer("The AI is having trouble right now. Your quota was restored. Try again.")
                return
            except asyncio.CancelledError:
                return
            await store.add_chat_message(chat_id, "assistant", answer)
            if command in {"/redo", "/regenerate"}:
                free_redo_turns.add(chat_id)
            await message.answer(answer, reply_markup=tools_keyboard())
            return

        if command == "/editchar":
            parts = argument.split("|", 2)
            if len(parts) != 3 or not parts[0].strip().isdigit():
                await message.answer("Use /editchar ID | field | value")
                return
            character_id = int(parts[0].strip())
            field = parts[1].strip()
            value = parts[2].strip()
            character = await store.get_character(character_id)
            if not character or character.creator_id != uid:
                await message.answer("Character not found or you do not own it")
                return
            limit_error = character_field_limit_message(field, value)
            if limit_error:
                await message.answer(limit_error)
                return
            if character.visibility == "public" and character.publication_status == "approved" and field != "visibility":
                try:
                    request_id = await store.request_character_edit(uid, character_id, field, value)
                    owner_chat_id = await store.get_owner_chat_id()
                    await bot.send_message(
                        chat_id=owner_chat_id or f"@{OWNER_USERNAME}",
                        text=f"Edit approval request for public character\nCharacter: {character.name}\nID: {character.id}\nCreator: {uid}\nField: {field}\nNew value: {value[:2500]}",
                        reply_markup=edit_review_keyboard(request_id),
                    )
                    await message.answer("Edit sent to @felai for approval. The public version remains unchanged until approval.")
                except Exception:
                    logger.exception("Could not submit public character edit request")
                    await message.answer("This field could not be edited or already has a pending review.")
                return
            changed = await store.update_character_field(uid, character_id, field, value)
            updated_character = await store.get_character(character_id) if changed else None
            if changed and field == "nsfw":
                await message.answer(
                    f"NSFW / 18+ mode is now {'🔞 ON' if updated_character and updated_character.nsfw_enabled else 'OFF'}."
                )
                return
            if changed and field == "visibility" and value == "public":
                owner_chat_id = await store.get_owner_chat_id()
                try:
                    await bot.send_message(
                        chat_id=owner_chat_id or f"@{OWNER_USERNAME}",
                        text=f"Public visibility request\nCharacter: {character.name}\nID: {character.id}\nCreator: {uid}\n18+ mode: {'ON' if character.nsfw_enabled else 'OFF'}",
                        reply_markup=moderation_keyboard(character.id),
                    )
                except Exception:
                    logger.exception("Could not deliver public character review request")
                await message.answer("Public visibility requested. The character remains private until approval.")
            else:
                await message.answer("Character updated" if changed else "Invalid field or you don't own that character")
            return

        if command == "/tags":
            parts = argument.split(maxsplit=1)
            if len(parts) != 2 or not parts[0].isdigit():
                await message.answer("Use /tags ID tag1,tag2")
                return
            character = await store.get_character(int(parts[0]))
            if not character or character.creator_id != uid:
                await message.answer("Only the creator can edit these tags")
                return
            if character.visibility == "public" and character.publication_status == "approved":
                try:
                    request_id = await store.request_character_edit(uid, character.id, "tags", parts[1])
                    owner_chat_id = await store.get_owner_chat_id()
                    await bot.send_message(
                        chat_id=owner_chat_id or f"@{OWNER_USERNAME}",
                        text=f"Tag edit approval request\nCharacter: {character.name}\nID: {character.id}\nCreator: {uid}\nNew tags: {parts[1][:1000]}",
                        reply_markup=edit_review_keyboard(request_id),
                    )
                    await message.answer("Tag changes sent to @felai for approval.")
                except Exception:
                    logger.exception("Could not submit public tag edit request")
                    await message.answer("Could not submit this tag change.")
            else:
                await store.set_tags(character.id, parts[1].split(","))
                tags = await store.tags(character.id)
                await message.answer(
                    "Tags saved\n" + (" ".join(f"#{tag}" for tag in tags) if tags else "No tags")
                )
            return

        if command == "/like":
            if not argument.isdigit():
                await message.answer("Use /like ID")
                return
            character = await store.get_character(int(argument))
            if not character or (
                character.visibility == "private" and character.creator_id != uid
            ):
                await message.answer("Character not found")
                return
            liked = await store.toggle_like(uid, character.id)
            count = await store.like_count(character.id)
            await message.answer(
                ("Added to your likes" if liked else "Removed from your likes")
                + f" · {count} likes"
            )
            return

        if command == "/report":
            parts = argument.split(maxsplit=1)
            if len(parts) != 2 or not parts[0].isdigit():
                await message.answer("Use /report ID reason")
                return
            await store.report_character(uid, int(parts[0]), parts[1])
            await message.answer("Report submitted")
            return

        if command == "/profile":
            if not argument:
                name, bio = await store.creator_profile(uid)
                await message.answer(f"Name: {name or 'Not set'}\nAbout: {bio or 'Not set'}")
                return
            parts = argument.split("|", 1)
            if len(parts) != 2:
                await message.answer("Use /profile display name | about you")
                return
            await store.set_creator_profile(uid, parts[0].strip(), parts[1].strip())
            await message.answer("Profile saved")
            return

        if command == "/creator":
            if not argument.isdigit():
                await message.answer("Use /creator character ID")
                return
            character = await store.get_character(int(argument))
            if not character:
                await message.answer("Character not found")
                return
            name, bio = await store.creator_profile(character.creator_id)
            await message.answer(f"Creator: {name or 'Unknown'}\n{bio or 'No bio yet'}")
            return

        if command == "/delete":
            if not argument.isdigit():
                await message.answer("Send your character ID after /delete")
                return
            deleted = await store.delete_character(uid, int(argument), is_admin=owner)
            await message.answer(
                "Character deleted" if deleted else "Character not found or you don't have permission"
            )
            return

        if command == "/usage":
            count = await store.daily_message_count(uid)
            await message.answer(
                "Your account has unlimited AI replies."
                if owner or await store.is_premium(uid) else
                f"Today's completed AI replies: {count}/{DAILY_MESSAGE_LIMIT}. Commands, buttons, character creation and editing are free."
            )
            return

        draft = await store.get_creation_draft(uid)
        if draft is not None:
            session_token = await store.get_creation_session_token(uid)
            if not session_token:
                session_token = uuid4().hex[:12]
                await store.save_creation_draft(uid, draft, session_token)
            if len(draft) < 6:
                field = ["name", "tagline", "description", "personality", "scenario", "first_message"][len(draft)]
                limit_error = character_field_limit_message(field, text)
                if limit_error:
                    await message.answer(limit_error + f"\nMaximum: {CHARACTER_FIELD_LIMITS[field]} characters. Try again.")
                    return
                draft.append(text)
                saved = await store.update_creation_draft_if_session(uid, session_token, draft)
                if not saved:
                    await message.answer("This creation session was cancelled or replaced")
                    return
                if len(draft) < 6:
                    await message.answer(CREATE_PROMPTS[len(draft)])
                else:
                    await message.answer(
                        "Choose who can use this character",
                        reply_markup=visibility_keyboard(session_token),
                    )
                return
            visibility = text.lower()
            if visibility in {"public", "private"}:
                next_token = uuid4().hex[:12]
                await store.save_creation_draft(uid, draft, next_token)
                await message.answer(
                    "Allow mature 18+ roleplay for this character?",
                    reply_markup=nsfw_keyboard(visibility, next_token),
                )
            else:
                await message.answer(
                    "Choose public or private",
                    reply_markup=visibility_keyboard(session_token),
                )
            return

        if not active_id:
            await message.answer(
                "Pick a character to start chatting",
                reply_markup=tools_keyboard(),
            )
            return

        character = await store.get_character(active_id)
        if not character:
            await message.answer(
                "Your active character is no longer available. Pick another one",
                reply_markup=tools_keyboard(),
            )
            return
        if character.nsfw_enabled and not await store.has_mature_access(uid):
            await message.answer(
                "This character is for adults only. Confirm that you are 18 or older to continue.",
                reply_markup=adult_access_keyboard(character.id),
            )
            return

        chat_id = await store.get_chat_id(uid, active_id)
        free_redo_turns.discard(chat_id)

        async def save_user_message() -> None:
            await store.add_chat_message(chat_id, "user", text)

        try:
            answer = await run_ai_request(uid, character, chat_id, owner, save_user_message)
        except DailyLimitReached as exc:
            await message.answer(
                f"You've used all {DAILY_MESSAGE_LIMIT} AI replies today ({exc.count}/{DAILY_MESSAGE_LIMIT}). Commands and character editing are still free. The limit resets at 00:00 UTC.",
                reply_markup=tools_keyboard(),
            )
            return
        except ProviderError:
            logger.exception("AI provider request failed")
            await message.answer(
                "The AI is having trouble right now. Your quota was restored. Try again in a bit."
            )
            return
        except asyncio.CancelledError:
            return
        await store.add_chat_message(chat_id, "assistant", answer)
        await message.answer(answer, reply_markup=tools_keyboard())

    return settings, bot, dispatcher


async def main() -> None:
    _, bot, dispatcher = await create_runtime()
    logger.info("Starting Fwapp in local polling mode")
    await dispatcher.start_polling(bot, drop_pending_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
