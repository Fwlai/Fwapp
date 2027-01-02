from pathlib import Path
import re
import secrets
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
        parts = query.split('?')
        query = parts[0] + ''.join(chr(36) + str(i) + parts[i] for i in range(1, len(parts)))
        query = query.replace(' LIKE ', ' ILIKE ')
        if ignored and 'ON CONFLICT' not in query.upper():
            query = query.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
        values = tuple(parameters or ())
        if query.lstrip().upper().startswith('SELECT'):
            return _PostgresCursor(self.connection, query, values)
        if query.lstrip().upper().startswith(('INSERT INTO CHARACTERS', 'INSERT INTO CHARACTER_EDIT_REQUESTS')):
            cursor = _PostgresCursor(self.connection, query + ' RETURNING id', values)
            row = await cursor.fetchone()
            cursor.lastrowid = row['id'] if row else None
            cursor.rowcount = 1 if row else 0
            return cursor
        status = await self.connection.execute(query, *values)
        count = status.split()[-1]
        cursor = _PostgresCursor(self.connection, query, values)
        cursor.rowcount = int(count) if count.isdigit() else 0
        return cursor
    async def executemany(self, sql: str, parameters):
        query = sql.strip()
        parts = query.split('?')
        query = parts[0] + ''.join(chr(36) + str(i) + parts[i] for i in range(1, len(parts)))
        ignored = sql.lstrip().upper().startswith('INSERT OR IGNORE')
        query = re.sub(r'^INSERT OR IGNORE', 'INSERT', query, flags=re.I)
        if ignored and 'ON CONFLICT' not in query.upper():
            query = query.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
        await self.connection.executemany(query, list(parameters))
    async def executescript(self, _sql: str): return None
    async def commit(self): return None

