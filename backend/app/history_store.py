"""Single local SQLite file; each complete conversation snapshot is atomic."""
from contextlib import closing, suppress
from pathlib import Path
import json
import sqlite3
from uuid import UUID

from .schemas import SessionDetail, SessionSummary


class HistoryStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            with suppress(sqlite3.OperationalError):
                connection.execute("PRAGMA journal_mode=WAL;")
            connection.execute("""CREATE TABLE IF NOT EXISTS conversations (
                session_id TEXT PRIMARY KEY,
                snapshot TEXT NOT NULL,
                title TEXT,
                created_at TEXT,
                updated_at TEXT,
                message_count INTEGER
            )""")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(conversations)")}
            for col, col_type in (
                ("title", "TEXT"),
                ("created_at", "TEXT"),
                ("updated_at", "TEXT"),
                ("message_count", "INTEGER"),
            ):
                if col not in columns:
                    connection.execute(f"ALTER TABLE conversations ADD COLUMN {col} {col_type}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at DESC, session_id DESC)"
            )
            connection.execute("""UPDATE conversations
                SET title = json_extract(snapshot, '$.title'),
                    created_at = json_extract(snapshot, '$.created_at'),
                    updated_at = json_extract(snapshot, '$.updated_at'),
                    message_count = json_array_length(json_extract(snapshot, '$.messages'))
                WHERE updated_at IS NULL""")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA busy_timeout=10000;")
        return connection

    def load(self) -> list[SessionDetail]:
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT snapshot FROM conversations").fetchall()
        try:
            return [SessionDetail.model_validate_json(row[0]) for row in rows]
        except ValueError:
            raise RuntimeError("本机会话记录格式损坏；请备份 data/conversations.sqlite3 后修复，未自动清空。") from None

    def get(self, session_id: UUID) -> SessionDetail | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT snapshot FROM conversations WHERE session_id=?", (str(session_id),),
            ).fetchone()
        if row is None:
            return None
        try:
            return SessionDetail.model_validate_json(row[0])
        except ValueError:
            raise RuntimeError("本机会话记录格式损坏；未自动清空，请先备份数据库。") from None

    def summaries(self, limit: int | None = None, offset: int = 0, q: str = "",
                  overrides: list[SessionSummary] | None = None) -> list[SessionSummary]:
        needle = q.strip()
        override_list = list(overrides or [])
        if not override_list:
            where = " WHERE instr(lower(title), lower(?)) > 0" if needle else ""
            params: list[object] = [needle] if needle else []
            params.extend([limit if limit is not None else -1, offset])
            sql = (
                "SELECT session_id, title, created_at, updated_at, message_count, 1 AS history_persisted "
                f"FROM conversations{where} "
                "ORDER BY updated_at DESC, session_id DESC LIMIT ? OFFSET ?"
            )
            with closing(self._connect()) as connection:
                rows = connection.execute(sql, params).fetchall()
            return [SessionSummary(
                session_id=row[0], title=row[1], created_at=row[2], updated_at=row[3],
                message_count=row[4], history_persisted=bool(row[5]),
            ) for row in rows]

        override_ids = [str(item.session_id) for item in override_list]
        placeholders = ",".join("?" * len(override_ids))
        conditions = [f"session_id NOT IN ({placeholders})"]
        override_params: list[object] = list(override_ids)
        if needle:
            conditions.append("instr(lower(title), lower(?)) > 0")
            override_params.append(needle)
        db_limit = (offset + limit) if limit is not None else -1
        override_params.append(db_limit)
        sql = (
            "SELECT session_id, title, created_at, updated_at, message_count, 1 AS history_persisted "
            f"FROM conversations WHERE {' AND '.join(conditions)} "
            "ORDER BY updated_at DESC, session_id DESC LIMIT ?"
        )
        with closing(self._connect()) as connection:
            rows = connection.execute(sql, override_params).fetchall()
        merged = [SessionSummary(
            session_id=row[0], title=row[1], created_at=row[2], updated_at=row[3],
            message_count=row[4], history_persisted=bool(row[5]),
        ) for row in rows]
        needle_lower = needle.lower()
        for item in override_list:
            if not needle_lower or needle_lower in item.title.lower():
                merged.append(item)
        merged.sort(key=lambda item: (item.updated_at, str(item.session_id)), reverse=True)
        end = (offset + limit) if limit is not None else None
        return merged[offset:end]

    def save(self, conversation: SessionDetail) -> None:
        data = conversation.model_dump(mode="json")
        snapshot = json.dumps(data, ensure_ascii=False)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO conversations(session_id, snapshot, title, created_at, updated_at, message_count)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       snapshot=excluded.snapshot,
                       title=excluded.title,
                       created_at=excluded.created_at,
                       updated_at=excluded.updated_at,
                       message_count=excluded.message_count""",
                (
                    str(conversation.session_id),
                    snapshot,
                    data["title"],
                    data["created_at"],
                    data["updated_at"],
                    len(conversation.messages),
                ),
            )

    def delete(self, session_id: UUID) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM conversations WHERE session_id=?", (str(session_id),))
