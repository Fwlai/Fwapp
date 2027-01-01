from types import SimpleNamespace

import pytest

from fwapp.startup import discard_startup_updates


def update(update_id: int, chat_id: int):
    message = SimpleNamespace(chat=SimpleNamespace(id=chat_id))
    return SimpleNamespace(update_id=update_id, event=message)


class FakeBot:
    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = []
        self.sent = []

    async def get_updates(self, **kwargs):
        self.calls.append(kwargs)
        return self.batches.pop(0)

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


@pytest.mark.asyncio
async def test_startup_discards_backlog_and_sends_one_welcome_per_chat():
    bot = FakeBot([
        [update(10, 7), update(11, 7), update(12, 9)],
        [update(13, 7), update(14, 9), update(15, 12)],
        [],
    ])

    offset = await discard_startup_updates(bot, "START")

    assert offset == 16
    assert [item["chat_id"] for item in bot.sent] == [7, 9, 12]
    assert all(item["text"] == "START" for item in bot.sent)
    assert [call["offset"] for call in bot.calls] == [None, 13, 16]
    assert all(call["limit"] == 100 and call["timeout"] == 0 for call in bot.calls)


@pytest.mark.asyncio
async def test_startup_with_no_pending_messages_sends_nothing():
    bot = FakeBot([[]])

    offset = await discard_startup_updates(bot, "START")

    assert offset is None
    assert bot.sent == []


@pytest.mark.asyncio
async def test_callback_updates_use_their_message_chat():
    callback_message = SimpleNamespace(chat=SimpleNamespace(id=42))
    callback = SimpleNamespace(message=callback_message)
    bot = FakeBot([[SimpleNamespace(update_id=3, event=callback)], []])

    await discard_startup_updates(bot, "START")

    assert [item["chat_id"] for item in bot.sent] == [42]
