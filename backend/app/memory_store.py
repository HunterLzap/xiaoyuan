"""Transparent, user-editable cross-session long-term memory store, tool, and async extractor."""
from __future__ import annotations

from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .llm import ProviderError
from .tools import ToolSpec

logger = logging.getLogger(__name__)

MAX_MEMORIES = 100
DEFAULT_INJECT_MAX_CHARS = 1500
MEMORY_CATEGORIES = ("preference", "profile", "habit", "project", "fact")
CATEGORY_LABELS = {
    "preference": "偏好",
    "profile": "个人背景",
    "habit": "常用习惯",
    "project": "项目与环境",
    "fact": "重要事实",
}

_NORM_RE = re.compile(r"[\s，,。\.！!？?、；;：:\"'`（）()【】\[\]-]+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_key(text: str) -> str:
    return _NORM_RE.sub("", (text or "").strip().lower())[:120]


class MemoryUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(default="preference", pattern=r"^(preference|profile|habit|project|fact)$")
    content: str = Field(min_length=2, max_length=300)
    importance: int = Field(default=3, ge=1, le=5)
    source: str = Field(default="manual", pattern=r"^(manual|explicit|auto)$")

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str) -> str:
        text = " ".join(value.strip().split())
        if len(text) < 2:
            raise ValueError("记忆内容过短。")
        return text


class MemorySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto_extract_enabled: bool


