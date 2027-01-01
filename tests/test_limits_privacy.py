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
async def test_forwarding_consent_and_owner_chat_id_persist(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    assert await store.get_forwarding_consent("user-a") is None
    await store.set_forwarding_consent("user-a", True)
    assert await store.get_forwarding_consent("user-a") is True
    await store.set_forwarding_consent("user-a", False)
    assert await store.get_forwarding_consent("user-a") is False

    await store.set_owner_chat_id(123456789)
    assert await store.get_owner_chat_id() == "123456789"
