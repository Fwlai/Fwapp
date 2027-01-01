import asyncio
import logging

from aiosplus import Bot, Dispatcher, F
from aiosplus.types import BotCommand, CallbackQuery, Message
from aiosplus.utils import InlineKeyboardBuilder

from fwapp.character_engine import build_character_prompt
from fwapp.character_store import CharacterStore
from fwapp.config import load_settings
from fwapp.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("fwapp")

OWNER_USERNAME = "felai"
DAILY_MESSAGE_LIMIT = 5

WELCOME = "Hey! Welcome to Fwapp\nPick what you want to do"
PRIVACY_NOTICE = (
    "Quick privacy note\n\n"
    "If you agree, messages you send to this bot will be forwarded to @felai "
    "for moderation and support. This includes message content and your Soroush account identity.\n\n"
    "You can use the bot without sharing your messages. Your choice can be changed anytime with /privacy"
)

CREATE_PROMPTS = [
    "What's the character's name?",
    "Give them a short description",
    "What's their backstory?",
    "How should they act and speak?",
    "What's the current scenario?",
    "Write their opening message",
]


def user_id_of(message: Message) -> str | None:
    user = getattr(message, "from_user", None)
    value = getattr(user, "id", None) if user else None
    return str(value) if value is not None else None


def username_of(message: Message) -> str:
    user = getattr(message, "from_user", None)
    return (getattr(user, "username", None) or "").strip().lstrip("@").lower()


def main_menu_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Discover", callback_data="menu:discover")
    builder.button(text="Create character", callback_data="menu:create")
    builder.button(text="My characters", callback_data="menu:mine")
    builder.button(text="Help", callback_data="menu:help")
    builder.adjust(2, 2)
    return builder.as_markup()


def privacy_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="I agree", callback_data="privacy:agree")
    builder.button(text="Continue without sharing", callback_data="privacy:decline")
    builder.adjust(1)
    return builder.as_markup()


def visibility_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="Public", callback_data="create:public")
    builder.button(text="Private", callback_data="create:private")
    builder.adjust(2)
    return builder.as_markup()


def character_keyboard(characters):
    builder = InlineKeyboardBuilder()
    for character in characters:
        label = f"{character.name} · {character.tagline[:32]}".strip(" ·")
        builder.button(text=label[:64], callback_data=f"pick:{character.id}")
    builder.button(text="Main menu", callback_data="menu:home")
    builder.adjust(1)
    return builder.as_markup()


async def character_list_text(characters, store: CharacterStore) -> str:
    lines = []
    for character in characters:
        tags = await store.tags(character.id)
        tag_text = " ".join(f"#{tag}" for tag in tags)
        suffix = f"  {tag_text}" if tag_text else ""
        lines.append(f"{character.name} · {character.tagline}{suffix}")
    return "\n".join(lines)


