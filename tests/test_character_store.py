from pathlib import Path

import pytest

from fwapp.character_engine import build_character_prompt
from fwapp.character_store import CharacterStore


@pytest.mark.asyncio
async def test_character_visibility_and_user_isolation(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    private_id = await store.create_character(
        "creator", "Private Mira", "astronaut", "Backstory", "Reserved",
        "Dark station", "Hello", "private",
    )
    public_id = await store.create_character(
        "creator", "Public Mira", "astronaut", "Backstory", "Reserved",
        "Dark station", "Hello", "public",
    )

    assert [c.id for c in await store.discover()] == [public_id]
    assert [c.id for c in await store.mine("creator")] == [public_id, private_id]
    assert await store.get_character(private_id) is not None

    chat_a = await store.get_chat_id("user-a", public_id)
    chat_b = await store.get_chat_id("user-b", public_id)
    await store.add_chat_message(chat_a, "user", "I am here")
    await store.add_memory("user-a", public_id, "The key is silver")

    assert await store.history(chat_a) == [{"role": "user", "content": "I am here"}]
    assert await store.history(chat_b) == []
    assert await store.memories("user-a", public_id) == ["The key is silver"]
    assert await store.memories("user-b", public_id) == []


@pytest.mark.asyncio
async def test_persona_and_character_prompt(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Astronaut", "Raised in orbit", "Quiet and curious",
        "A failing space station", "Who is there?", "private",
    )
    character = await store.get_character(character_id)
    assert character is not None

    await store.set_persona("user-a", "A mechanic named Alex")
    prompt = build_character_prompt(
        character,
        await store.get_persona("user-a"),
        ["The user carries a silver key."],
        [{"role": "user", "content": "I open the hatch."}],
    )

    assert "Mira" in prompt[0]["content"]
    assert "A mechanic named Alex" in prompt[0]["content"]
    assert "silver key" in prompt[0]["content"]
    assert prompt[-1]["content"] == "I open the hatch."
