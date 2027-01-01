from types import SimpleNamespace

import pytest

from fwapp.startup import WakeGate


def message_update(chat_id: int, date: int | None = None):
    message = SimpleNamespace(chat=SimpleNamespace(id=chat_id), date=date)
    return SimpleNamespace(event=message)


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


@pytest.mark.asyncio
async def test_wake_gate_sends_one_panel_per_chat_and_discards_every_startup_message():
    now = [100.0]
    gate = WakeGate("START", grace_seconds=30, clock=lambda: now[0], wall_clock=lambda: 1000)
    bot = FakeBot()

    assert await gate.discard_if_waking(message_update(7), bot)
    assert await gate.discard_if_waking(message_update(7), bot)
    assert await gate.discard_if_waking(message_update(9), bot)

    assert [item["chat_id"] for item in bot.sent] == [7, 9]
    assert all(item["text"] == "START" for item in bot.sent)

    now[0] = 131.0
    assert not await gate.discard_if_waking(message_update(7), bot)
    assert len(bot.sent) == 2


@pytest.mark.asyncio
async def test_late_delivery_of_an_offline_message_is_still_discarded():
    now = [200.0]
    gate = WakeGate("START", grace_seconds=30, clock=lambda: now[0], wall_clock=lambda: 1000)
    bot = FakeBot()

    assert await gate.discard_if_waking(message_update(7, date=900), bot)
    assert [item["chat_id"] for item in bot.sent] == [7]


@pytest.mark.asyncio
async def test_callback_updates_are_deduplicated_by_their_message_chat():
    now = [1.0]
    gate = WakeGate("START", grace_seconds=10, clock=lambda: now[0], wall_clock=lambda: 1000)
    bot = FakeBot()
    callback = SimpleNamespace(message=SimpleNamespace(chat=SimpleNamespace(id=42)))
    update = SimpleNamespace(event=callback)

    assert await gate.discard_if_waking(update, bot)
    assert await gate.discard_if_waking(update, bot)
    assert [item["chat_id"] for item in bot.sent] == [42]


@pytest.mark.asyncio
async def test_new_callback_on_an_old_message_is_not_mistaken_for_an_offline_message():
    now = [200.0]
    gate = WakeGate("START", grace_seconds=30, clock=lambda: now[0], wall_clock=lambda: 1000)
    bot = FakeBot()
    old_message = SimpleNamespace(chat=SimpleNamespace(id=42), date=100)
    callback = SimpleNamespace(message=old_message)
    update = SimpleNamespace(event=callback)

    assert not await gate.discard_if_waking(update, bot)
    assert bot.sent == []


@pytest.mark.asyncio
async def test_wake_gate_discards_non_message_updates_without_sending_panel():
    gate = WakeGate("START", grace_seconds=10, clock=lambda: 1.0, wall_clock=lambda: 1000)
    bot = FakeBot()

    assert await gate.discard_if_waking(SimpleNamespace(event=None), bot)
    assert bot.sent == []