class MemoryStore:
    """SQLite-backed transparent long-term memory store with deduplication and 100-item cap."""

    def __init__(self, path: Path | None):
        self.path = path
        self._mem_items: dict[str, dict[str, Any]] = {}
        self._mem_auto_extract: bool = False
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as conn, conn:
                with suppress(sqlite3.OperationalError):
                    conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS agent_memories (
                        memory_id TEXT PRIMARY KEY,
                        category TEXT NOT NULL DEFAULT 'preference',
                        content TEXT NOT NULL,
                        normalized_key TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT 'manual',
                        importance INTEGER NOT NULL DEFAULT 3,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_agent_memories_updated ON agent_memories(importance DESC, updated_at DESC)"
                )
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS agent_memory_settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                """)

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    def auto_extract_enabled(self) -> bool:
        if self.path is None:
            return self._mem_auto_extract
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT value FROM agent_memory_settings WHERE key='auto_extract_enabled'"
            ).fetchone()
        if row is None:
            return False
        return str(row["value"]).lower() not in ("0", "false", "no")

    def set_auto_extract_enabled(self, enabled: bool) -> bool:
        if self.path is None:
            self._mem_auto_extract = bool(enabled)
            return self._mem_auto_extract
        with closing(self._connect()) as conn, conn:
            conn.execute("""
                INSERT INTO agent_memory_settings (key, value) VALUES ('auto_extract_enabled', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, ("1" if enabled else "0",))
        return bool(enabled)

    @staticmethod
    def _row_to_public(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "memory_id": row["memory_id"],
            "category": row["category"],
            "category_label": CATEGORY_LABELS.get(row["category"], "偏好"),
            "content": row["content"],
            "source": row["source"],
            "importance": int(row["importance"] or 3),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_memories(self, *, category: str | None = None, query: str = "") -> list[dict[str, Any]]:
        if self.path is None:
            rows = sorted(
                self._mem_items.values(),
                key=lambda r: (int(r["importance"]), r["updated_at"]),
                reverse=True,
            )
            items = [self._row_to_public(r) for r in rows]
        else:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT * FROM agent_memories ORDER BY importance DESC, updated_at DESC"
                ).fetchall()
            items = [self._row_to_public(dict(r)) for r in rows]
        if category:
            items = [i for i in items if i["category"] == category]
        needle = query.strip().lower()
        if needle:
            items = [i for i in items if needle in i["content"].lower()]
        return items

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        if self.path is None:
            row = self._mem_items.get(memory_id)
            return self._row_to_public(row) if row else None
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM agent_memories WHERE memory_id=?", (memory_id,)).fetchone()
        return self._row_to_public(dict(row)) if row else None

    def _find_duplicate_id(self, norm_key: str, category: str) -> str | None:
        if not norm_key:
            return None
        for item in self.list_memories():
            existing_key = _normalize_key(item["content"])
            if existing_key == norm_key:
                return item["memory_id"]
            if item["category"] == category and len(norm_key) >= 10 and len(existing_key) >= 10:
                shorter, longer = sorted((norm_key, existing_key), key=len)
                if shorter in longer and (len(shorter) / len(longer)) >= 0.85:
                    return item["memory_id"]
        return None

    def _enforce_cap(self) -> None:
        items = self.list_memories()
        if len(items) <= MAX_MEMORIES:
            return
        # Evict lowest-importance, oldest items beyond cap
        ordered = sorted(items, key=lambda r: (r["importance"], r["updated_at"]))
        to_delete = [item["memory_id"] for item in ordered[: len(items) - MAX_MEMORIES]]
        for mid in to_delete:
            with suppress(ProviderError):
                self.delete_memory(mid)

    def upsert_memory(self, body: MemoryUpsert, *, memory_id: str | None = None) -> dict[str, Any]:
        existing = self.get_memory(memory_id) if memory_id else None
        if memory_id and existing is None:
            raise ProviderError(404, "memory_not_found", "记忆条目不存在。")
        norm_key = _normalize_key(body.content)
        target_id = memory_id or self._find_duplicate_id(norm_key, body.category) or uuid4().hex[:12]
        prev = self.get_memory(target_id)
        now = _now_iso()
        importance = max(body.importance, prev["importance"]) if (prev and not memory_id) else body.importance
        row = {
            "memory_id": target_id,
            "category": body.category,
            "content": body.content,
            "normalized_key": norm_key,
            "source": body.source if (memory_id or not prev) else (body.source if body.source != "auto" else prev["source"]),
            "importance": importance,
            "created_at": prev["created_at"] if prev else now,
            "updated_at": now,
        }
        if self.path is None:
            self._mem_items[target_id] = row
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO agent_memories (
                        memory_id, category, content, normalized_key, source,
                        importance, created_at, updated_at
                    ) VALUES (
                        :memory_id, :category, :content, :normalized_key, :source,
                        :importance, :created_at, :updated_at
                    )
                    ON CONFLICT(memory_id) DO UPDATE SET
                        category=excluded.category,
                        content=excluded.content,
                        normalized_key=excluded.normalized_key,
                        source=excluded.source,
                        importance=excluded.importance,
                        updated_at=excluded.updated_at
                """, row)
        self._enforce_cap()
        result = self.get_memory(target_id)
        assert result is not None
        return result

    def delete_memory(self, memory_id: str) -> None:
        if self.get_memory(memory_id) is None:
            raise ProviderError(404, "memory_not_found", "记忆条目不存在。")
        if self.path is None:
            self._mem_items.pop(memory_id, None)
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM agent_memories WHERE memory_id=?", (memory_id,))

    def delete_matching(self, keyword: str) -> list[dict[str, Any]]:
        needle = _normalize_key(keyword)
        if not needle:
            return []
        removed: list[dict[str, Any]] = []
        for item in self.list_memories():
            if needle in _normalize_key(item["content"]) or keyword.strip().lower() in item["content"].lower():
                self.delete_memory(item["memory_id"])
                removed.append(item)
        return removed

    def format_stable_block(self, *, max_chars: int = DEFAULT_INJECT_MAX_CHARS) -> str:
        """Format a deterministic, cache-friendly memory block sorted by category and id."""
        items = self.list_memories()
        if not items:
            return ""
        # Deterministic ordering within importance tiers improves KV prefix cache reuse
        ordered = sorted(items, key=lambda i: (-i["importance"], i["category"], i["memory_id"]))
        lines = ["\n用户长期记忆（跨会话稳定事实与偏好，优先遵循；若与本轮明确指令冲突以本轮为准）："]
        total = len(lines[0])
        for item in ordered:
            label = CATEGORY_LABELS.get(item["category"], "偏好")
            line = f"- [{label}] {item['content']}"
            if total + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""


class MemoryTool:
    """Explicit conversational tool for saving, listing, or forgetting long-term memories."""

    def __init__(self, store: MemoryStore):
        self.store = store
        self.spec = ToolSpec(
            "manage_memory",
            "保存、查看或删除用户的跨会话长期记忆（偏好、常用习惯、个人背景、项目环境）。当用户明确说“记住/别忘/忘掉”时立即调用。",
            {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["save", "delete", "list"],
                        "description": "save=保存记忆，delete=按关键词删除记忆，list=查看已有记忆。",
                    },
                    "content": {
                        "type": "string",
                        "maxLength": 300,
                        "description": "save 时为精炼后的记忆内容；delete 时为要遗忘的关键词。",
                    },
                    "category": {
                        "type": "string",
                        "enum": list(MEMORY_CATEGORIES),
                        "description": "记忆分类，默认 preference。",
                    },
                },
                "required": ["action"],
                "additionalProperties": False,
            },
            permission="local",
        )

    async def run(self, arguments: dict[str, Any], *, trace: dict | None = None) -> dict[str, Any]:
        action = str((arguments or {}).get("action") or "").strip()
        content = str((arguments or {}).get("content") or "").strip()
        category = str((arguments or {}).get("category") or "preference").strip()
        if category not in MEMORY_CATEGORIES:
            category = "preference"
        if action == "list":
            items = self.store.list_memories()[:30]
            return {"count": len(items), "memories": [{"category": i["category"], "content": i["content"]} for i in items]}
        if action == "save":
            if len(content) < 2:
                return {"error": "content_required", "message": "请提供要记住的具体内容。"}
            saved = self.store.upsert_memory(MemoryUpsert(category=category, content=content, importance=4, source="explicit"))
            return {"saved": True, "memory": saved}
        if action == "delete":
            if not content:
                return {"error": "content_required", "message": "请提供要忘掉的记忆关键词。"}
            removed = self.store.delete_matching(content)
            return {"deleted_count": len(removed), "deleted": [r["content"] for r in removed]}
        return {"error": "invalid_action", "message": "不支持的记忆操作。"}


_EXTRACT_SYSTEM_PROMPT = (
    "你是个人助手的长期记忆提炼器。根据一轮用户与助手对话，判断是否包含值得跨会话长期记住的稳定信息"
    "（例如：用户偏好、沟通习惯、常用软件/工作目录、个人背景、长期项目信息）。\n"
    "严格过滤掉：一次性问题、当天天气/新闻、寒暄、临时指令、已被已有记忆覆盖的内容。\n"
    "只返回 JSON 数组（没有值得记的就返回 []），最多 2 条，格式：\n"
    '[{"category":"preference|profile|habit|project|fact","content":"简洁的一句话陈述(<=60字)","importance":3}]'
)


async def extract_memories_from_turn(
    provider: Any,
    store: MemoryStore,
    user_text: str,
    assistant_text: str,
) -> list[dict[str, Any]]:
    """Lightweight async background extraction after a completed turn."""
    if provider is None or not store.auto_extract_enabled():
        return []
    clean_user = (user_text or "").strip()
    if len(clean_user) < 8:
        return []
    existing_preview = "\n".join(f"- {m['content']}" for m in store.list_memories()[:20])
    prompt_user = (
        f"已有记忆：\n{existing_preview or '（无）'}\n\n"
        f"本轮用户输入：{clean_user[:600]}\n"
        f"助手回复：{(assistant_text or '').strip()[:400]}\n"
        "请输出 JSON 数组："
    )
    messages = [
        {"role": "system", "content": _EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": prompt_user},
    ]
    try:
        comp = await provider.complete(messages)
    except Exception as exc:
        logger.debug("memory auto-extract skipped: %s", type(exc).__name__)
        return []
    raw = (getattr(comp, "reply", "") or "").strip()
    match = re.search(r"\[[\s\S]*\]", raw)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    if not store.auto_extract_enabled():
        return []
    saved: list[dict[str, Any]] = []
    for item in parsed[:2]:
        if not store.auto_extract_enabled():
            break
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        category = str(item.get("category") or "preference").strip()
        if category not in MEMORY_CATEGORIES or len(content) < 4:
            continue
        importance = int(item.get("importance") or 3)
        importance = max(1, min(5, importance))
        with suppress(Exception):
            saved.append(
                store.upsert_memory(
                    MemoryUpsert(category=category, content=content[:200], importance=importance, source="auto")
                )
            )
    return saved
