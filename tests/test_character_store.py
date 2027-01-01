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

@pytest.mark.asyncio
async def test_chat_edit_regenerate_reset_and_summary(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Astronaut", "Backstory", "Curious",
        "Station", "Hello", "public",
    )
    chat_id = await store.get_chat_id("user-a", character_id)
    await store.add_chat_message(chat_id, "user", "First version")
    await store.add_chat_message(chat_id, "assistant", "First answer")
    assert await store.replace_last_user_message(chat_id, "Edited version")
    assert await store.history(chat_id) == [{"role": "user", "content": "Edited version"}]

    await store.add_chat_message(chat_id, "assistant", "New answer")
    assert await store.remove_last_assistant_message(chat_id)
    assert await store.history(chat_id) == [{"role": "user", "content": "Edited version"}]

    await store.set_summary(chat_id, "They met at the station.")
    assert await store.get_summary(chat_id) == "They met at the station."
    await store.reset_chat(chat_id)
    assert await store.history(chat_id) == []
    assert await store.get_summary(chat_id) == ""


@pytest.mark.asyncio
async def test_tags_likes_reports_and_creator_profiles(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Astronaut", "Backstory", "Curious",
        "Station", "Hello", "public",
    )
    await store.set_tags(character_id, ["#Sci-Fi", "space", "Sci-Fi"])
    assert await store.tags(character_id) == ["sci-fi", "space"]
    assert [c.id for c in await store.discover("#sci-fi")] == [character_id]
    assert [c.id for c in await store.discover("space")] == [character_id]
    assert await store.toggle_like("user-a", character_id) is True
    assert await store.like_count(character_id) == 1
    assert await store.toggle_like("user-a", character_id) is False
    await store.report_character("user-a", character_id, "Test report")
    await store.set_creator_profile("creator", "MiraMaker", "I write sci-fi.")
    assert await store.creator_profile("creator") == ("MiraMaker", "I write sci-fi.")


@pytest.mark.asyncio
async def test_guided_creation_draft_survives_restart_and_can_be_cleared(tmp_path: Path) -> None:
    path = tmp_path / "fwapp.sqlite3"
    store = CharacterStore(path)
    await store.initialize()

    fields = ["Mira", "Astronaut", "Raised in orbit"]
    await store.save_creation_draft("user-a", fields)

    reopened = CharacterStore(path)
    await reopened.initialize()
    assert await reopened.get_creation_draft("user-a") == fields
    assert await reopened.get_creation_draft("user-b") is None

    await reopened.delete_creation_draft("user-a")
    assert await reopened.get_creation_draft("user-a") is None
