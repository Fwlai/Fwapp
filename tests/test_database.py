from pathlib import Path

import pytest

from fwapp.database import Database


@pytest.mark.asyncio
async def test_user_data_is_isolated(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.sqlite3")
    await database.initialize()

    await database.add_message("user-a", "user", "hello")
    await database.add_memory("user-a", "likes Persian")

    assert await database.get_history("user-a", 10) == [
        {"role": "user", "content": "hello"}
    ]
    assert await database.get_history("user-b", 10) == []
    assert await database.get_memories("user-a") == ["likes Persian"]
    assert await database.get_memories("user-b") == []


@pytest.mark.asyncio
async def test_reset_and_forget_are_separate(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.sqlite3")
    await database.initialize()

    await database.add_message("user-a", "user", "hello")
    await database.add_memory("user-a", "remember this")

    await database.reset_history("user-a")
    assert await database.get_history("user-a", 10) == []
    assert await database.get_memories("user-a") == ["remember this"]

    await database.clear_memories("user-a")
    assert await database.get_memories("user-a") == []
