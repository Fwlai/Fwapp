import asyncio
import logging

from aiosplus import Bot, Dispatcher, F
from aiosplus.filters import CommandStart
from aiosplus.types import CallbackQuery, Message
from aiosplus.utils import InlineKeyboardBuilder

from fwapp.character_engine import build_character_prompt
from fwapp.character_store import CharacterStore
from fwapp.config import load_settings
from fwapp.providers.openai_compatible import OpenAICompatibleProvider, ProviderError
from fwapp.startup import discard_startup_updates

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("fwapp")

WELCOME = (
    "به Fwapp خوش اومدی. اینجا می‌تونی با شخصیت‌های هوش مصنوعی گفتگو و نقش‌آفرینی کنی.\n\n"
    "برای دیدن شخصیت‌ها: /discover\n"
    "برای ساخت شخصیت خودت: /create\n"
    "برای راهنما: /help"
)


def user_id_of(message: Message) -> str | None:
    user = getattr(message, "from_user", None)
    value = getattr(user, "id", None) if user else None
    return str(value) if value is not None else None


def character_keyboard(characters):
    builder = InlineKeyboardBuilder()
    for character in characters:
        builder.button(
            text=f"{character.name} · {character.tagline[:35]}",
            callback_data=f"pick:{character.id}",
        )
    builder.adjust(1)
    return builder.as_markup()


