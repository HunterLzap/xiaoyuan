"""Single local SQLite file; each complete conversation snapshot is atomic."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import closing, suppress
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any
from uuid import UUID
import weakref

from .schemas import SessionDetail, SessionSummary

logger = logging.getLogger(__name__)
_LOOP_DB_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


def get_db_lock(path: Path) -> asyncio.Lock:
    """Return a shared asyncio.Lock keyed by canonical physical .sqlite3 path in the active loop."""
    loop = asyncio.get_running_loop()
    key = str(path.resolve())
    locks = _LOOP_DB_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _LOOP_DB_LOCKS[loop] = locks
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


class HistoryStore:
    def __init__(self, path: Path):
        self.path = path
        self._bg_tasks: set[asyncio.Task[Any]] = set()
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

    def _save_row(self, row: tuple[str, str, str, str, str, int]) -> None:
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
                row,
            )

    @staticmethod
    def _serialize_snapshot(conversation: SessionDetail) -> tuple[str, str, str, str, str, int]:
        data = conversation.model_dump(mode="json")
        snapshot = json.dumps(data, ensure_ascii=False)
        return (
            str(conversation.session_id),
            snapshot,
            data["title"],
            data["created_at"],
            data["updated_at"],
            len(conversation.messages),
        )

    def save(self, conversation: SessionDetail) -> None:
        self._save_row(self._serialize_snapshot(conversation))

    def delete(self, session_id: UUID) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM conversations WHERE session_id=?", (str(session_id),))

    async def _run_locked_write(self, write_fn: Callable[[Any], None], payload: Any) -> None:
        db_lock = get_db_lock(self.path)

        async def _locked_write() -> None:
            async with db_lock:
                await asyncio.to_thread(write_fn, payload)

        task: asyncio.Task[None] = asyncio.create_task(_locked_write())
        self._bg_tasks.add(task)

        def _on_done(done_task: asyncio.Task[None]) -> None:
            self._bg_tasks.discard(done_task)
            if not done_task.cancelled():
                exc = done_task.exception()
                if exc is not None:
                    logger.warning("history_store_bg_write_failed err=%s", type(exc).__name__)

        task.add_done_callback(_on_done)
        await asyncio.shield(task)

    async def save_async(self, conversation: SessionDetail) -> None:
        immutable_snapshot = conversation.model_copy(deep=True)
        await self._run_locked_write(self.save, immutable_snapshot)

    async def delete_async(self, session_id: UUID) -> None:
        await self._run_locked_write(self.delete, session_id)

    async def flush(self) -> None:
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
