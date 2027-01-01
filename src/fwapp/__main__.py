import asyncio
import logging

from aiosplus import Bot, Dispatcher
from aiosplus.filters import CommandStart
from aiosplus.types import Message

from fwapp.config import load_settings
from fwapp.database import Database
from fwapp.providers.openai_compatible import OpenAICompatibleProvider, ProviderError

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("fwapp")

SYSTEM_PROMPT = (
    "You are Fwapp, a helpful AI assistant. Reply in the language used by the user. "
    "You understand Persian and English. Be clear, respectful, and honest. "
    "Do not claim to remember something unless it is present in the supplied memory."
)


def get_user_id(message: Message) -> str | None:
    user = getattr(message, "from_user", None)
    user_id = getattr(user, "id", None) if user else None
    return str(user_id) if user_id is not None else None


async def main() -> None:
    settings = load_settings()
    database = Database(settings.database_path)
    await database.initialize()

    provider = OpenAICompatibleProvider(
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key,
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
    )

    bot = Bot(token=settings.soroush_bot_token)
    dispatcher = Dispatcher()

    @dispatcher.message(CommandStart())
    async def start_handler(message: Message) -> None:
        await message.answer(
            "سلام! من Fwapp هستم، دستیار هوش مصنوعی شما.\n"
            "برای راهنما /help را بفرست."
        )

    @dispatcher.message()
    async def message_handler(message: Message) -> None:
        text = (getattr(message, "text", None) or "").strip()
        user_id = get_user_id(message)
        if not text or not user_id:
            return

        if text.startswith("/"):
            command, _, argument = text.partition(" ")
            command = command.lower()
            argument = argument.strip()

            if command == "/help":
                await message.answer(
                    "دستورات Fwapp:\n"
                    "/start شروع\n"
                    "/help راهنما\n"
                    "/reset پاک‌کردن تاریخچه گفتگو\n"
                    "/memory نمایش حافظه بلندمدت\n"
                    "/remember متن برای ذخیره در حافظه\n"
                    "/forget پاک‌کردن حافظه بلندمدت"
                )
                return
            if command == "/reset":
                await database.reset_history(user_id)
                await message.answer("تاریخچه گفت‌وگو پاک شد.")
                return
            if command == "/remember":
                if not argument:
                    await message.answer("بعد از دستور، چیزی را که باید به خاطر بسپارم بنویس.")
                    return
                await database.add_memory(user_id, argument)
                await message.answer("این مورد در حافظه مخصوص حساب شما ذخیره شد.")
                return
            if command == "/memory":
                memories = await database.get_memories(user_id)
                if not memories:
                    await message.answer("هنوز چیزی در حافظه بلندمدت ذخیره نشده.")
                else:
                    await message.answer("حافظه شما:\n" + "\n".join(
                        f"{index}. {item}" for index, item in enumerate(memories, 1)
                    ))
                return
            if command == "/forget":
                await database.clear_memories(user_id)
                await message.answer("حافظه بلندمدت شما پاک شد.")
                return

        await database.add_message(user_id, "user", text)
        history = await database.get_history(user_id, settings.max_history_messages)
        memories = await database.get_memories(user_id)
        memory_context = ""
        if memories:
            memory_context = "\n\nUser-approved memories:\n" + "\n".join(
                f"- {item}" for item in memories
            )

        prompt = [{"role": "system", "content": SYSTEM_PROMPT + memory_context}, *history]
        try:
            answer = await provider.complete(prompt)
        except ProviderError:
            logger.exception("AI provider failed")
            await message.answer("فعلاً ارتباط با سرویس هوش مصنوعی برقرار نشد. کمی بعد دوباره تلاش کن.")
            return

        await database.add_message(user_id, "assistant", answer)
        await message.answer(answer)

    logger.info("Starting Fwapp polling")
    await dispatcher.start_polling(bot, drop_pending_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
