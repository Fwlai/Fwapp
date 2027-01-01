import asyncio
import logging
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)


def _message_from_update(update: Any) -> Any | None:
    event = getattr(update, "event", None)
    if event is None:
        return None
    return event if getattr(event, "chat", None) is not None else getattr(event, "message", None)


def _chat_id_from_update(update: Any) -> int | str | None:
    message = _message_from_update(update)
    chat = getattr(message, "chat", None) if message is not None else None
    chat_id = getattr(chat, "id", None) if chat is not None else None
    if chat_id is None and message is not None:
        chat_id = getattr(message, "chat_id", None)
    return chat_id


class WakeGate:
    """Drops pre-start and cold-start webhook updates, welcoming each chat once."""

    def __init__(
        self,
        welcome_text: str,
        grace_seconds: float = 30,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.welcome_text = welcome_text
        self._clock = clock
        self._ready_at = clock() + max(0, grace_seconds)
        self._started_at = int(wall_clock())
        self._welcomed_chats: set[int | str] = set()
        self._lock = asyncio.Lock()

    async def discard_if_waking(self, update: Any, bot: Any) -> bool:
        event = getattr(update, "event", None)
        message = _message_from_update(update)
        is_message_event = getattr(event, "chat", None) is not None
        message_date = None
        if is_message_event and message is not None:
            message_date = getattr(message, "edit_date", None) or getattr(message, "date", None)
        arrived_before_start = (
            isinstance(message_date, (int, float)) and message_date < self._started_at
        )
        received_during_warmup = self._clock() < self._ready_at
        if not arrived_before_start and not received_during_warmup:
            return False

        chat_id = _chat_id_from_update(update)
        if chat_id is not None:
            async with self._lock:
                if chat_id not in self._welcomed_chats:
                    self._welcomed_chats.add(chat_id)
                    try:
                        await bot.send_message(chat_id=chat_id, text=self.welcome_text)
                    except Exception:
                        logger.exception(
                            "Could not send the wake welcome panel to chat %s", chat_id
                        )
        return True
