from pathlib import Path

import pytest

from fwapp.character_engine import build_character_prompt
from fwapp.character_store import CharacterLimitReached, CharacterStore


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
    assert {c.id for c in await store.mine("creator")} == {public_id, private_id}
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
async def test_declined_publication_permanently_removes_character_and_related_data(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Declined Mira", "Tagline", "Backstory", "Personality",
        "Scenario", "Hello", "private", publication_status="pending",
    )
    chat_id = await store.get_chat_id("reader", character_id)
    await store.add_chat_message(chat_id, "user", "Temporary chat")
    await store.add_memory("reader", character_id, "Temporary memory")
    await store.set_tags(character_id, ["temporary"])

    assert await store.review_publication(character_id, approved=False)
    assert await store.get_character(character_id) is None
    assert await store.discover() == []
    assert await store.history(chat_id) == []
    assert await store.memories("reader", character_id) == []
    assert await store.tags(character_id) == []
    assert not await store.review_publication(character_id, approved=False)

@pytest.mark.asyncio
async def test_admin_can_delete_any_character_and_public_lists_are_paginated(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    ids = []
    for index in range(25):
        ids.append(await store.create_character(
            f"creator-{index}", f"Character {index}", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "public",
        ))

    first_page = await store.discover(limit=21)
    second_page = await store.discover(limit=21, offset=20)
    assert len(first_page[:20]) == 20
    assert len(second_page) == 5
    assert {item.id for item in first_page[:20]} | {item.id for item in second_page} == set(ids)
    assert not ({item.id for item in first_page[:20]} & {item.id for item in second_page})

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


@pytest.mark.asyncio
async def test_default_model_is_public_pinned_and_protected(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    default_id = await store.ensure_default_character()
    public_id = await store.create_character(
        "creator", "Custom public bot", "A custom character", "Backstory", "Personality",
        "Scenario", "Hello", "public",
    )

    default = await store.get_character(default_id)
    assert default is not None
    assert default.name == "default model"
    assert default.creator_id == "__fwapp_system__"
    assert default.visibility == "public"
    assert default.nsfw_enabled is False
    assert [item.id for item in await store.discover()] == [default_id, public_id]
    assert not await store.delete_character("admin", default_id, is_admin=True)
    assert not await store.update_character_field("__fwapp_system__", default_id, "name", "Renamed")


@pytest.mark.asyncio
async def test_creator_controls_mature_mode_and_adult_access_is_persisted(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mature character", "Adults only", "Backstory", "Personality",
        "Scenario", "Hello", "public", nsfw_enabled=True,
    )
    character = await store.get_character(character_id)
    assert character is not None and character.nsfw_enabled is True

    assert not await store.has_mature_access("reader")
    await store.confirm_mature_access("reader")
    assert await store.has_mature_access("reader")

    assert await store.update_character_field("creator", character_id, "nsfw", "off")
    character = await store.get_character(character_id)
    assert character is not None and character.nsfw_enabled is False
    assert await store.update_character_field("creator", character_id, "nsfw", "on")
    character = await store.get_character(character_id)
    assert character is not None and character.nsfw_enabled is True
    assert not await store.update_character_field("stranger", character_id, "nsfw", "off")


def test_mature_mode_prompt_allows_adult_fiction_without_changing_standard_mode() -> None:
    from fwapp.character_engine import Character

    common = dict(
        id=1, creator_id="creator", name="Mira", tagline="A character",
        description="Backstory", personality="Direct", scenario="A scene",
        first_message="Hello", visibility="public",
    )
    mature = Character(**common, nsfw_enabled=True)
    standard = Character(**common, nsfw_enabled=False)

    mature_prompt = build_character_prompt(mature, "", [], [])[0]["content"]
    standard_prompt = build_character_prompt(standard, "", [], [])[0]["content"]
    assert "MATURE ROLEPLAY MODE" in mature_prompt
    assert "direct, explicit language" in mature_prompt
    assert "STANDARD MODE" in standard_prompt
    assert "MATURE ROLEPLAY MODE" not in standard_prompt


def test_default_model_uses_a_general_assistant_prompt() -> None:
    from fwapp.character_engine import Character

    default = Character(
        id=1, creator_id="__fwapp_system__", name="default model",
        tagline="General assistant", description="Everyday help",
        personality="Helpful", scenario="Normal conversation",
        first_message="Hi", visibility="public",
    )
    prompt = build_character_prompt(default, "", [], [])[0]["content"]
    assert "general-purpose AI assistant" in prompt
    assert "not roleplaying a fictional character" in prompt


@pytest.mark.asyncio
async def test_approved_public_character_edits_wait_for_owner_review(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Public Mira", "Original tagline", "Backstory", "Personality",
        "Scenario", "Hello", "public", publication_status="approved",
    )

    request_id = await store.request_character_edit("creator", character_id, "tagline", "New tagline")
    current = await store.get_character(character_id)
    assert current is not None and current.tagline == "Original tagline"

    with pytest.raises(ValueError):
        await store.request_character_edit("creator", character_id, "name", "Conflicting edit")

    changed, reviewed_id = await store.review_character_edit(request_id, approved=True)
    assert changed and reviewed_id == character_id
    updated = await store.get_character(character_id)
    assert updated is not None and updated.tagline == "New tagline"

    second_request = await store.request_character_edit("creator", character_id, "nsfw", "on")
    changed, reviewed_id = await store.review_character_edit(second_request, approved=False)
    assert changed and reviewed_id == character_id
    unchanged = await store.get_character(character_id)
    assert unchanged is not None and unchanged.nsfw_enabled is False


@pytest.mark.asyncio
async def test_edit_sessions_are_isolated_and_replaceable(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Tagline", "Backstory", "Personality",
        "Scenario", "Hello", "private",
    )
    await store.set_edit_session("creator", character_id, "name")
    assert await store.get_edit_session("creator") == (character_id, "name")
    await store.set_edit_session("creator", character_id, "personality")
    assert await store.get_edit_session("creator") == (character_id, "personality")
    await store.clear_edit_session("creator")
    assert await store.get_edit_session("creator") is None


@pytest.mark.asyncio
async def test_public_character_edits_wait_for_admin_approval(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Original name", "Tagline", "Backstory", "Personality",
        "Scenario", "Opening", "public", publication_status="approved",
    )

    request_id = await store.request_character_edit("creator", character_id, "name", "Proposed name")
    character = await store.get_character(character_id)
    assert character is not None and character.name == "Original name"

    changed, reviewed_character_id = await store.review_character_edit(request_id, approved=True)
    assert changed is True
    assert reviewed_character_id == character_id
    character = await store.get_character(character_id)
    assert character is not None and character.name == "Proposed name"


@pytest.mark.asyncio
async def test_rejected_public_character_edit_does_not_change_character(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Original name", "Tagline", "Backstory", "Personality",
        "Scenario", "Opening", "public", publication_status="approved",
    )

    request_id = await store.request_character_edit("creator", character_id, "tagline", "New tagline")
    changed, _ = await store.review_character_edit(request_id, approved=False)
    assert changed is True
    character = await store.get_character(character_id)
    assert character is not None and character.tagline == "Tagline"


@pytest.mark.asyncio
async def test_public_character_tag_edits_also_require_admin_approval(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        "creator", "Mira", "Tagline", "Backstory", "Personality",
        "Scenario", "Hello", "public", publication_status="approved",
    )
    await store.set_tags(character_id, ["old"])

    request_id = await store.request_character_edit("creator", character_id, "tags", "new, featured")
    assert await store.tags(character_id) == ["old"]

    changed, _ = await store.review_character_edit(request_id, approved=True)
    assert changed
    assert await store.tags(character_id) == ["featured", "new"]


@pytest.mark.asyncio
async def test_character_id_is_five_digits_and_prompt_round_trips(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        creator_id="creator", name="Prompted", tagline="Test",
        description="Backstory", personality="Quiet", scenario="A room",
        first_message="Hello", prompt="Never break character.",
    )
    character = await store.get_character(character_id)
    assert 10000 <= character_id <= 99999
    assert character is not None
    assert character.prompt == "Never break character."


@pytest.mark.asyncio
async def test_legacy_character_id_migration(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    character_id = await store.create_character(
        creator_id="creator", name="Legacy", tagline="Test",
        description="Backstory", personality="Quiet", scenario="A room",
        first_message="Hello",
    )
    await store.get_chat_id("creator", character_id)
    await store.set_active_character("creator", character_id)
    await store.add_memory("creator", character_id, "Keep this memory")
    async with store._connect() as db:
        await db.execute("UPDATE characters SET id=42 WHERE id=?", (character_id,))
        for table in ("character_chats", "active_characters", "character_memories"):
            await db.execute(f"UPDATE {table} SET character_id=42 WHERE character_id=?", (character_id,))
        await db.commit()
    await store.ensure_five_digit_ids()
    async with store._connect() as db:
        cursor = await db.execute("SELECT id FROM characters WHERE name='Legacy'")
        new_id = int((await cursor.fetchone())[0])
        chat_cursor = await db.execute("SELECT character_id FROM character_chats WHERE user_id='creator'")
        active_cursor = await db.execute("SELECT character_id FROM active_characters WHERE user_id='creator'")
        memory_cursor = await db.execute("SELECT character_id FROM character_memories WHERE user_id='creator'")
        chat_character_id = int((await chat_cursor.fetchone())[0])
        active_character_id = int((await active_cursor.fetchone())[0])
        memory_character_id = int((await memory_cursor.fetchone())[0])
    assert 10000 <= new_id <= 99999
    assert chat_character_id == new_id
    assert active_character_id == new_id
    assert memory_character_id == new_id


@pytest.mark.asyncio
async def test_each_creator_can_own_only_three_characters_and_delete_frees_slot(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    ids = []
    for index in range(3):
        ids.append(await store.create_character(
            "creator", f"Character {index}", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private",
        ))

    assert await store.character_count("creator") == 3
    with pytest.raises(CharacterLimitReached):
        await store.create_character(
            "creator", "Fourth", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private",
        )

    assert await store.delete_character("creator", ids[1])
    assert await store.character_count("creator") == 2
    replacement_id = await store.create_character(
        "creator", "Replacement", "Tagline", "Backstory", "Voice",
        "Scenario", "Hello", "private",
    )
    assert await store.character_count("creator") == 3
    assert await store.get_character(replacement_id) is not None
    assert await store.character_count("another-user") == 0


@pytest.mark.asyncio
async def test_system_default_character_does_not_count_toward_user_limit(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()
    await store.ensure_default_character()
    assert await store.character_count("__fwapp_system__") == 0
    assert await store.character_count("creator") == 0




@pytest.mark.asyncio
async def test_public_proposals_have_daily_limit_and_do_not_count_toward_private_limit(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "fwapp.sqlite3")
    await store.initialize()

    assert await store.can_create_character("creator", "public")
    for index in range(3):
        await store.create_character(
            "creator", f"Proposal {index}", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private", publication_status="pending",
        )

    assert not await store.can_create_character("creator", "public")
    assert await store.can_create_character("creator", "private")

    for index in range(3):
        await store.create_character(
            "creator", f"Private {index}", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private",
        )

    assert not await store.can_create_character("creator", "private")
    with pytest.raises(CharacterLimitReached):
        await store.create_character(
            "creator", "Private fourth", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private",
        )
    with pytest.raises(CharacterLimitReached):
        await store.create_character(
            "creator", "Proposal fourth", "Tagline", "Backstory", "Voice",
            "Scenario", "Hello", "private", publication_status="pending",
        )
