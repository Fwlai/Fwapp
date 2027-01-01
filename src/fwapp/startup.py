import logging
from typing import Any

logger = logging.getLogger(__name__)


def _chat_id_from_update(update: Any) -> int | str | None:
    event = getattr(update, "event", None)
    if event is None:
        return None

    message = event if getattr(event, "chat", None) is not None else getattr(event, "message", None)
    chat = getattr(message, "chat", None) if message is not None else None
    chat_id = getattr(chat, "id", None) if chat is not None else None
    if chat_id is None and message is not None:
        chat_id = getattr(message, "chat_id", None)
    return chat_id


async def discard_startup_updates(bot: Any, welcome_text: str) -> int | None:
    """Discard messages received while the service was asleep and welcome each chat once."""
    offset: int | None = None
    welcomed_chats: set[int | str] = set()

    while True:
        updates = await bot.get_updates(offset=offset, limit=100, timeout=0)
        if not updates:
            return offset

        new_chats: set[int | str] = set()
        for update in updates:
            update_id = getattr(update, "update_id", None)
            if update_id is None:
                raise RuntimeError("Soroush update did not include update_id")
            offset = int(update_id) + 1

            chat_id = _chat_id_from_update(update)
            if chat_id is not None and chat_id not in welcomed_chats:
                welcomed_chats.add(chat_id)
                new_chats.add(chat_id)

        for chat_id in new_chats:
            try:
                await bot.send_message(chat_id=chat_id, text=welcome_text)
            except Exception:
                logger.exception("Could not send the startup welcome panel to chat %s", chat_id)