async def main() -> None:
    settings = load_settings()
    store = CharacterStore(settings.database_path)
    await store.initialize()

    provider = OpenAICompatibleProvider(
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
    )
    bot = Bot(token=settings.soroush_bot_token)
    dispatcher = Dispatcher()

    async def generate_reply(uid: str, character, chat_id: int) -> str:
        all_history = await store.full_history(chat_id)
        summary = await store.get_summary(chat_id)
        limit = settings.max_history_messages
        if len(all_history) > limit * 2 and len(all_history) % 10 == 0:
            older = all_history[:-limit]
            summary_input = [
                {"role": "system", "content": "Summarize this roleplay history for continuity. Preserve events in order, relationships, emotional changes, important objects, promises and unresolved plot threads. Do not invent details. Be concise."},
                {"role": "user", "content": (summary + "\n\n" if summary else "") + "\n".join(m["role"] + ": " + m["content"] for m in older)},
            ]
            try:
                summary = await provider.complete(summary_input)
                await store.set_summary(chat_id, summary)
                await store.trim_history(chat_id, limit)
            except ProviderError:
                logger.warning("Conversation summarization failed")
        memories = await store.memories(uid, character.id)
        persona = await store.get_persona(uid)
        prompt = build_character_prompt(character, persona, memories, all_history[-limit:], summary)
        return await provider.complete(prompt)

    async def activate_character(user_id: str, character_id: int, reply) -> None:
        character = await store.get_character(character_id)
        if not character:
            await reply("این شخصیت پیدا نشد.")
            return
        if character.visibility == "private" and character.creator_id != user_id:
            await reply("این شخصیت خصوصی است و فقط سازنده‌اش می‌تواند از آن استفاده کند.")
            return
        await store.set_active_character(user_id, character_id)
        chat_id = await store.get_chat_id(user_id, character_id)
        history = await store.history(chat_id, 1)
        if not history and character.first_message:
            await store.add_chat_message(chat_id, "assistant", character.first_message)
            await reply(f"**{character.name}**\n\n{character.first_message}")
        else:
            await reply(f"شخصیت **{character.name}** انتخاب شد. ادامه‌ی گفت‌وگو رو بفرست.")

    @dispatcher.message(CommandStart())
    async def start_handler(message: Message) -> None:
        await message.answer(WELCOME)

    @dispatcher.callback_query(F.data.startswith("pick:"))
    async def pick_character(callback: CallbackQuery) -> None:
        uid = str(callback.from_user.id) if callback.from_user else None
        if not uid:
            await callback.answer("شناسه کاربر دریافت نشد.", show_alert=True)
            return
        try:
            character_id = int(callback.data.split(":", 1)[1])
        except (ValueError, AttributeError):
            await callback.answer("شناسه شخصیت نامعتبر است.", show_alert=True)
            return
        character = await store.get_character(character_id)
        if not character or (character.visibility == "private" and character.creator_id != uid):
            await callback.answer("شخصیت در دسترس نیست.", show_alert=True)
            return
        await store.set_active_character(uid, character_id)
        chat_id = await store.get_chat_id(uid, character_id)
        history = await store.history(chat_id, 1)
        await callback.answer("شخصیت انتخاب شد.")
        if callback.message:
            if not history and character.first_message:
                await store.add_chat_message(chat_id, "assistant", character.first_message)
                await callback.message.answer(f"{character.name}\n\n{character.first_message}")
            else:
                await callback.message.answer(
                    f"شخصیت {character.name} انتخاب شد. می‌تونی ادامه بدی."
                )

    @dispatcher.message()
    async def message_handler(message: Message) -> None:
        text = (getattr(message, "text", None) or "").strip()
        uid = user_id_of(message)
        if not text or not uid:
            return

        if text.startswith("/"):
            command, _, argument = text.partition(" ")
            command, argument = command.lower(), argument.strip()

            if command == "/help":
                await message.answer(
                    "راهنمای Fwapp\n"
                    "/discover [عبارت] جست‌وجوی شخصیت‌های عمومی\n"
                    "/create ساخت شخصیت مرحله‌به‌مرحله\n"
                    "/cancel لغو ساخت شخصیت\n"
                    "/mine شخصیت‌های ساخته‌شده توسط من\n"
                    "/chat شناسه انتخاب شخصیت\n"
                    "/persona متن معرفی خودت برای نقش‌آفرینی\n"
                    "/remember متن ذخیره خاطره برای شخصیت فعال\n"
                    "/memory نمایش خاطرات شخصیت فعال\n"
                    "/reset پاک‌کردن تاریخچه چت شخصیت فعال\n"
                    "/delete شناسه حذف شخصیت خودت\n\n"
                    "قالب ساخت شخصیت، هفت بخش جداشده با | :\n"
                    "نام | معرفی کوتاه | بک‌استوری | شخصیت و لحن | موقعیت فعلی | پیام اول | public یا private"
                )
                return

            if command == "/discover":
                characters = await store.discover(argument)
                if not characters:
                    await message.answer("شخصیت عمومی‌ای پیدا نشد. می‌تونی اولین شخصیت رو بسازی: /create")
                else:
                    await message.answer(
                        "شخصیت‌های پیدا‌شده رو انتخاب کن:",
                        reply_markup=character_keyboard(characters),
                    )
                return

            if command == "/cancel":
                await store.delete_creation_draft(uid)
                await message.answer("فرآیند ساخت شخصیت لغو شد.")
                return

            if command == "/create" and not argument:
                await store.save_creation_draft(uid, [])
                await message.answer("بیایم شخصیتت رو مرحله‌به‌مرحله بسازیم.\n\n"+"اسم شخصیت چیه؟"+"\n\nبرای لغو: /cancel")
                return

            if command == "/create":
                parts = [part.strip() for part in argument.split("|")]
                if len(parts) != 7 or not all(parts[:6]):
                    await message.answer(
                        "برای ساخت شخصیت، هفت بخش را با | جدا کن:\n"
                        "نام | معرفی کوتاه | بک‌استوری | شخصیت و لحن | موقعیت فعلی | پیام اول | public یا private\n\n"
                        "نمونه:\n"
                        "Mira | فضانورد تنها | در ایستگاه مداری بزرگ شده | سرد اما کنجکاو | ایستگاه در حال خاموشی است | صدای قدمی از پشت در می‌آید... | private"
                    )
                    return
                visibility = parts[6].lower()
                if visibility not in {"public", "private"}:
                    await message.answer("بخش آخر باید public یا private باشد.")
                    return
                character_id = await store.create_character(
                    creator_id=uid, name=parts[0], tagline=parts[1],
                    description=parts[2], personality=parts[3],
                    scenario=parts[4], first_message=parts[5], visibility=visibility,
                )
                await store.set_active_character(uid, character_id)
                chat_id = await store.get_chat_id(uid, character_id)
                await store.add_chat_message(chat_id, "assistant", parts[5])
                await message.answer(
                    f"شخصیت «{parts[0]}» ساخته شد و انتخاب شد.\nشناسه: {character_id}\n"
                    f"وضعیت: {visibility}\n\n{parts[5]}"
                )
                return

            if command == "/mine":
                characters = await store.mine(uid)
                if not characters:
                    await message.answer("هنوز شخصیتی نساختی. با /create شروع کن.")
                else:
                    lines = [
                        f"{c.id} · {c.name} ({c.visibility})" for c in characters
                    ]
                    await message.answer("شخصیت‌های تو:\n" + "\n".join(lines))
                return

            if command == "/chat":
                if not argument.isdigit():
                    await message.answer("شناسه شخصیت را بعد از دستور بنویس. مثال: /chat 12")
                    return
                await activate_character(uid, int(argument), message.answer)
                return

            if command == "/persona":
                if not argument:
                    current = await store.get_persona(uid)
                    await message.answer("پرسونای فعلی تو:\n" + (current or "تنظیم نشده"))
                else:
                    await store.set_persona(uid, argument[:2000])
                    await message.answer("پرسونای تو ذخیره شد و در نقش‌آفرینی‌ها استفاده می‌شود.")
                return

            active_id = await store.get_active_character(uid)
            if command in {"/remember", "/memory", "/reset"}:
                if not active_id:
                    await message.answer("اول یک شخصیت انتخاب کن: /discover")
                    return
                chat_id = await store.get_chat_id(uid, active_id)
                if command == "/remember":
                    if not argument:
                        await message.answer("بعد از دستور، خاطره‌ای که باید حفظ شود را بنویس.")
                    else:
                        await store.add_memory(uid, active_id, argument)
                        await message.answer("این خاطره برای همین شخصیت و همین حساب ذخیره شد.")
                    return
                if command == "/memory":
                    memories = await store.memories(uid, active_id)
                    await message.answer(
                        "خاطرات ذخیره‌شده:\n" + ("\n".join(f"• {m}" for m in memories) if memories else "خاطره‌ای ثبت نشده.")
                    )
                    return
                await store.reset_chat(chat_id)
                await message.answer("تاریخچه این گفت‌وگو پاک شد. حافظه‌های ذخیره‌شده باقی ماندند.")
                return

            if command in {"/regenerate", "/edit", "/undo"}:
                active_id = await store.get_active_character(uid)
                if not active_id:
                    await message.answer("اول یک شخصیت انتخاب کن: /discover")
                    return
                chat_id = await store.get_chat_id(uid, active_id)
                character = await store.get_character(active_id)
                if not character:
                    await message.answer("شخصیت فعال پیدا نشد.")
                    return
                if command == "/undo":
                    changed = await store.remove_last_turn(chat_id)
                    await message.answer("آخرین نوبت حذف شد." if changed else "نوبتی برای حذف وجود ندارد.")
                    return
                if command == "/edit":
                    if not argument:
                        await message.answer("متن جدید را بنویس: /edit متن جدید")
                        return
                    changed = await store.replace_last_user_message(chat_id, argument)
                    if not changed:
                        await message.answer("پیامی برای ویرایش وجود ندارد.")
                        return
                else:
                    changed = await store.remove_last_assistant_message(chat_id)
                    if not changed:
                        await message.answer("پاسخی برای بازتولید وجود ندارد.")
                        return
                try:
                    answer = await generate_reply(uid, character, chat_id)
                except ProviderError:
                    logger.exception("AI provider request failed during regeneration")
                    await message.answer("سرویس هوش مصنوعی فعلاً پاسخ نمی‌دهد.")
                    return
                await store.add_chat_message(chat_id, "assistant", answer)
                await message.answer(answer)
                return

            if command == "/editchar":
                parts = argument.split("|", 2)
                if len(parts) != 3 or not parts[0].strip().isdigit():
                    await message.answer("فرمت: /editchar شناسه | فیلد | مقدار")
                    return
                changed = await store.update_character_field(uid, int(parts[0].strip()), parts[1].strip(), parts[2].strip())
                await message.answer("شخصیت ویرایش شد." if changed else "فیلد نامعتبر است یا شخصیت متعلق به تو نیست.")
                return
            if command == "/tags":
                parts = argument.split(maxsplit=1)
                if len(parts) != 2 or not parts[0].isdigit():
                    await message.answer("فرمت: /tags شناسه tag1,tag2")
                    return
                character = await store.get_character(int(parts[0]))
                if not character or character.creator_id != uid:
                    await message.answer("فقط سازنده می‌تواند برچسب‌ها را تغییر دهد.")
                    return
                await store.set_tags(character.id, parts[1].split(","))
                await message.answer("برچسب‌ها ذخیره شدند.")
                return

            if command == "/like":
                if not argument.isdigit():
                    await message.answer("فرمت: /like شناسه")
                    return
                character = await store.get_character(int(argument))
                if not character or (character.visibility == "private" and character.creator_id != uid):
                    await message.answer("شخصیت پیدا نشد.")
                    return
                liked = await store.toggle_like(uid, character.id)
                count = await store.like_count(character.id)
                await message.answer(("پسندیده شد." if liked else "پسند حذف شد.") + f" تعداد: {count}")
                return

            if command == "/report":
                parts = argument.split(maxsplit=1)
                if len(parts) != 2 or not parts[0].isdigit():
                    await message.answer("فرمت: /report شناسه دلیل")
                    return
                await store.report_character(uid, int(parts[0]), parts[1])
                await message.answer("گزارش ثبت شد.")
                return

            if command == "/profile":
                if not argument:
                    name, bio = await store.creator_profile(uid)
                    await message.answer(f"نام: {name or 'تنظیم نشده'}\nدرباره: {bio or 'تنظیم نشده'}")
                    return
                parts = argument.split("|", 1)
                if len(parts) != 2:
                    await message.answer("فرمت: /profile نام نمایشی | درباره من")
                    return
                await store.set_creator_profile(uid, parts[0].strip(), parts[1].strip())
                await message.answer("پروفایل ذخیره شد.")
                return

            if command == "/creator":
                if not argument.isdigit():
                    await message.answer("فرمت: /creator شناسه شخصیت")
                    return
                character = await store.get_character(int(argument))
                if not character:
                    await message.answer("شخصیت پیدا نشد.")
                    return
                name, bio = await store.creator_profile(character.creator_id)
                await message.answer(f"سازنده: {name or 'کاربر'}\n{bio or 'بدون توضیحات'}")
                return

            if command == "/delete":
                if not argument.isdigit():
                    await message.answer("شناسه شخصیت خودت را وارد کن: /delete 12")
                    return
                deleted = await store.delete_character(uid, int(argument))
                await message.answer("شخصیت حذف شد." if deleted else "شخصیت پیدا نشد یا متعلق به تو نیست.")
                return

        draft = await store.get_creation_draft(uid)
        if draft is not None:
            if text.startswith("/"):
                await message.answer("ساخت شخصیت هنوز ادامه دارد. پاسخ مرحله بعد را بفرست یا /cancel را بزن.")
                return
            draft.append(text[:4000])
            if len(draft) < 7:
                await store.save_creation_draft(uid, draft)
                next_prompts = ["اسم شخصیت چیه؟","یک معرفی کوتاه برای شخصیت بنویس.","پیشینه و بک‌استوری شخصیت رو توضیح بده.","شخصیت، رفتار و لحن صحبتش چطوریه؟","سناریو یا موقعیت فعلی داستان چیه؟","اولین پیامی که شخصیت به کاربر می‌گه چیه؟","شخصیت عمومی باشه یا خصوصی؟ فقط بنویس public یا private."]
                await message.answer(next_prompts[len(draft)])
                return
            visibility = draft[6].strip().lower()
            if visibility not in {"public", "private"}:
                draft.pop()
                await store.save_creation_draft(uid, draft)
                await message.answer("فقط public یا private بنویس.")
                return
            character_id = await store.create_character(
                creator_id=uid, name=draft[0], tagline=draft[1],
                description=draft[2], personality=draft[3],
                scenario=draft[4], first_message=draft[5],
                visibility=visibility,
            )
            await store.delete_creation_draft(uid)
            await store.set_active_character(uid, character_id)
            chat_id = await store.get_chat_id(uid, character_id)
            await store.add_chat_message(chat_id, "assistant", draft[5])
            await message.answer(
                f"شخصیت «{draft[0]}» ساخته شد و انتخاب شد.\nشناسه: {character_id}\n"
                f"وضعیت: {visibility}\\n\\n{draft[5]}"
            )
            return

        active_id = await store.get_active_character(uid)
        if not active_id:
            await message.answer("برای شروع، یک شخصیت انتخاب کن: /discover یا شخصیت خودت را با /create بساز.")
            return

        character = await store.get_character(active_id)
        if not character:
            await message.answer("شخصیت فعال دیگر وجود ندارد. دوباره /discover را بزن.")
            return
        chat_id = await store.get_chat_id(uid, active_id)
        await store.add_chat_message(chat_id, "user", text)
        try:
            answer = await generate_reply(uid, character, chat_id)
        except ProviderError:
            logger.exception("AI provider request failed")
            await message.answer("فعلاً سرویس هوش مصنوعی پاسخ نمی‌دهد. پیام تو ذخیره شده؛ کمی بعد دوباره تلاش کن.")
            return
        await store.add_chat_message(chat_id, "assistant", answer)
        await message.answer(answer)

    logger.info("Discarding messages received while Fwapp was asleep")
    next_offset = await discard_startup_updates(bot, WELCOME)
    logger.info("Starting Fwapp polling after startup drain")
    await dispatcher.start_polling(bot, offset=next_offset, drop_pending_updates=False)


if __name__ == "__main__":
    asyncio.run(main())
