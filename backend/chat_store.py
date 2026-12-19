"""PostgreSQL storage for workspace conversations."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from psycopg2.extensions import connection
from psycopg2.extras import Json, RealDictCursor

SCHEMA = Path(__file__).with_name("migrations") / "003_chat_history.sql"
DEFAULT_TITLE = "New chat"
SUMMARY = """
    SELECT s.*,
           (SELECT count(*) FROM chat_messages WHERE chat_id = s.id) AS message_count,
           (SELECT left(content, 120) FROM chat_messages WHERE chat_id = s.id
            ORDER BY created_at DESC LIMIT 1) AS last_message_preview
    FROM chat_sessions s
"""


@dataclass(frozen=True)
class Exchange:
    query: str
    answer: str
    shard_ids: list[str]
    rack_ids: list[str]
    model: str
    provider: str | None
    online: bool
    sources: list[dict]
    pase_meta: dict | None
    gas2_trace: dict | None
    chunks_used: int

    @property
    def title(self) -> str:
        prompt = " ".join(self.query.split())
        return prompt if len(prompt) <= 60 else prompt[:59].rstrip() + "…"


class ChatStore:
    def __init__(self, connect: Callable[[], connection]) -> None:
        self.connect = connect
        self._ready = False
        self._lock = Lock()

    @contextmanager
    def cursor(self) -> Iterator[RealDictCursor]:
        with closing(self.connect()) as conn:
            if not self._ready:
                with self._lock:
                    if not self._ready:
                        with conn, conn.cursor() as cur:
                            cur.execute("SELECT pg_advisory_xact_lock(hashtext('chat_history_schema'))")
                            cur.execute(SCHEMA.read_text(encoding="utf-8"))
                        self._ready = True
            with conn, conn.cursor() as cur:
                yield cur

    def recent(self) -> list[dict]:
        with self.cursor() as cur:
            cur.execute(SUMMARY + " ORDER BY s.updated_at DESC, s.id")
            return cur.fetchall()

    def create(self, title: str, shard_ids: list[str], rack_ids: list[str]) -> dict:
        with self.cursor() as cur:
            cur.execute(
                """INSERT INTO chat_sessions (title, shard_ids, rack_ids)
                   VALUES (%s, %s, %s) RETURNING *""",
                (title, shard_ids, rack_ids),
            )
            return cur.fetchone()

    def get(self, chat_id: str, *, messages: bool = False) -> dict | None:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM chat_sessions WHERE id = %s", (chat_id,))
            session = cur.fetchone()
            if session and messages:
                cur.execute(
                    "SELECT * FROM chat_messages WHERE chat_id = %s ORDER BY created_at, id",
                    (chat_id,),
                )
                session["messages"] = cur.fetchall()
            return session

    def update(self, chat_id: str, title: str | None, shard_ids: list[str] | None,
               rack_ids: list[str] | None) -> dict | None:
        with self.cursor() as cur:
            cur.execute(
                """UPDATE chat_sessions SET title = COALESCE(%s, title),
                       shard_ids = COALESCE(%s, shard_ids), rack_ids = COALESCE(%s, rack_ids),
                       updated_at = clock_timestamp()
                   WHERE id = %s RETURNING *""",
                (title, shard_ids, rack_ids, chat_id),
            )
            return cur.fetchone()

    def delete(self, chat_id: str) -> dict | None:
        with self.cursor() as cur:
            cur.execute("DELETE FROM chat_sessions WHERE id = %s RETURNING id", (chat_id,))
            return cur.fetchone()

    def append(self, chat_id: str | None, turn: Exchange) -> dict | None:
        with self.cursor() as cur:
            if chat_id is None:
                cur.execute("INSERT INTO chat_sessions DEFAULT VALUES RETURNING id")
                chat_id = cur.fetchone()["id"]
            else:
                cur.execute("SELECT id FROM chat_sessions WHERE id = %s FOR UPDATE", (chat_id,))
                if not cur.fetchone():
                    return None

            cur.execute(
                """UPDATE chat_sessions SET
                       title = CASE WHEN title = %s AND NOT EXISTS (
                           SELECT 1 FROM chat_messages WHERE chat_id = chat_sessions.id
                       ) THEN %s ELSE title END,
                       shard_ids = %s, rack_ids = %s, updated_at = clock_timestamp()
                   WHERE id = %s RETURNING id, title, updated_at""",
                (DEFAULT_TITLE, turn.title, turn.shard_ids, turn.rack_ids, chat_id),
            )
            session = cur.fetchone()
            cur.execute(
                """INSERT INTO chat_messages
                   (chat_id, role, content, model, provider, online, sources, pase_meta,
                    gas2_trace, chunks_used, created_at)
                   VALUES (%s, 'user', %s, %s, %s, %s, '[]', NULL, NULL, 0, %s),
                          (%s, 'assistant', %s, %s, %s, %s, %s, %s, %s, %s, %s + interval '1 microsecond')""",
                (chat_id, turn.query, turn.model, turn.provider, turn.online, session["updated_at"],
                 chat_id, turn.answer, turn.model, turn.provider, turn.online, Json(turn.sources),
                 Json(turn.pase_meta), Json(turn.gas2_trace), turn.chunks_used, session["updated_at"]),
            )
            return session