class CharacterLimitReached(Exception):
    pass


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
                await db.execute("ALTER TABLE characters ADD COLUMN IF NOT EXISTS publication_status TEXT NOT NULL DEFAULT 'approved'")
                await db.execute("ALTER TABLE characters ADD COLUMN IF NOT EXISTS nsfw_enabled BOOLEAN NOT NULL DEFAULT FALSE")
                await db.execute("ALTER TABLE characters ADD COLUMN IF NOT EXISTS prompt TEXT NOT NULL DEFAULT ''")
                await db.execute("ALTER TABLE character_creation_drafts ADD COLUMN IF NOT EXISTS session_token TEXT NOT NULL DEFAULT ''")
                await db.execute("CREATE TABLE IF NOT EXISTS user_mature_access (user_id TEXT PRIMARY KEY, confirmed_at TIMESTAMPTZ NOT NULL DEFAULT now())")
                await db.execute("CREATE TABLE IF NOT EXISTS user_premium_access (user_id TEXT PRIMARY KEY, granted_at TIMESTAMPTZ NOT NULL DEFAULT now())")
                await db.execute("CREATE TABLE IF NOT EXISTS character_edit_sessions (user_id TEXT PRIMARY KEY, character_id BIGINT NOT NULL, field TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
                await db.execute("CREATE TABLE IF NOT EXISTS character_edit_requests (id BIGSERIAL PRIMARY KEY, character_id BIGINT NOT NULL, creator_id TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
                await db.execute("""CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id TEXT NOT NULL,
                    usage_date DATE NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0 CHECK(message_count BETWEEN 0 AND 5),
                    PRIMARY KEY(user_id, usage_date)
                )""")
                await db.execute("""CREATE TABLE IF NOT EXISTS daily_public_proposals (
                    user_id TEXT NOT NULL,
                    proposal_date DATE NOT NULL,
                    proposal_count INTEGER NOT NULL DEFAULT 0 CHECK(proposal_count BETWEEN 0 AND 3),
                    PRIMARY KEY(user_id, proposal_date)
                )""")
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
                    publication_status TEXT NOT NULL DEFAULT 'approved'
                        CHECK(publication_status IN ('pending', 'approved', 'rejected')),
                    nsfw_enabled INTEGER NOT NULL DEFAULT 0 CHECK(nsfw_enabled IN (0, 1)),
                    prompt TEXT NOT NULL DEFAULT '',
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
                CREATE TABLE IF NOT EXISTS daily_public_proposals (
                    user_id TEXT NOT NULL,
                    proposal_date DATE NOT NULL,
                    proposal_count INTEGER NOT NULL DEFAULT 0 CHECK(proposal_count BETWEEN 0 AND 3),
                    PRIMARY KEY(user_id, proposal_date)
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
                    session_token TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS character_edit_sessions (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL,
                    field TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS character_edit_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL,
                    creator_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id TEXT NOT NULL,
                    usage_date TEXT NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0 CHECK(message_count BETWEEN 0 AND 5),
                    PRIMARY KEY(user_id, usage_date)
                );
                CREATE TABLE IF NOT EXISTS user_forwarding_consents (
                    user_id TEXT PRIMARY KEY,
                    consent INTEGER NOT NULL CHECK(consent IN (0, 1)),
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS user_mature_access (
                    user_id TEXT PRIMARY KEY,
                    confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS user_premium_access (
                    user_id TEXT PRIMARY KEY,
                    granted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS character_edit_sessions (
                    user_id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL,
                    field TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS character_edit_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL,
                    creator_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS fwapp_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS character_tags (
                    character_id INTEGER NOT NULL,
                    tag TEXT NOT NULL,
                    PRIMARY KEY(character_id, tag)
                );
            """)
            cursor = await db.execute("PRAGMA table_info(characters)")
            character_columns = {row[1] for row in await cursor.fetchall()}
            if "publication_status" not in character_columns:
                await db.execute("ALTER TABLE characters ADD COLUMN publication_status TEXT NOT NULL DEFAULT 'approved'")
            if "nsfw_enabled" not in character_columns:
                await db.execute("ALTER TABLE characters ADD COLUMN nsfw_enabled INTEGER NOT NULL DEFAULT 0")
            if "prompt" not in character_columns:
                await db.execute("ALTER TABLE characters ADD COLUMN prompt TEXT NOT NULL DEFAULT ''")
            cursor = await db.execute("PRAGMA table_info(character_creation_drafts)")
            draft_columns = {row[1] for row in await cursor.fetchall()}
            if "session_token" not in draft_columns:
                await db.execute("ALTER TABLE character_creation_drafts ADD COLUMN session_token TEXT NOT NULL DEFAULT ''")
            await db.commit()


    async def save_creation_draft(self, user_id: str, fields: list[str], session_token: str = "") -> None:
        import json
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_creation_drafts(user_id,fields_json,session_token)
                VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                fields_json=excluded.fields_json,session_token=excluded.session_token,
                updated_at=CURRENT_TIMESTAMP""",
                (user_id, json.dumps(fields, ensure_ascii=False), session_token),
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

    async def get_creation_session_token(self, user_id: str) -> str | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT session_token FROM character_creation_drafts WHERE user_id=?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return str(row[0]) if row and row[0] else None

    async def update_creation_draft_if_session(
        self, user_id: str, session_token: str, fields: list[str]
    ) -> bool:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                """UPDATE character_creation_drafts
                SET fields_json=?, updated_at=CURRENT_TIMESTAMP
                WHERE user_id=? AND session_token=?""",
                (json.dumps(fields, ensure_ascii=False), user_id, session_token),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def consume_creation_draft(self, user_id: str, session_token: str) -> list[str] | None:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT fields_json FROM character_creation_drafts WHERE user_id=? AND session_token=?",
                (user_id, session_token),
            )
            row = await cursor.fetchone()
            if not row:
                return None
            deleted = await db.execute(
                "DELETE FROM character_creation_drafts WHERE user_id=? AND session_token=?",
                (user_id, session_token),
            )
            if deleted.rowcount == 0:
                return None
            await db.commit()
        return json.loads(row[0])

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
            publication_status=row["publication_status"],
            nsfw_enabled=bool(row["nsfw_enabled"]),
            prompt=row["prompt"] if "prompt" in row.keys() else "",
        )


    async def ensure_five_digit_ids(self) -> None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT id FROM characters ORDER BY id")
            rows = await cursor.fetchall()
            for row in rows:
                old_id = int(row[0])
                if 10000 <= old_id <= 99999:
                    continue
                new_id = 0
                for _ in range(200):
                    candidate = secrets.randbelow(90000) + 10000
                    exists = await db.execute("SELECT id FROM characters WHERE id=?", (candidate,))
                    if not await exists.fetchone():
                        new_id = candidate
                        break
                if not new_id:
                    raise RuntimeError("Could not migrate character to a unique five-digit ID")

                character_cursor = await db.execute("SELECT * FROM characters WHERE id=?", (old_id,))
                character_row = await character_cursor.fetchone()
                if character_row is None:
                    continue
                columns = list(character_row.keys())
                column_sql = ", ".join(columns)
                placeholders = ", ".join("?" for _ in columns)
                values = tuple(character_row[column] for column in columns)

                # Insert the replacement parent first so PostgreSQL foreign keys remain valid.
                await db.execute(
                    f"INSERT INTO characters ({column_sql}) VALUES ({placeholders})",
                    values[:columns.index("id")] + (new_id,) + values[columns.index("id") + 1:],
                )
                for table in ("character_chats", "active_characters", "character_memories", "character_tags", "character_edit_requests", "character_edit_sessions"):
                    await db.execute(f"UPDATE {table} SET character_id=? WHERE character_id=?", (new_id, old_id))
                await db.execute("DELETE FROM characters WHERE id=?", (old_id,))
            await db.commit()

    async def create_character(
        self, creator_id: str, name: str, tagline: str, description: str,
        personality: str, scenario: str, first_message: str,
        visibility: str = "private",
        publication_status: str = "approved",
        nsfw_enabled: bool = False,
        prompt: str = "",
        premium: bool = False,
    ) -> int:
        async with self._connect() as db:
            transaction = None
            try:
                if self.database_url:
                    transaction = db.connection.transaction()
                    await transaction.start()
                    await db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (creator_id,))
                else:
                    await db.execute("BEGIN IMMEDIATE")
                count_cursor = await db.execute(
                    "SELECT COUNT(*) FROM characters WHERE creator_id=? AND visibility='private' AND publication_status!='pending'",
                    (creator_id,),
                )
                character_limit = 10 if premium else 3
                count_row = await count_cursor.fetchone()
                if int(count_row[0] if not hasattr(count_row, "keys") else count_row["count"]) >= character_limit:
                    raise CharacterLimitReached("Private character limit reached.")

                if publication_status == "pending":
                    await db.execute(
                        "DELETE FROM daily_public_proposals WHERE proposal_date < CURRENT_DATE - 30"
                    )
                    proposal_cursor = await db.execute(
                        "SELECT proposal_count FROM daily_public_proposals WHERE user_id=? AND proposal_date=CURRENT_DATE",
                        (creator_id,),
                    )
                    proposal_row = await proposal_cursor.fetchone()
                    proposal_count = int(proposal_row[0] if proposal_row and not hasattr(proposal_row, "keys") else (proposal_row["proposal_count"] if proposal_row else 0))
                    if proposal_count >= 3:
                        raise CharacterLimitReached("Daily public proposal limit reached.")
                    await db.execute(
                        """INSERT INTO daily_public_proposals(user_id, proposal_date, proposal_count)
                        VALUES (?, CURRENT_DATE, 1)
                        ON CONFLICT(user_id, proposal_date)
                        DO UPDATE SET proposal_count=proposal_count+1""",
                        (creator_id,),
                    )

                character_id = 0
                for _ in range(100):
                    candidate = secrets.randbelow(90000) + 10000
                    exists = await db.execute("SELECT id FROM characters WHERE id=?", (candidate,))
                    if not await exists.fetchone():
                        character_id = candidate
                        break
                if not character_id:
                    raise RuntimeError("Could not allocate a unique five-digit character ID")
                await db.execute(
                    """INSERT INTO characters
                    (id,creator_id,name,tagline,description,personality,scenario,first_message,visibility,publication_status,nsfw_enabled,prompt)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (character_id,creator_id,name,tagline,description,personality,scenario,first_message,visibility,publication_status,nsfw_enabled,prompt),
                )
                await db.commit()
                if transaction is not None:
                    await transaction.commit()
                return character_id
            except Exception:
                if transaction is not None:
                    await transaction.rollback()
                else:
                    await db.rollback()
                raise

    async def character_count(self, creator_id: str) -> int:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM characters WHERE creator_id=? AND creator_id!='__fwapp_system__'",
                (creator_id,),
            )
            row = await cursor.fetchone()
        return int(row[0] if not hasattr(row, "keys") else row["count"])


    async def ensure_default_character(self) -> int:
        await self.ensure_five_digit_ids()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id FROM characters WHERE creator_id='__fwapp_system__' LIMIT 1"
            )
            row = await cursor.fetchone()
        if row:
            return int(row["id"] if hasattr(row, "keys") else row[0])
        return await self.create_character(
            creator_id="__fwapp_system__",
            name="default model",
            tagline="A general-purpose assistant for everyday questions",
            description="A helpful, multilingual AI assistant for ordinary daily questions, explanations, ideas and practical tasks.",
            personality="Clear, friendly, thoughtful, direct and honest. Not a fictional roleplay character.",
            scenario="A normal conversation. Help the user with whatever everyday question or task they bring.",
            first_message="Hi! What can I help you with?",
            visibility="public",
            publication_status="approved",
            nsfw_enabled=False,
        )

    async def get_character(self, character_id: int) -> Character | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM characters WHERE id=?", (character_id,))
            row = await cursor.fetchone()
        return self._to_character(row) if row else None

    async def discover(self, query: str = "", limit: int = 20, offset: int = 0) -> list[Character]:
        clean_query = query.strip()
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if clean_query.startswith("#"):
                tag = clean_query[1:].strip().lower()
                cursor = await db.execute(
                    """SELECT c.* FROM characters c
                    JOIN character_tags t ON t.character_id=c.id
                    WHERE c.visibility='public' AND t.tag=?
                    ORDER BY CASE WHEN c.creator_id='__fwapp_system__' THEN 0 ELSE 1 END, c.id DESC LIMIT ? OFFSET ?""",
                    (tag, limit, offset),
                )
            elif clean_query:
                pattern = f"%{clean_query}%"
                cursor = await db.execute(
                    """SELECT c.* FROM characters c WHERE c.visibility='public'
                    AND (c.name LIKE ? OR c.tagline LIKE ? OR c.description LIKE ?
                    OR EXISTS (SELECT 1 FROM character_tags t
                               WHERE t.character_id=c.id AND t.tag LIKE ?))
                    ORDER BY CASE WHEN c.creator_id='__fwapp_system__' THEN 0 ELSE 1 END, c.id DESC LIMIT ? OFFSET ?""",
                    (pattern, pattern, pattern, pattern.lower(), limit, offset),
                )
            else:
                cursor = await db.execute(
                    "SELECT * FROM characters WHERE visibility='public' ORDER BY CASE WHEN creator_id='__fwapp_system__' THEN 0 ELSE 1 END, id DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def mine(self, user_id: str, limit: int = 20, offset: int = 0) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE creator_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                (user_id, limit, offset),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def delete_character(self, user_id: str, character_id: int, is_admin: bool = False) -> bool:
        async with self._connect() as db:
            protected = await db.execute("SELECT id FROM characters WHERE id=? AND creator_id='__fwapp_system__'", (character_id,))
            if await protected.fetchone():
                return False
            if is_admin:
                cursor = await db.execute("SELECT id FROM characters WHERE id=?", (character_id,))
            else:
                cursor = await db.execute(
                    "SELECT id FROM characters WHERE id=? AND creator_id=?", (character_id, user_id)
                )
            if not await cursor.fetchone():
                return False
            await db.execute("CREATE TABLE IF NOT EXISTS character_likes (user_id TEXT NOT NULL, character_id INTEGER NOT NULL, PRIMARY KEY(user_id,character_id))")
            if self.database_url:
                await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id BIGSERIAL PRIMARY KEY, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            else:
                await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute("CREATE TABLE IF NOT EXISTS chat_summaries (chat_id INTEGER PRIMARY KEY, summary TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            await db.execute(
                "DELETE FROM character_messages WHERE chat_id IN (SELECT id FROM character_chats WHERE character_id=?)",
                (character_id,),
            )
            await db.execute(
                "DELETE FROM chat_summaries WHERE chat_id IN (SELECT id FROM character_chats WHERE character_id=?)",
                (character_id,),
            )
            await db.execute("DELETE FROM character_chats WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_memories WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_likes WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_reports WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM active_characters WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_edit_requests WHERE character_id=?", (character_id,))
            await db.execute("DELETE FROM character_edit_sessions WHERE character_id=?", (character_id,))
            cursor = await db.execute("DELETE FROM characters WHERE id=?", (character_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def pending_public(self, limit: int = 20, offset: int = 0) -> list[Character]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE publication_status='pending' ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            )
            rows = await cursor.fetchall()
        return [self._to_character(row) for row in rows]

    async def review_publication(self, character_id: int, approved: bool) -> bool:
        if not approved:
            async with self._connect() as db:
                cursor = await db.execute(
                    "SELECT creator_id FROM characters WHERE id=? AND publication_status='pending'",
                    (character_id,),
                )
                row = await cursor.fetchone()
            if not row:
                return False
            return await self.delete_character(str(row[0]), character_id, is_admin=True)

        async with self._connect() as db:
            cursor = await db.execute(
                "UPDATE characters SET visibility='public', publication_status='approved' "
                "WHERE id=? AND publication_status='pending'",
                (character_id,),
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
            clean = list(dict.fromkeys(t.strip().lstrip("#").lower()[:32] for t in tags if t.strip().lstrip("#")))[:10]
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
            if self.database_url:
                await db.execute("CREATE TABLE IF NOT EXISTS character_reports (id BIGSERIAL PRIMARY KEY, reporter_id TEXT NOT NULL, character_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            else:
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
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "visibility", "nsfw", "tags", "prompt"}
        if field not in allowed or (field == "visibility" and value not in {"public", "private"}) or (field == "nsfw" and value.lower() not in {"on", "off", "true", "false", "yes", "no", "1", "0"}):
            return False
        async with self._connect() as db:
            protected = await db.execute(
                "SELECT id FROM characters WHERE id=? AND creator_id='__fwapp_system__'",
                (character_id,),
            )
            if await protected.fetchone():
                return False
            if field == "nsfw":
                cursor = await db.execute(
                    "UPDATE characters SET nsfw_enabled=? WHERE id=? AND creator_id=? AND creator_id!='__fwapp_system__'",
                    (value.lower() in {"on", "true", "yes", "1"}, character_id, creator_id),
                )
            elif field == "tags":
                await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
                clean = list(dict.fromkeys(t.strip().lstrip("#").lower()[:32] for t in value.split(",") if t.strip().lstrip("#")))[:10]
                await db.executemany("INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)", [(character_id, tag) for tag in clean])
                cursor = await db.execute("SELECT id FROM characters WHERE id=? AND creator_id=?", (character_id, creator_id))
            elif field == "visibility":
                if value == "public":
                    cursor = await db.execute(
                        "UPDATE characters SET visibility='private', publication_status='pending' WHERE id=? AND creator_id=?",
                        (character_id, creator_id),
                    )
                else:
                    cursor = await db.execute(
                        "UPDATE characters SET visibility='private', publication_status='approved' WHERE id=? AND creator_id=?",
                        (character_id, creator_id),
                    )
            else:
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

    async def consume_daily_message(
        self, user_id: str, limit: int = 5, usage_date: str | None = None
    ) -> tuple[bool, int]:
        from datetime import datetime, timezone

        day = usage_date or datetime.now(timezone.utc).date().isoformat()
        if self.database_url:
            async with self._pool.acquire() as connection:
                row = await connection.fetchrow(
                    """INSERT INTO daily_usage(user_id, usage_date, message_count)
                    VALUES ($1, $3::date, 1)
                    ON CONFLICT(user_id, usage_date) DO UPDATE
                    SET message_count = daily_usage.message_count + 1
                    WHERE daily_usage.message_count < $2
                    RETURNING message_count""",
                    user_id, limit, day,
                )
                if row:
                    return True, int(row["message_count"])
                count = await connection.fetchval(
                    "SELECT message_count FROM daily_usage WHERE user_id=$1 AND usage_date=$2::date",
                    user_id, day,
                )
                return False, int(count or limit)

        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                """INSERT INTO daily_usage(user_id, usage_date, message_count)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, usage_date) DO UPDATE
                SET message_count = daily_usage.message_count + 1
                WHERE daily_usage.message_count < ?
                RETURNING message_count""",
                (user_id, day, limit),
            )
            row = await cursor.fetchone()
            if row:
                await db.commit()
                return True, int(row[0])
            cursor = await db.execute(
                "SELECT message_count FROM daily_usage WHERE user_id=? AND usage_date=?",
                (user_id, day),
            )
            row = await cursor.fetchone()
            return False, int(row[0]) if row else limit

    async def refund_daily_message(self, user_id: str, usage_date: str | None = None) -> None:
        from datetime import datetime, timezone

        day = usage_date or datetime.now(timezone.utc).date().isoformat()
        if self.database_url:
            async with self._pool.acquire() as connection:
                await connection.execute(
                    """UPDATE daily_usage
                    SET message_count = GREATEST(0, message_count - 1)
                    WHERE user_id=$1 AND usage_date=$2::date""",
                    user_id, day,
                )
            return

        async with self._connect() as db:
            await db.execute(
                """UPDATE daily_usage
                SET message_count = CASE WHEN message_count > 0 THEN message_count - 1 ELSE 0 END
                WHERE user_id=? AND usage_date=?""",
                (user_id, day),
            )
            await db.commit()

    async def daily_message_count(self, user_id: str, usage_date: str | None = None) -> int:
        from datetime import datetime, timezone

        day = usage_date or datetime.now(timezone.utc).date().isoformat()
        if self.database_url:
            async with self._pool.acquire() as connection:
                count = await connection.fetchval(
                    "SELECT message_count FROM daily_usage WHERE user_id=$1 AND usage_date=$2::date",
                    user_id, day,
                )
            return int(count or 0)
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT message_count FROM daily_usage WHERE user_id=? AND usage_date=?",
                (user_id, day),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def get_forwarding_consent(self, user_id: str) -> bool | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT consent FROM user_forwarding_consents WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        if not row:
            return None
        return bool(row[0])

    async def set_forwarding_consent(self, user_id: str, consent: bool) -> None:
        if self.database_url:
            async with self._pool.acquire() as connection:
                await connection.execute(
                    """INSERT INTO user_forwarding_consents(user_id, consent)
                    VALUES ($1, $2)
                    ON CONFLICT(user_id) DO UPDATE
                    SET consent=EXCLUDED.consent, updated_at=now()""",
                    user_id, consent,
                )
            return
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO user_forwarding_consents(user_id, consent)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE
                SET consent=excluded.consent, updated_at=CURRENT_TIMESTAMP""",
                (user_id, int(consent)),
            )
            await db.commit()

    async def set_edit_session(self, user_id: str, character_id: int, field: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO character_edit_sessions(user_id,character_id,field) VALUES (?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET character_id=excluded.character_id,
                field=excluded.field,updated_at=CURRENT_TIMESTAMP""",
                (user_id, character_id, field),
            )
            await db.commit()

    async def get_edit_session(self, user_id: str):
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id,field FROM character_edit_sessions WHERE user_id=?", (user_id,)
            )
            row = await cursor.fetchone()
        return (int(row[0]), str(row[1])) if row else None

    async def clear_edit_session(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM character_edit_sessions WHERE user_id=?", (user_id,))
            await db.commit()

    async def request_character_edit(self, creator_id: str, character_id: int, field: str, value: str) -> int:
        import json
        allowed = {"name", "tagline", "description", "personality", "scenario", "first_message", "nsfw", "tags", "prompt"}
        if field not in allowed:
            raise ValueError("Unsupported edit field")
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM characters WHERE id=? AND creator_id=? AND visibility='public' AND publication_status='approved'",
                (character_id, creator_id),
            )
            row = await cursor.fetchone()
            if row:
                pending = await db.execute(
                    "SELECT id FROM character_edit_requests WHERE character_id=? AND status='pending' LIMIT 1",
                    (character_id,),
                )
                if await pending.fetchone():
                    raise ValueError("An edit request is already waiting for review")
            if not row:
                raise ValueError("Character is not an approved public character owned by this user")
            payload = {key: row[key] for key in ("name", "tagline", "description", "personality", "scenario", "first_message", "nsfw_enabled", "prompt")}
            if field == "nsfw":
                payload["nsfw_enabled"] = value.lower() in {"on", "true", "yes", "1"}
            elif field == "tags":
                clean = list(dict.fromkeys(t.strip().lstrip("#").lower()[:32] for t in value.split(",") if t.strip().lstrip("#")))[:10]
                payload["tags"] = clean
            else:
                payload[field] = value[:4000]
            inserted = await db.execute(
                "INSERT INTO character_edit_requests(character_id,creator_id,payload_json,status) VALUES (?,?,?,'pending')",
                (character_id, creator_id, json.dumps(payload, ensure_ascii=False)),
            )
            await db.commit()
            return int(inserted.lastrowid)

    async def review_character_edit(self, request_id: int, approved: bool) -> tuple[bool, int | None]:
        import json
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT character_id,payload_json FROM character_edit_requests WHERE id=? AND status='pending'",
                (request_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return False, None
            character_id = int(row[0])
            if approved:
                payload = json.loads(row[1])
                updated = await db.execute(
                    """UPDATE characters SET name=?,tagline=?,description=?,personality=?,
                    scenario=?,first_message=?,nsfw_enabled=?,prompt=? WHERE id=? AND publication_status='approved' AND visibility='public'""",
                    (payload["name"],payload["tagline"],payload["description"],payload["personality"],
                     payload["scenario"],payload["first_message"],payload["nsfw_enabled"],payload.get("prompt", ""),character_id),
                )
                if updated.rowcount == 0:
                    return False, None
                if "tags" in payload:
                    await db.execute("DELETE FROM character_tags WHERE character_id=?", (character_id,))
                    await db.executemany(
                        "INSERT OR IGNORE INTO character_tags(character_id,tag) VALUES (?,?)",
                        [(character_id, tag) for tag in payload["tags"]],
                    )
            await db.execute(
                "UPDATE character_edit_requests SET status=? WHERE id=? AND status='pending'",
                ("approved" if approved else "rejected", request_id),
            )
            await db.commit()
            return True, character_id

    async def is_premium(self, user_id: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute("SELECT user_id FROM user_premium_access WHERE user_id=?", (user_id,))
            return bool(await cursor.fetchone())

    async def set_premium(self, user_id: str, enabled: bool = True) -> None:
        async with self._connect() as db:
            if enabled:
                await db.execute("INSERT INTO user_premium_access(user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING", (str(user_id),))
            else:
                await db.execute("DELETE FROM user_premium_access WHERE user_id=?", (str(user_id),))
            await db.commit()

    async def can_create_character(self, user_id: str, visibility: str | None = None) -> bool:
        premium = await self.is_premium(user_id)
        async with self._connect() as db:
            if visibility == "public":
                cursor = await db.execute(
                    "SELECT proposal_count FROM daily_public_proposals WHERE user_id=? AND proposal_date=CURRENT_DATE",
                    (user_id,),
                )
                row = await cursor.fetchone()
                count = int(row[0] if row and not hasattr(row, "keys") else (row["proposal_count"] if row else 0))
                return count < 3
            cursor = await db.execute(
                "SELECT COUNT(*) FROM characters WHERE creator_id=? AND visibility='private' AND publication_status!='pending'",
                (user_id,),
            )
            row = await cursor.fetchone()
            limit = 10 if premium else 3
            return int(row[0] if not hasattr(row, "keys") else row["count"]) < limit

    async def has_mature_access(self, user_id: str) -> bool:
        async with self._connect() as db:
            cursor = await db.execute("SELECT user_id FROM user_mature_access WHERE user_id=?", (user_id,))
            return bool(await cursor.fetchone())

    async def confirm_mature_access(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO user_mature_access(user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                (user_id,),
            )
            await db.commit()

    async def set_owner_chat_id(self, chat_id: int | str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO fwapp_settings(key, value) VALUES ('owner_chat_id', ?)
                ON CONFLICT(key) DO UPDATE
                SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""",
                (str(chat_id),),
            )
            await db.commit()

    async def get_owner_chat_id(self) -> str | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT value FROM fwapp_settings WHERE key='owner_chat_id'"
            )
            row = await cursor.fetchone()
        return str(row[0]) if row else None

    async def set_owner_user_id(self, user_id: str) -> None:
        async with self._connect() as db:
            await db.execute(
                """INSERT INTO fwapp_settings(key, value) VALUES ('owner_user_id', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""",
                (str(user_id),),
            )
            await db.commit()

    async def get_owner_user_id(self) -> str | None:
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT value FROM fwapp_settings WHERE key='owner_user_id'"
            )
            row = await cursor.fetchone()
        return str(row[0]) if row else None
