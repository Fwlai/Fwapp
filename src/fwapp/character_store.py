from pathlib import Path
import re
import aiosqlite


from fwapp.character_engine import Character


class _PostgresCursor:
    def __init__(self, connection, query: str, params: tuple):
        self.connection, self.query, self.params = connection, query, params
        self.rowcount, self.lastrowid = -1, None
    async def fetchone(self): return await self.connection.fetchrow(self.query, *self.params)
    async def fetchall(self): return await self.connection.fetch(self.query, *self.params)

class _PostgresConnection:
    def __init__(self, pool): self.pool, self.connection, self.row_factory = pool, None, None
    async def __aenter__(self):
        self.connection = await self.pool.acquire()
        return self
    async def __aexit__(self, exc_type, exc, tb):
        await self.pool.release(self.connection)
        self.connection = None
    async def execute(self, sql: str, parameters=()):
        ignored = sql.lstrip().upper().startswith('INSERT OR IGNORE')
        query = re.sub(r'^INSERT OR IGNORE', 'INSERT', sql.strip(), flags=re.I)
        index = 0
        def replace_placeholder(_match):
            nonlocal index
            index += 1
            return '
        async with self._connect() as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creator_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    tagline TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    personality TEXT NOT NULL,
                    scenario TEXT NOT NULL DEFAULT '',
                    first_message TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'private'
                        CHECK(visibility IN ('private', 'public')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_characters_visibility
                    ON characters(visibility, id);
                CREATE TABLE IF NOT EXISTS character_chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id),
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS character_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(chat_id) REFERENCES character_chats(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_character_messages_chat
                    ON character_messages(chat_id, id);
                CREATE TABLE IF NOT EXISTS user_personas (
                    user_id TEXT PRIMARY KEY,
                    persona TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS active_characters (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS character_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id, content)
                );
                CREATE TABLE IF NOT EXISTS character_creation_drafts (
                    user_id TEXT PRIMARY KEY,
                    fields_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            await db.commit()


    async def save_creation_draft(self, user_id: str, fields: list[str]) -> None:
        import json
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_creation_drafts(user_id,fields_json)
                VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET
                fields_json=excluded.fields_json,updated_at=CURRENT_TIMESTAMP""",
                (user_id, json.dumps(fields, ensure_ascii=False)),
            )
            await db.commit()

    async def get_creation_draft(self, user_id: str) -> list[str] | None:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT fields_json FROM character_creation_drafts WHERE user_id=?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return json.loads(row[0]) if row else None

    async def delete_creation_draft(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_creation_drafts WHERE user_id=?", (user_id,))
            await db.commit()

    def _to_character(self, row) -> Character:
        return Character(
            id=row["id"], creator_id=row["creator_id"], name=row["name"],
            tagline=row["tagline"], description=row["description"],
            personality=row["personality"], scenario=row["scenario"],
            first_message=row["first_message"], visibility=row["visibility"],
        )

    async def create_character(
        self, creator_id: str, name: str, tagline: str, description: str,
        personality: str, scenario: str, first_message: str,
        visibility: str = "private",
    ) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                """INSERT INTO characters
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility)
                VALUES (?,?,?,?,?,?,?,?)""",
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility),
            )
            await db.commit()
            return int(cursor.lastrowid)

    async def get_character(self, character_id: int) -> Character | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM characters WHERE id=?", (character_id,))
            row = await cursor.fetchone()
        return self._to_character(row) if row else None

    async def discover(self, query: str = "", limit: int = 20) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            pattern = f"%{query}%"
            cursor = await db.execute(
                """SELECT * FROM characters WHERE visibility='public'
                AND (name LIKE ? OR tagline LIKE ? OR description LIKE ?)
                ORDER BY id DESC LIMIT ?""",
                (pattern, pattern, pattern, limit),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def mine(self, user_id: str) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE creator_id=? ORDER BY id DESC", (user_id,)
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def delete_character(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM characters WHERE id=? AND creator_id=?", (character_id, user_id)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_chat_id(self, user_id: str, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO character_chats(user_id,character_id) VALUES (?,?)",
                (user_id, character_id),
            )
            cursor = await db.execute(
                "SELECT id FROM character_chats WHERE user_id=? AND character_id=?",
                (user_id, character_id),
            )
            row = await cursor.fetchone()
            await db.commit()
        return int(row[0])

    async def add_chat_message(self, chat_id: int, role: str, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO character_messages(chat_id,role,content) VALUES (?,?,?)",
                (chat_id, role, content),
            )
            await db.commit()

    async def history(self, chat_id: int, limit: int = 24) -> list[dict[str, str]]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT role,content FROM character_messages
                WHERE chat_id=? ORDER BY id DESC LIMIT ?""", (chat_id, limit)
            )
            rows = await cursor.fetchall()
        return [{"role": row[0], "content": row[1]} for row in reversed(rows)]

    async def reset_chat(self, chat_id: int) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_messages WHERE chat_id=?", (chat_id,))
            await db.execute("""CREATE TABLE IF NOT EXISTS chat_summaries (
                chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            await db.execute("DELETE FROM chat_summaries WHERE chat_id=?", (chat_id,))
            await db.commit()

    async def set_active_character(self, user_id: str, character_id: int) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO active_characters(user_id,character_id) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET character_id=excluded.character_id""",
                (user_id, character_id),
            )
            await db.commit()

    async def get_active_character(self, user_id: str) -> int | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id FROM active_characters WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else None

    async def set_persona(self, user_id: str, persona: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO user_personas(user_id,persona) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET persona=excluded.persona""",
                (user_id, persona),
            )
            await db.commit()

    async def get_persona(self, user_id: str) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT persona FROM user_personas WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def add_memory(self, user_id: str, character_id: int, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT OR IGNORE INTO character_memories(user_id,character_id,content)
                VALUES (?,?,?)""", (user_id, character_id, content)
            )
            await db.commit()

    async def memories(self, user_id: str, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT content FROM character_memories
                WHERE user_id=? AND character_id=? ORDER BY id""", (user_id, character_id)
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def get_summary(self, chat_id: int) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT summary FROM chat_summaries WHERE chat_id=?", (chat_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def set_summary(self, chat_id: int, summary: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """CREATE TABLE IF NOT EXISTS chat_summaries (
                    chat_id INTEGER PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            await db.execute(
                """INSERT INTO chat_summaries(chat_id,summary) VALUES (?,?)
                ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary,updated_at=CURRENT_TIMESTAMP""",
                (chat_id, summary),
            )
            await db.commit()

    async def replace_last_user_message(self, chat_id: int, content: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>?", (chat_id, row[0]))
            await db.execute("UPDATE character_messages SET content=? WHERE id=?", (content, row[0]))
            await db.commit()
        return True

    async def remove_last_assistant_message(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE id=?", (row[0],))
            await db.commit()
        return True

    async def remove_last_turn(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>=?", (chat_id, row[0]))
            await db.commit()
        return True

    async def full_history(self, chat_id: int) -> list[dict[str, str]]:
        return await self.history(chat_id, 2000)

    async def set_tags(self, character_id: int, tags: list[str]) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_tags (character_id INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(character_id,tag))")
            await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
            clean = list(dict.fromkeys(t.strip().lower()[:32] for t in tags if t.strip()))[:10]
            await db.executemany("INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)", [(character_id,t) for t in clean])
            await db.commit()

    async def tags(self, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute("SELECT tag FROM character_tags WHERE character_id=? ORDER BY tag", (character_id,))
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def toggle_like(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT 1 FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
            exists = await cursor.fetchone()
            if exists:
                await db.execute("DELETE FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
                liked = False
            else:
                await db.execute("INSERT INTO character_likes(user_id,character_id) VALUES (?,?)", (user_id,character_id))
                liked = True
            await db.commit()
        return liked

    async def like_count(self, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT COUNT(*) FROM character_likes WHERE character_id=?", (character_id,))
            row = await cursor.fetchone()
        return int(row[0])

    async def report_character(self, reporter_id: str, character_id: int, reason: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute("INSERT INTO character_reports(reporter_id,character_id,reason) VALUES (?,?,?)", (reporter_id,character_id,reason[:500]))
            await db.commit()

    async def set_creator_profile(self, user_id: str, display_name: str, bio: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            await db.execute("INSERT INTO creator_profiles(user_id,display_name,bio) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,bio=excluded.bio", (user_id,display_name[:80],bio[:500]))
            await db.commit()

    async def creator_profile(self, user_id: str) -> tuple[str,str]:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            cursor = await db.execute("SELECT display_name,bio FROM creator_profiles WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return (row[0],row[1]) if row else ("","")

    async def update_character_field(self, creator_id: str, character_id: int, field: str, value: str) -> bool:
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "visibility"}
        if field not in allowed or (field == "visibility" and value not in {"public", "private"}):
            return False
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE characters SET {field}=? WHERE id=? AND creator_id=?",
                (value[:4000], character_id, creator_id),
            )
            await db.commit()
        return cursor.rowcount > 0

    async def trim_history(self, chat_id: int, keep_last: int) -> None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep_last),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id<=?", (chat_id, row[0]))
                await db.commit()
 + str(index)
        query = re.sub(r'\\?', replace_placeholder, query)
        query = re.sub(r'\\bLIKE\\b', 'ILIKE', query, flags=re.I)
        if ignored and 'ON CONFLICT' not in query.upper(): query = query.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
        values = tuple(parameters or ())
        if query.lstrip().upper().startswith('SELECT'): return _PostgresCursor(self.connection, query, values)
        if query.lstrip().upper().startswith('INSERT INTO CHARACTERS'):
            cursor = _PostgresCursor(self.connection, query + ' RETURNING id', values)
            row = await cursor.fetchone()
            cursor.lastrowid = row['id'] if row else None
            cursor.rowcount = 1 if row else 0
            return cursor
        status = await self.connection.execute(query, *values)
        match = re.search(r'(\\d+)
        async with self._connect() as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creator_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    tagline TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    personality TEXT NOT NULL,
                    scenario TEXT NOT NULL DEFAULT '',
                    first_message TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'private'
                        CHECK(visibility IN ('private', 'public')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_characters_visibility
                    ON characters(visibility, id);
                CREATE TABLE IF NOT EXISTS character_chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id),
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS character_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(chat_id) REFERENCES character_chats(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_character_messages_chat
                    ON character_messages(chat_id, id);
                CREATE TABLE IF NOT EXISTS user_personas (
                    user_id TEXT PRIMARY KEY,
                    persona TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS active_characters (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS character_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id, content)
                );
                CREATE TABLE IF NOT EXISTS character_creation_drafts (
                    user_id TEXT PRIMARY KEY,
                    fields_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            await db.commit()


    async def save_creation_draft(self, user_id: str, fields: list[str]) -> None:
        import json
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_creation_drafts(user_id,fields_json)
                VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET
                fields_json=excluded.fields_json,updated_at=CURRENT_TIMESTAMP""",
                (user_id, json.dumps(fields, ensure_ascii=False)),
            )
            await db.commit()

    async def get_creation_draft(self, user_id: str) -> list[str] | None:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT fields_json FROM character_creation_drafts WHERE user_id=?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return json.loads(row[0]) if row else None

    async def delete_creation_draft(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_creation_drafts WHERE user_id=?", (user_id,))
            await db.commit()

    def _to_character(self, row) -> Character:
        return Character(
            id=row["id"], creator_id=row["creator_id"], name=row["name"],
            tagline=row["tagline"], description=row["description"],
            personality=row["personality"], scenario=row["scenario"],
            first_message=row["first_message"], visibility=row["visibility"],
        )

    async def create_character(
        self, creator_id: str, name: str, tagline: str, description: str,
        personality: str, scenario: str, first_message: str,
        visibility: str = "private",
    ) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                """INSERT INTO characters
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility)
                VALUES (?,?,?,?,?,?,?,?)""",
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility),
            )
            await db.commit()
            return int(cursor.lastrowid)

    async def get_character(self, character_id: int) -> Character | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM characters WHERE id=?", (character_id,))
            row = await cursor.fetchone()
        return self._to_character(row) if row else None

    async def discover(self, query: str = "", limit: int = 20) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            pattern = f"%{query}%"
            cursor = await db.execute(
                """SELECT * FROM characters WHERE visibility='public'
                AND (name LIKE ? OR tagline LIKE ? OR description LIKE ?)
                ORDER BY id DESC LIMIT ?""",
                (pattern, pattern, pattern, limit),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def mine(self, user_id: str) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE creator_id=? ORDER BY id DESC", (user_id,)
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def delete_character(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM characters WHERE id=? AND creator_id=?", (character_id, user_id)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_chat_id(self, user_id: str, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO character_chats(user_id,character_id) VALUES (?,?)",
                (user_id, character_id),
            )
            cursor = await db.execute(
                "SELECT id FROM character_chats WHERE user_id=? AND character_id=?",
                (user_id, character_id),
            )
            row = await cursor.fetchone()
            await db.commit()
        return int(row[0])

    async def add_chat_message(self, chat_id: int, role: str, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO character_messages(chat_id,role,content) VALUES (?,?,?)",
                (chat_id, role, content),
            )
            await db.commit()

    async def history(self, chat_id: int, limit: int = 24) -> list[dict[str, str]]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT role,content FROM character_messages
                WHERE chat_id=? ORDER BY id DESC LIMIT ?""", (chat_id, limit)
            )
            rows = await cursor.fetchall()
        return [{"role": row[0], "content": row[1]} for row in reversed(rows)]

    async def reset_chat(self, chat_id: int) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_messages WHERE chat_id=?", (chat_id,))
            await db.execute("""CREATE TABLE IF NOT EXISTS chat_summaries (
                chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            await db.execute("DELETE FROM chat_summaries WHERE chat_id=?", (chat_id,))
            await db.commit()

    async def set_active_character(self, user_id: str, character_id: int) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO active_characters(user_id,character_id) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET character_id=excluded.character_id""",
                (user_id, character_id),
            )
            await db.commit()

    async def get_active_character(self, user_id: str) -> int | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id FROM active_characters WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else None

    async def set_persona(self, user_id: str, persona: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO user_personas(user_id,persona) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET persona=excluded.persona""",
                (user_id, persona),
            )
            await db.commit()

    async def get_persona(self, user_id: str) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT persona FROM user_personas WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def add_memory(self, user_id: str, character_id: int, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT OR IGNORE INTO character_memories(user_id,character_id,content)
                VALUES (?,?,?)""", (user_id, character_id, content)
            )
            await db.commit()

    async def memories(self, user_id: str, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT content FROM character_memories
                WHERE user_id=? AND character_id=? ORDER BY id""", (user_id, character_id)
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def get_summary(self, chat_id: int) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT summary FROM chat_summaries WHERE chat_id=?", (chat_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def set_summary(self, chat_id: int, summary: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """CREATE TABLE IF NOT EXISTS chat_summaries (
                    chat_id INTEGER PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            await db.execute(
                """INSERT INTO chat_summaries(chat_id,summary) VALUES (?,?)
                ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary,updated_at=CURRENT_TIMESTAMP""",
                (chat_id, summary),
            )
            await db.commit()

    async def replace_last_user_message(self, chat_id: int, content: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>?", (chat_id, row[0]))
            await db.execute("UPDATE character_messages SET content=? WHERE id=?", (content, row[0]))
            await db.commit()
        return True

    async def remove_last_assistant_message(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE id=?", (row[0],))
            await db.commit()
        return True

    async def remove_last_turn(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>=?", (chat_id, row[0]))
            await db.commit()
        return True

    async def full_history(self, chat_id: int) -> list[dict[str, str]]:
        return await self.history(chat_id, 2000)

    async def set_tags(self, character_id: int, tags: list[str]) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_tags (character_id INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(character_id,tag))")
            await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
            clean = list(dict.fromkeys(t.strip().lower()[:32] for t in tags if t.strip()))[:10]
            await db.executemany("INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)", [(character_id,t) for t in clean])
            await db.commit()

    async def tags(self, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute("SELECT tag FROM character_tags WHERE character_id=? ORDER BY tag", (character_id,))
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def toggle_like(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT 1 FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
            exists = await cursor.fetchone()
            if exists:
                await db.execute("DELETE FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
                liked = False
            else:
                await db.execute("INSERT INTO character_likes(user_id,character_id) VALUES (?,?)", (user_id,character_id))
                liked = True
            await db.commit()
        return liked

    async def like_count(self, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT COUNT(*) FROM character_likes WHERE character_id=?", (character_id,))
            row = await cursor.fetchone()
        return int(row[0])

    async def report_character(self, reporter_id: str, character_id: int, reason: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute("INSERT INTO character_reports(reporter_id,character_id,reason) VALUES (?,?,?)", (reporter_id,character_id,reason[:500]))
            await db.commit()

    async def set_creator_profile(self, user_id: str, display_name: str, bio: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            await db.execute("INSERT INTO creator_profiles(user_id,display_name,bio) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,bio=excluded.bio", (user_id,display_name[:80],bio[:500]))
            await db.commit()

    async def creator_profile(self, user_id: str) -> tuple[str,str]:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            cursor = await db.execute("SELECT display_name,bio FROM creator_profiles WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return (row[0],row[1]) if row else ("","")

    async def update_character_field(self, creator_id: str, character_id: int, field: str, value: str) -> bool:
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "visibility"}
        if field not in allowed or (field == "visibility" and value not in {"public", "private"}):
            return False
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE characters SET {field}=? WHERE id=? AND creator_id=?",
                (value[:4000], character_id, creator_id),
            )
            await db.commit()
        return cursor.rowcount > 0

    async def trim_history(self, chat_id: int, keep_last: int) -> None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep_last),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id<=?", (chat_id, row[0]))
                await db.commit()
, status)
        cursor = _PostgresCursor(self.connection, query, values)
        cursor.rowcount = int(match.group(1)) if match else 0
        return cursor
    async def executemany(self, sql: str, parameters):
        index = 0
        def replace_placeholder(_match):
            nonlocal index
            index += 1
            return '
        async with self._connect() as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creator_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    tagline TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    personality TEXT NOT NULL,
                    scenario TEXT NOT NULL DEFAULT '',
                    first_message TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'private'
                        CHECK(visibility IN ('private', 'public')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_characters_visibility
                    ON characters(visibility, id);
                CREATE TABLE IF NOT EXISTS character_chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id),
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS character_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(chat_id) REFERENCES character_chats(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_character_messages_chat
                    ON character_messages(chat_id, id);
                CREATE TABLE IF NOT EXISTS user_personas (
                    user_id TEXT PRIMARY KEY,
                    persona TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS active_characters (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS character_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id, content)
                );
                CREATE TABLE IF NOT EXISTS character_creation_drafts (
                    user_id TEXT PRIMARY KEY,
                    fields_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            await db.commit()


    async def save_creation_draft(self, user_id: str, fields: list[str]) -> None:
        import json
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_creation_drafts(user_id,fields_json)
                VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET
                fields_json=excluded.fields_json,updated_at=CURRENT_TIMESTAMP""",
                (user_id, json.dumps(fields, ensure_ascii=False)),
            )
            await db.commit()

    async def get_creation_draft(self, user_id: str) -> list[str] | None:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT fields_json FROM character_creation_drafts WHERE user_id=?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return json.loads(row[0]) if row else None

    async def delete_creation_draft(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_creation_drafts WHERE user_id=?", (user_id,))
            await db.commit()

    def _to_character(self, row) -> Character:
        return Character(
            id=row["id"], creator_id=row["creator_id"], name=row["name"],
            tagline=row["tagline"], description=row["description"],
            personality=row["personality"], scenario=row["scenario"],
            first_message=row["first_message"], visibility=row["visibility"],
        )

    async def create_character(
        self, creator_id: str, name: str, tagline: str, description: str,
        personality: str, scenario: str, first_message: str,
        visibility: str = "private",
    ) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                """INSERT INTO characters
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility)
                VALUES (?,?,?,?,?,?,?,?)""",
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility),
            )
            await db.commit()
            return int(cursor.lastrowid)

    async def get_character(self, character_id: int) -> Character | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM characters WHERE id=?", (character_id,))
            row = await cursor.fetchone()
        return self._to_character(row) if row else None

    async def discover(self, query: str = "", limit: int = 20) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            pattern = f"%{query}%"
            cursor = await db.execute(
                """SELECT * FROM characters WHERE visibility='public'
                AND (name LIKE ? OR tagline LIKE ? OR description LIKE ?)
                ORDER BY id DESC LIMIT ?""",
                (pattern, pattern, pattern, limit),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def mine(self, user_id: str) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE creator_id=? ORDER BY id DESC", (user_id,)
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def delete_character(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM characters WHERE id=? AND creator_id=?", (character_id, user_id)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_chat_id(self, user_id: str, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO character_chats(user_id,character_id) VALUES (?,?)",
                (user_id, character_id),
            )
            cursor = await db.execute(
                "SELECT id FROM character_chats WHERE user_id=? AND character_id=?",
                (user_id, character_id),
            )
            row = await cursor.fetchone()
            await db.commit()
        return int(row[0])

    async def add_chat_message(self, chat_id: int, role: str, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO character_messages(chat_id,role,content) VALUES (?,?,?)",
                (chat_id, role, content),
            )
            await db.commit()

    async def history(self, chat_id: int, limit: int = 24) -> list[dict[str, str]]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT role,content FROM character_messages
                WHERE chat_id=? ORDER BY id DESC LIMIT ?""", (chat_id, limit)
            )
            rows = await cursor.fetchall()
        return [{"role": row[0], "content": row[1]} for row in reversed(rows)]

    async def reset_chat(self, chat_id: int) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_messages WHERE chat_id=?", (chat_id,))
            await db.execute("""CREATE TABLE IF NOT EXISTS chat_summaries (
                chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            await db.execute("DELETE FROM chat_summaries WHERE chat_id=?", (chat_id,))
            await db.commit()

    async def set_active_character(self, user_id: str, character_id: int) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO active_characters(user_id,character_id) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET character_id=excluded.character_id""",
                (user_id, character_id),
            )
            await db.commit()

    async def get_active_character(self, user_id: str) -> int | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id FROM active_characters WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else None

    async def set_persona(self, user_id: str, persona: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO user_personas(user_id,persona) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET persona=excluded.persona""",
                (user_id, persona),
            )
            await db.commit()

    async def get_persona(self, user_id: str) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT persona FROM user_personas WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def add_memory(self, user_id: str, character_id: int, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT OR IGNORE INTO character_memories(user_id,character_id,content)
                VALUES (?,?,?)""", (user_id, character_id, content)
            )
            await db.commit()

    async def memories(self, user_id: str, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT content FROM character_memories
                WHERE user_id=? AND character_id=? ORDER BY id""", (user_id, character_id)
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def get_summary(self, chat_id: int) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT summary FROM chat_summaries WHERE chat_id=?", (chat_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def set_summary(self, chat_id: int, summary: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """CREATE TABLE IF NOT EXISTS chat_summaries (
                    chat_id INTEGER PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            await db.execute(
                """INSERT INTO chat_summaries(chat_id,summary) VALUES (?,?)
                ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary,updated_at=CURRENT_TIMESTAMP""",
                (chat_id, summary),
            )
            await db.commit()

    async def replace_last_user_message(self, chat_id: int, content: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>?", (chat_id, row[0]))
            await db.execute("UPDATE character_messages SET content=? WHERE id=?", (content, row[0]))
            await db.commit()
        return True

    async def remove_last_assistant_message(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE id=?", (row[0],))
            await db.commit()
        return True

    async def remove_last_turn(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>=?", (chat_id, row[0]))
            await db.commit()
        return True

    async def full_history(self, chat_id: int) -> list[dict[str, str]]:
        return await self.history(chat_id, 2000)

    async def set_tags(self, character_id: int, tags: list[str]) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_tags (character_id INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(character_id,tag))")
            await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
            clean = list(dict.fromkeys(t.strip().lower()[:32] for t in tags if t.strip()))[:10]
            await db.executemany("INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)", [(character_id,t) for t in clean])
            await db.commit()

    async def tags(self, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute("SELECT tag FROM character_tags WHERE character_id=? ORDER BY tag", (character_id,))
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def toggle_like(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT 1 FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
            exists = await cursor.fetchone()
            if exists:
                await db.execute("DELETE FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
                liked = False
            else:
                await db.execute("INSERT INTO character_likes(user_id,character_id) VALUES (?,?)", (user_id,character_id))
                liked = True
            await db.commit()
        return liked

    async def like_count(self, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT COUNT(*) FROM character_likes WHERE character_id=?", (character_id,))
            row = await cursor.fetchone()
        return int(row[0])

    async def report_character(self, reporter_id: str, character_id: int, reason: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute("INSERT INTO character_reports(reporter_id,character_id,reason) VALUES (?,?,?)", (reporter_id,character_id,reason[:500]))
            await db.commit()

    async def set_creator_profile(self, user_id: str, display_name: str, bio: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            await db.execute("INSERT INTO creator_profiles(user_id,display_name,bio) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,bio=excluded.bio", (user_id,display_name[:80],bio[:500]))
            await db.commit()

    async def creator_profile(self, user_id: str) -> tuple[str,str]:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            cursor = await db.execute("SELECT display_name,bio FROM creator_profiles WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return (row[0],row[1]) if row else ("","")

    async def update_character_field(self, creator_id: str, character_id: int, field: str, value: str) -> bool:
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "visibility"}
        if field not in allowed or (field == "visibility" and value not in {"public", "private"}):
            return False
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE characters SET {field}=? WHERE id=? AND creator_id=?",
                (value[:4000], character_id, creator_id),
            )
            await db.commit()
        return cursor.rowcount > 0

    async def trim_history(self, chat_id: int, keep_last: int) -> None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep_last),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id<=?", (chat_id, row[0]))
                await db.commit()
 + str(index)
        query = re.sub(r'\\?', replace_placeholder, sql.strip())
        ignored = sql.lstrip().upper().startswith('INSERT OR IGNORE')
        query = re.sub(r'^INSERT OR IGNORE', 'INSERT', query, flags=re.I)
        if ignored and 'ON CONFLICT' not in query.upper(): query = query.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
        await self.connection.executemany(query, list(parameters))
    async def executescript(self, _sql: str): return None
    async def commit(self): return None

class CharacterStore:
    def __init__(self, path: Path, database_url: str = ''):
        self.path, self.database_url, self._pool = path, database_url.strip(), None
    def _connect(self):
        if self.database_url:
            if self._pool is None: raise RuntimeError('Supabase PostgreSQL pool has not been initialized')
            return _PostgresConnection(self._pool)
        return aiosqlite.connect(self.path)
    async def initialize(self) -> None:
        if self.database_url:
            import asyncpg
            self._pool = await asyncpg.create_pool(dsn=self.database_url, min_size=1, max_size=5, command_timeout=30, ssl='require')
            async with self._connect() as db:
                cursor = await db.execute('SELECT COUNT(*) FROM characters')
                if await cursor.fetchone() is None: raise RuntimeError('Supabase database check failed')
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connect() as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creator_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    tagline TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    personality TEXT NOT NULL,
                    scenario TEXT NOT NULL DEFAULT '',
                    first_message TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'private'
                        CHECK(visibility IN ('private', 'public')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_characters_visibility
                    ON characters(visibility, id);
                CREATE TABLE IF NOT EXISTS character_chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id),
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS character_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(chat_id) REFERENCES character_chats(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_character_messages_chat
                    ON character_messages(chat_id, id);
                CREATE TABLE IF NOT EXISTS user_personas (
                    user_id TEXT PRIMARY KEY,
                    persona TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS active_characters (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS character_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    character_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, character_id, content)
                );
                CREATE TABLE IF NOT EXISTS character_creation_drafts (
                    user_id TEXT PRIMARY KEY,
                    fields_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            await db.commit()


    async def save_creation_draft(self, user_id: str, fields: list[str]) -> None:
        import json
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_creation_drafts(user_id,fields_json)
                VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET
                fields_json=excluded.fields_json,updated_at=CURRENT_TIMESTAMP""",
                (user_id, json.dumps(fields, ensure_ascii=False)),
            )
            await db.commit()

    async def get_creation_draft(self, user_id: str) -> list[str] | None:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT fields_json FROM character_creation_drafts WHERE user_id=?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return json.loads(row[0]) if row else None

    async def delete_creation_draft(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_creation_drafts WHERE user_id=?", (user_id,))
            await db.commit()

    def _to_character(self, row) -> Character:
        return Character(
            id=row["id"], creator_id=row["creator_id"], name=row["name"],
            tagline=row["tagline"], description=row["description"],
            personality=row["personality"], scenario=row["scenario"],
            first_message=row["first_message"], visibility=row["visibility"],
        )

    async def create_character(
        self, creator_id: str, name: str, tagline: str, description: str,
        personality: str, scenario: str, first_message: str,
        visibility: str = "private",
    ) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                """INSERT INTO characters
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility)
                VALUES (?,?,?,?,?,?,?,?)""",
                (creator_id,name,tagline,description,personality,scenario,first_message,visibility),
            )
            await db.commit()
            return int(cursor.lastrowid)

    async def get_character(self, character_id: int) -> Character | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM characters WHERE id=?", (character_id,))
            row = await cursor.fetchone()
        return self._to_character(row) if row else None

    async def discover(self, query: str = "", limit: int = 20) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            pattern = f"%{query}%"
            cursor = await db.execute(
                """SELECT * FROM characters WHERE visibility='public'
                AND (name LIKE ? OR tagline LIKE ? OR description LIKE ?)
                ORDER BY id DESC LIMIT ?""",
                (pattern, pattern, pattern, limit),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def mine(self, user_id: str) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE creator_id=? ORDER BY id DESC", (user_id,)
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def delete_character(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM characters WHERE id=? AND creator_id=?", (character_id, user_id)
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_chat_id(self, user_id: str, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute(
                "INSERT OR IGNORE INTO character_chats(user_id,character_id) VALUES (?,?)",
                (user_id, character_id),
            )
            cursor = await db.execute(
                "SELECT id FROM character_chats WHERE user_id=? AND character_id=?",
                (user_id, character_id),
            )
            row = await cursor.fetchone()
            await db.commit()
        return int(row[0])

    async def add_chat_message(self, chat_id: int, role: str, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO character_messages(chat_id,role,content) VALUES (?,?,?)",
                (chat_id, role, content),
            )
            await db.commit()

    async def history(self, chat_id: int, limit: int = 24) -> list[dict[str, str]]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT role,content FROM character_messages
                WHERE chat_id=? ORDER BY id DESC LIMIT ?""", (chat_id, limit)
            )
            rows = await cursor.fetchall()
        return [{"role": row[0], "content": row[1]} for row in reversed(rows)]

    async def reset_chat(self, chat_id: int) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_messages WHERE chat_id=?", (chat_id,))
            await db.execute("""CREATE TABLE IF NOT EXISTS chat_summaries (
                chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            await db.execute("DELETE FROM chat_summaries WHERE chat_id=?", (chat_id,))
            await db.commit()

    async def set_active_character(self, user_id: str, character_id: int) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO active_characters(user_id,character_id) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET character_id=excluded.character_id""",
                (user_id, character_id),
            )
            await db.commit()

    async def get_active_character(self, user_id: str) -> int | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id FROM active_characters WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else None

    async def set_persona(self, user_id: str, persona: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO user_personas(user_id,persona) VALUES (?,?)
                ON CONFLICT(user_id) DO UPDATE SET persona=excluded.persona""",
                (user_id, persona),
            )
            await db.commit()

    async def get_persona(self, user_id: str) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT persona FROM user_personas WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def add_memory(self, user_id: str, character_id: int, content: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT OR IGNORE INTO character_memories(user_id,character_id,content)
                VALUES (?,?,?)""", (user_id, character_id, content)
            )
            await db.commit()

    async def memories(self, user_id: str, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute(
                """SELECT content FROM character_memories
                WHERE user_id=? AND character_id=? ORDER BY id""", (user_id, character_id)
            )
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def get_summary(self, chat_id: int) -> str:
        async with self._connect() as db:
            cursor = await db.execute("SELECT summary FROM chat_summaries WHERE chat_id=?", (chat_id,))
            row = await cursor.fetchone()
        return row[0] if row else ""

    async def set_summary(self, chat_id: int, summary: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """CREATE TABLE IF NOT EXISTS chat_summaries (
                    chat_id INTEGER PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            await db.execute(
                """INSERT INTO chat_summaries(chat_id,summary) VALUES (?,?)
                ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary,updated_at=CURRENT_TIMESTAMP""",
                (chat_id, summary),
            )
            await db.commit()

    async def replace_last_user_message(self, chat_id: int, content: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>?", (chat_id, row[0]))
            await db.execute("UPDATE character_messages SET content=? WHERE id=?", (content, row[0]))
            await db.commit()
        return True

    async def remove_last_assistant_message(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE id=?", (row[0],))
            await db.commit()
        return True

    async def remove_last_turn(self, chat_id: int) -> bool:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? AND role='user' ORDER BY id DESC LIMIT 1",
                (chat_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id>=?", (chat_id, row[0]))
            await db.commit()
        return True

    async def full_history(self, chat_id: int) -> list[dict[str, str]]:
        return await self.history(chat_id, 2000)

    async def set_tags(self, character_id: int, tags: list[str]) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_tags (character_id INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(character_id,tag))")
            await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
            clean = list(dict.fromkeys(t.strip().lower()[:32] for t in tags if t.strip()))[:10]
            await db.executemany("INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)", [(character_id,t) for t in clean])
            await db.commit()

    async def tags(self, character_id: int) -> list[str]:
        async with self._connect() as db:
            cursor = await db.execute("SELECT tag FROM character_tags WHERE character_id=? ORDER BY tag", (character_id,))
            rows = await cursor.fetchall()
        return [row[0] for row in rows]

    async def toggle_like(self, user_id: str, character_id: int) -> bool:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT 1 FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
            exists = await cursor.fetchone()
            if exists:
                await db.execute("DELETE FROM character_likes WHERE user_id=? AND character_id=?", (user_id,character_id))
                liked = False
            else:
                await db.execute("INSERT INTO character_likes(user_id,character_id) VALUES (?,?)", (user_id,character_id))
                liked = True
            await db.commit()
        return liked

    async def like_count(self, character_id: int) -> int:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            cursor = await db.execute("SELECT COUNT(*) FROM character_likes WHERE character_id=?", (character_id,))
            row = await cursor.fetchone()
        return int(row[0])

    async def report_character(self, reporter_id: str, character_id: int, reason: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute("INSERT INTO character_reports(reporter_id,character_id,reason) VALUES (?,?,?)", (reporter_id,character_id,reason[:500]))
            await db.commit()

    async def set_creator_profile(self, user_id: str, display_name: str, bio: str) -> None:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            await db.execute("INSERT INTO creator_profiles(user_id,display_name,bio) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,bio=excluded.bio", (user_id,display_name[:80],bio[:500]))
            await db.commit()

    async def creator_profile(self, user_id: str) -> tuple[str,str]:
        async with self._connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS creator_profiles (user_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, bio TEXT NOT NULL)")
            cursor = await db.execute("SELECT display_name,bio FROM creator_profiles WHERE user_id=?", (user_id,))
            row = await cursor.fetchone()
        return (row[0],row[1]) if row else ("","")

    async def update_character_field(self, creator_id: str, character_id: int, field: str, value: str) -> bool:
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "visibility"}
        if field not in allowed or (field == "visibility" and value not in {"public", "private"}):
            return False
        async with self._connect() as db:
            cursor = await db.execute(
                f"UPDATE characters SET {field}=? WHERE id=? AND creator_id=?",
                (value[:4000], character_id, creator_id),
            )
            await db.commit()
        return cursor.rowcount > 0

    async def trim_history(self, chat_id: int, keep_last: int) -> None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT id FROM character_messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep_last),
            )
            row = await cursor.fetchone()
            if row:
                await db.execute("DELETE FROM character_messages WHERE chat_id=? AND id<=?", (chat_id, row[0]))
                await db.commit()