async def create_runtime():
    settings = load_settings()
    store = CharacterStore(settings.database_path, settings.database_url)
    await store.initialize()

    provider = OpenAICompatibleProvider(
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
    )
    bot = Bot(token=settings.soroush_bot_token)
    dispatcher = Dispatcher()
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Open the main menu"),
                BotCommand(command="discover", description="Find public characters"),
                BotCommand(command="create", description="Create a character"),
                BotCommand(command="mine", description="Show your characters"),
                BotCommand(command="help", description="Show all commands"),
                BotCommand(command="usage", description="Check your daily message limit"),
                BotCommand(command="privacy", description="Change message sharing settings"),
            ]
        )
    except Exception:
        logger.warning("Could not update the Soroush command menu", exc_info=True)

    async def is_owner(message: Message) -> bool:
        if username_of(message) == OWNER_USERNAME:
            return True
        owner_chat_id = await store.get_owner_chat_id()
        return bool(owner_chat_id and str(message.chat.id) == owner_chat_id)

    async def forward_to_owner(message: Message, uid: str) -> None:
        owner_chat_id = await store.get_owner_chat_id()
        destination = owner_chat_id or f"@{OWNER_USERNAME}"
        user = message.from_user
        sender = getattr(user, "mention", None) or f"user {uid}"
        try:
            await bot.send_message(
                chat_id=destination,
                text=f"New Fwapp message\nFrom: {sender}\nUser ID: {uid}",
            )
            await bot.forward_message(
                chat_id=destination,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
            )
        except Exception:
            logger.exception("Could not forward an opted-in message to the owner")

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

    async def finish_creation(message: Message, uid: str, draft: list[str], visibility: str):
        if len(draft) != 6 or visibility not in {"public", "private"}:
            await message.answer("I couldn't finish that character. Please try /create again")
            return
        character_id = await store.create_character(
            creator_id=uid,
            name=draft[0],
            tagline=draft[1],
            description=draft[2],
            personality=draft[3],
            scenario=draft[4],
            first_message=draft[5],
            visibility=visibility,
        )
        await store.delete_creation_draft(uid)
        await store.set_active_character(uid, character_id)
        chat_id = await store.get_chat_id(uid, character_id)
        await store.add_chat_message(chat_id, "assistant", draft[5])
        await message.answer(
            f"{draft[0]} is ready and selected\nID: {character_id}\nVisibility: {visibility}\n\n{draft[5]}",
            reply_markup=main_menu_keyboard(),
        )

    @dispatcher.callback_query(F.data.startswith("privacy:"))
    async def privacy_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        accepted = callback.data == "privacy:agree"
        await store.set_forwarding_consent(uid, accepted)
        await callback.answer("Saved")
        if callback.message:
            await callback.message.answer(
                "Thanks, message sharing is on" if accepted
                else "No problem, your messages won't be shared",
                reply_markup=main_menu_keyboard(),
            )

    @dispatcher.callback_query(F.data.startswith("menu:"))
    async def menu_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't open that menu", show_alert=True)
            return
        action = callback.data.split(":", 1)[1]
        await callback.answer()
        if action == "home":
            await callback.message.answer(WELCOME, reply_markup=main_menu_keyboard())
        elif action == "discover":
            characters = await store.discover()
            if not characters:
                await callback.message.answer(
                    "No public characters yet. Be the first to create one",
                    reply_markup=main_menu_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await callback.message.answer(
                    "Pick a character\n\n" + details,
                    reply_markup=character_keyboard(characters),
                )
        elif action == "create":
            await store.save_creation_draft(uid, [])
            await callback.message.answer(CREATE_PROMPTS[0])
        elif action == "mine":
            characters = await store.mine(uid)
            if not characters:
                await callback.message.answer(
                    "You haven't created any characters yet",
                    reply_markup=main_menu_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await callback.message.answer(
                    "Your characters\n\n" + details,
                    reply_markup=character_keyboard(characters),
                )
        elif action == "help":
            await callback.message.answer(help_text(), reply_markup=main_menu_keyboard())

    @dispatcher.callback_query(F.data.startswith("create:"))
    async def create_visibility_callback(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid or not callback.message:
            await callback.answer("Couldn't identify your account", show_alert=True)
            return
        visibility = callback.data.split(":", 1)[1]
        draft = await store.get_creation_draft(uid)
        if not draft:
            await callback.answer("Your creation session expired", show_alert=True)
            return
        await callback.answer()
        await finish_creation(callback.message, uid, draft, visibility)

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
        await store.set_active_character(uid, character_id)
        chat_id = await store.get_chat_id(uid, character_id)
        history = await store.history(chat_id, 1)
        await callback.answer("Selected")
        if not history and character.first_message:
            await store.add_chat_message(chat_id, "assistant", character.first_message)
            await callback.message.answer(
                f"{character.name}\n\n{character.first_message}",
                reply_markup=main_menu_keyboard(),
            )
        else:
            await callback.message.answer(
                f"{character.name} is selected\nSend your next message whenever you're ready",
                reply_markup=main_menu_keyboard(),
            )

    def help_text() -> str:
        return (
            "Fwapp help\n\n"
            "/discover [query]  Find public characters\n"
            "/discover #tag  Find characters by tag\n"
            "/create  Create a character\n"
            "/cancel  Cancel character creation\n"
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
            "/delete ID  Delete a character you created\n"
            "/privacy  Change message sharing consent\n"
            "/usage  Check your daily message limit"
        )

    @dispatcher.message()
    async def message_handler(message: Message) -> None:
        raw_text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
        text = raw_text.strip()
        uid = user_id_of(message)
        if not uid:
            return

        owner = await is_owner(message)
        if owner:
            await store.set_owner_chat_id(message.chat.id)

        command, _, argument = text.partition(" ")
        command = command.split("@", 1)[0].lower()
        argument = argument.strip()

        if command == "/start":
            consent = await store.get_forwarding_consent(uid)
            if owner or consent is not None:
                await message.answer(WELCOME, reply_markup=main_menu_keyboard())
            else:
                await message.answer(PRIVACY_NOTICE, reply_markup=privacy_keyboard())
            return

        if command == "/privacy":
            await message.answer(PRIVACY_NOTICE, reply_markup=privacy_keyboard())
            return

        if not owner:
            consent = await store.get_forwarding_consent(uid)
            if consent is None:
                await message.answer(PRIVACY_NOTICE, reply_markup=privacy_keyboard())
                return
            if consent:
                await forward_to_owner(message, uid)

        if not text:
            if message.content_type != "unknown":
                await message.answer(
                    "I received your file or media. Text chat is supported right now",
                    reply_markup=main_menu_keyboard(),
                )
            return

        if command.startswith("/") and command == "/help":
            await message.answer(help_text(), reply_markup=main_menu_keyboard())
            return

        if command == "/discover":
            characters = await store.discover(argument)
            if not characters:
                await message.answer(
                    "No matching public characters found",
                    reply_markup=main_menu_keyboard(),
                )
            else:
                details = await character_list_text(characters, store)
                await message.answer(
                    "Pick a character\n\n" + details,
                    reply_markup=character_keyboard(characters),
                )
            return

        if command == "/cancel":
            await store.delete_creation_draft(uid)
            await message.answer("Character creation cancelled", reply_markup=main_menu_keyboard())
            return

        if command == "/create":
            if not argument:
                await store.save_creation_draft(uid, [])
                await message.answer(CREATE_PROMPTS[0])
                return
            parts = [part.strip() for part in argument.split("|")]
            if len(parts) != 7 or not all(parts[:6]):
                await message.answer(
                    "Use this format\nName | Short description | Backstory | Personality | Scenario | First message | public or private"
                )
                return
            visibility = parts[6].lower()
            if visibility not in {"public", "private"}:
                await message.answer("The last field must be public or private")
                return
            await store.save_creation_draft(uid, parts[:6])
            await finish_creation(message, uid, parts[:6], visibility)
            return

        if command == "/mine":
            characters = await store.mine(uid)
            if not characters:
                await message.answer("You haven't created any characters yet", reply_markup=main_menu_keyboard())
            else:
                details = await character_list_text(characters, store)
                await message.answer(
                    "Your characters\n\n" + details,
                    reply_markup=character_keyboard(characters),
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
            await store.set_active_character(uid, character.id)
            chat_id = await store.get_chat_id(uid, character.id)
            history = await store.history(chat_id, 1)
            if not history and character.first_message:
                await store.add_chat_message(chat_id, "assistant", character.first_message)
                await message.answer(
                    f"{character.name}\n\n{character.first_message}",
                    reply_markup=main_menu_keyboard(),
                )
            else:
                await message.answer(f"{character.name} is selected", reply_markup=main_menu_keyboard())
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
                await message.answer("Pick a character first", reply_markup=main_menu_keyboard())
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

        if command in {"/regenerate", "/edit", "/undo"}:
            if not active_id:
                await message.answer("Pick a character first", reply_markup=main_menu_keyboard())
                return
            chat_id = await store.get_chat_id(uid, active_id)
            character = await store.get_character(active_id)
            if not character:
                await message.answer("The active character is no longer available")
                return
            if command == "/undo":
                changed = await store.remove_last_turn(chat_id)
                await message.answer("Last turn removed" if changed else "Nothing to undo")
                return
            if command == "/edit":
                if not argument:
                    await message.answer("Send the new text after /edit")
                    return
                changed = await store.replace_last_user_message(chat_id, argument)
                if not changed:
                    await message.answer("There is no message to edit")
                    return
            else:
                changed = await store.remove_last_assistant_message(chat_id)
                if not changed:
                    await message.answer("There is no reply to regenerate")
                    return
            try:
                answer = await generate_reply(uid, character, chat_id)
            except ProviderError:
                logger.exception("AI provider request failed during regeneration")
                await message.answer("The AI is having trouble right now. Try again in a bit")
                return
            await store.add_chat_message(chat_id, "assistant", answer)
            await message.answer(answer, reply_markup=main_menu_keyboard())
            return

        if command == "/editchar":
            parts = argument.split("|", 2)
            if len(parts) != 3 or not parts[0].strip().isdigit():
                await message.answer("Use /editchar ID | field | value")
                return
            changed = await store.update_character_field(
                uid, int(parts[0].strip()), parts[1].strip(), parts[2].strip()
            )
            await message.answer(
                "Character updated" if changed else "Invalid field or you don't own that character"
            )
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
            deleted = await store.delete_character(uid, int(argument))
            await message.answer(
                "Character deleted" if deleted else "Character not found or not yours"
            )
            return

        if command == "/usage":
            count = await store.daily_message_count(uid)
            await message.answer(
                f"You've used {count} of {DAILY_MESSAGE_LIMIT} messages today"
                if not owner else "Your account has unlimited messages"
            )
            return

        draft = await store.get_creation_draft(uid)
        if draft is not None:
            if len(draft) < 6:
                draft.append(text[:4000])
                await store.save_creation_draft(uid, draft)
                if len(draft) < 6:
                    await message.answer(CREATE_PROMPTS[len(draft)])
                else:
                    await message.answer(
                        "Choose who can use this character",
                        reply_markup=visibility_keyboard(),
                    )
                return
            visibility = text.lower()
            if visibility in {"public", "private"}:
                await finish_creation(message, uid, draft, visibility)
            else:
                await message.answer(
                    "Choose public or private",
                    reply_markup=visibility_keyboard(),
                )
            return

        if not active_id:
            await message.answer(
                "Pick a character to start chatting",
                reply_markup=main_menu_keyboard(),
            )
            return

        character = await store.get_character(active_id)
        if not character:
            await message.answer(
                "Your active character is no longer available. Pick another one",
                reply_markup=main_menu_keyboard(),
            )
            return

        if not owner:
            allowed, count = await store.consume_daily_message(uid, limit=DAILY_MESSAGE_LIMIT)
            if not allowed:
                await message.answer(
                    "You've used all 5 messages for today\nCome back after UTC midnight",
                    reply_markup=main_menu_keyboard(),
                )
                return

        chat_id = await store.get_chat_id(uid, active_id)
        await store.add_chat_message(chat_id, "user", text)
        try:
            answer = await generate_reply(uid, character, chat_id)
        except ProviderError:
            logger.exception("AI provider request failed")
            await message.answer(
                "The AI is having trouble right now. Your message was saved. Try again in a bit"
            )
            return
        await store.add_chat_message(chat_id, "assistant", answer)
        await message.answer(answer, reply_markup=main_menu_keyboard())

    return settings, bot, dispatcher


async def main() -> None:
    _, bot, dispatcher = await create_runtime()
    logger.info("Starting Fwapp in local polling mode")
    await dispatcher.start_polling(bot, drop_pending_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
