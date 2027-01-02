from pathlib import Path

import pytest

from fwapp.character_store import CharacterStore


@pytest.mark.asyncio
async def test_daily_limit_resets_by_utc_date(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    for expected in range(1, 6):
        allowed, count = await store.consume_daily_message(
            "user-a", limit=5, usage_date="2027-01-01"
        )
        assert allowed is True
        assert count == expected

    allowed, count = await store.consume_daily_message(
        "user-a", limit=5, usage_date="2027-01-01"
    )
    assert allowed is False
    assert count == 5
    assert await store.daily_message_count("user-a", "2027-01-01") == 5

    allowed, count = await store.consume_daily_message(
        "user-a", limit=5, usage_date="2027-01-02"
    )
    assert allowed is True
    assert count == 1


@pytest.mark.asyncio
async def test_owner_chat_id_persists(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    await store.set_owner_chat_id(123456789)
    assert await store.get_owner_chat_id() == "123456789"


@pytest.mark.asyncio
async def test_failed_ai_request_can_refund_a_reserved_daily_reply(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    for _ in range(5):
        allowed, _ = await store.consume_daily_message("user-a", limit=5, usage_date="2027-01-02")
        assert allowed is True

    await store.refund_daily_message("user-a", usage_date="2027-01-02")
    assert await store.daily_message_count("user-a", "2027-01-02") == 4

    allowed, count = await store.consume_daily_message(
        "user-a", limit=5, usage_date="2027-01-02"
    )
    assert allowed is True
    assert count == 5


@pytest.mark.asyncio
async def test_daily_usage_is_separate_per_user(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    allowed, count = await store.consume_daily_message("user-a", limit=5, usage_date="2027-01-02")
    assert allowed and count == 1
    assert await store.daily_message_count("user-b", "2027-01-02") == 0
