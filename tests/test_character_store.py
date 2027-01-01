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


@pytest.mark.asyncio
async def test_publication_requires_admin_approval_and_creator_can_delete(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    pending_id = await store.create_character(
        "creator", "Pending Mira", "Astronaut", "Backstory", "Curious",
        "Station", "Hello", "private", publication_status="pending",
    )
    pending = await store.get_character(pending_id)
    assert pending is not None
    assert pending.publication_status == "pending"
    assert pending.visibility == "private"
    assert await store.discover() == []

    assert await store.review_publication(pending_id, approved=True)
    approved = await store.get_character(pending_id)
    assert approved is not None
    assert approved.publication_status == "approved"
    assert approved.visibility == "public"
    assert [item.id for item in await store.discover()] == [pending_id]
    assert not await store.review_publication(pending_id, approved=False)

    assert not await store.delete_character("stranger", pending_id)
    assert await store.delete_character("creator", pending_id)
    assert await store.get_character(pending_id) is None


@pytest.mark.asyncio
async def test_admin_can_delete_any_character_and_public_lists_are_paginated(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    ids = []
    for index in range(25):
        ids.append(await store.create_character(
            "creator", f"Character {index}", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "public",
        ))

    first_page = await store.discover(limit=21)
    second_page = await store.discover(limit=21, offset=20)
    assert [item.id for item in first_page[:20]] == list(reversed(ids))[:20]
    assert [item.id for item in second_page[:20]] == list(reversed(ids))[-5:]

    assert await store.delete_character("admin-user", ids[0], is_admin=True)
    assert await store.get_character(ids[0]) is None


@pytest.mark.asyncio
async def test_creation_session_token_is_replaced_and_removed_with_draft(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    await store.save_creation_draft("user-a", ["Old draft"], "old-session")
    assert await store.get_creation_session_token("user-a") == "old-session"

    await store.save_creation_draft("user-a", ["New draft"], "new-session")
    assert await store.get_creation_draft("user-a") == ["New draft"]
    assert await store.get_creation_session_token("user-a") == "new-session"

    await store.delete_creation_draft("user-a")
    assert await store.get_creation_session_token("user-a") is None


@pytest.mark.asyncio
async def test_existing_character_cannot_be_made_public_without_review(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Astronaut", "Backstory", "Curious",
        "Station", "Hello", "private",
    )

    assert await store.update_character_field("creator", character_id, "visibility", "public")
    character = await store.get_character(character_id)
    assert character is not None
    assert character.visibility == "private"
    assert character.publication_status == "pending"
    assert await store.discover() == []

    assert await store.review_publication(character_id, approved=True)
    character = await store.get_character(character_id)
    assert character is not None
    assert character.visibility == "public"


@pytest.mark.asyncio
async def test_stale_creation_session_cannot_overwrite_or_consume_new_session(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    await store.save_creation_draft("user-a", ["Old"], "old-token")
    await store.save_creation_draft("user-a", ["New"], "new-token")

    assert not await store.update_creation_draft_if_session("user-a", "old-token", ["Stale"])
    assert await store.get_creation_draft("user-a") == ["New"]
    assert await store.consume_creation_draft("user-a", "old-token") is None
    assert await store.get_creation_session_token("user-a") == "new-token"
    assert await store.consume_creation_draft("user-a", "new-token") == ["New"]
    assert await store.get_creation_draft("user-a") is None


@pytest.mark.asyncio
async def test_character_deletion_cleans_related_chat_and_discovery_data(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Astronaut", "Backstory", "Curious",
        "Station", "Hello", "public",
    )
    chat_id = await store.get_chat_id("user-a", character_id)
    await store.add_chat_message(chat_id, "user", "Keep this private")
    await store.set_summary(chat_id, "A summary")
    await store.add_memory("user-a", character_id, "Silver key")
    await store.set_tags(character_id, ["space"])
    await store.toggle_like("user-a", character_id)
    await store.report_character("user-b", character_id, "Test report")
    await store.set_active_character("user-a", character_id)

    assert await store.delete_character("creator", character_id)
    assert await store.get_character(character_id) is None
    async with store._connect() as db:
        for table, column in (
            ("character_chats", "character_id"),
            ("character_memories", "character_id"),
            ("character_tags", "character_id"),
            ("character_likes", "character_id"),
            ("character_reports", "character_id"),
        ):
            cursor = await db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column}=?", (character_id,))
            assert (await cursor.fetchone())[0] == 0
        cursor = await db.execute("SELECT COUNT(*) FROM active_characters WHERE character_id=?", (character_id,))
        assert (await cursor.fetchone())[0] == 0


@pytest.mark.asyncio
async def test_owner_identity_is_persisted_separately_from_owner_chat(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    await store.set_owner_chat_id(100)
    await store.set_owner_user_id("200")
    assert await store.get_owner_chat_id() == "100"
    assert await store.get_owner_user_id() == "200"
