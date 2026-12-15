"""Pluggable SKILL.md store and progressive-disclosure loader tool."""
from __future__ import annotations

from contextlib import closing, suppress
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .llm import ProviderError
from .tools import ToolSpec

SKILL_LOAD_TOOL_NAME = "_load_skill"
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(value: str) -> str:
    cleaned = _SLUG_RE.sub("-", (value or "").strip().lower()).strip("-_")
    if not cleaned:
        cleaned = f"skill-{uuid4().hex[:6]}"
    return cleaned[:48]


DEFAULT_BUILTIN_SKILLS: tuple[dict[str, Any], ...] = (
    {
        "slug": "feishu-wechat-ops",
        "name": "飞书与微信发消息步骤",
        "description": "在飞书或微信里搜索联系人并发送消息的操作步骤。",
        "tags": ["桌面操控", "即时通讯"],
        "content": (
            "# 飞书 / 微信多步操作手册\n\n"
            "1. 打开应用后先调用 `desktop_inspect_screen` 看清当前窗口与控件编号。\n"
            "2. 搜索联系人时，先在搜索框输入联系人名称（`submit=false`，不要点顶部“消息/筛选”标签），再调用 `desktop_inspect_screen` 查看下拉候选列表。\n"
            "3. 点击下拉列表中的目标联系人行或头像进入对应聊天窗口。\n"
            "4. 截屏确认窗口标题已切换为目标联系人后，再在底部输入框填写内容并确认发送结果。"
        ),
    },
    {
        "slug": "structured-research-brief",
        "name": "调研简报写作模板",
        "description": "整理产品、技术或市场对比时的结论先行简报模板。",
        "tags": ["调研", "写作"],
        "content": (
            "# 调研简报输出规范\n\n"
            "1. 先用联网搜索或知识库核实最新事实与时间节点，不凭旧记忆臆断。\n"
            "2. 第一段直接给核心结论与推荐判断（2-3 句）。\n"
            "3. 用简明对比要点列出关键差异、成本/风险与适用条件，并附上核实来源。"
        ),
    },
)


def parse_skill_markdown(raw_markdown: str, *, fallback_name: str = "") -> dict[str, Any]:
    """Parse standard SKILL.md with optional YAML frontmatter (name, description, tags)."""
    text = (raw_markdown or "").strip()
    if not text:
        raise ProviderError(422, "skill_empty", "技能内容不能为空。")
    name = fallback_name.strip()
    description = ""
    tags: list[str] = []
    body = text
    match = _FRONTMATTER_RE.match(text)
    if match:
        fm_text, body_raw = match.group(1), match.group(2)
        body = body_raw.strip()
        for line in fm_text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or ":" not in stripped:
                continue
            key, val = stripped.split(":", 1)
            k = key.strip().lower()
            v = val.strip().strip('"').strip("'")
            if k == "name" and v:
                name = v
            elif k == "description" and v:
                description = v
            elif k == "tags" and v:
                raw_tags = v.strip("[]")
                tags = [t.strip().strip('"').strip("'") for t in raw_tags.split(",") if t.strip()]
    if not name:
        for line in body.splitlines():
            if line.strip().startswith("#"):
                name = line.strip().lstrip("#").strip()[:80]
                break
    if not name:
        name = "未命名技能"
    if not description:
        for line in body.splitlines():
            clean = line.strip().lstrip("#-*0123456789. ").strip()
            if clean:
                description = clean[:140]
                break
    return {
        "slug": _slugify(name),
        "name": name[:80],
        "description": (description or name)[:240],
        "content": body or text,
        "tags": tags[:6],
    }


def export_skill_markdown(skill: dict[str, Any]) -> str:
    tags = skill.get("tags") or []
    tags_line = f"tags: [{', '.join(tags)}]\n" if tags else ""
    name = str(skill.get("name") or skill.get("slug") or "skill").replace("\n", " ")
    desc = str(skill.get("description") or "").replace("\n", " ")
    return f"---\nname: {name}\ndescription: {desc}\n{tags_line}---\n\n{skill.get('content') or ''}\n"


class SkillUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(default="", max_length=64)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=16000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    enabled: bool = True

    @field_validator("name", "description", "content", "slug")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return [t.strip()[:24] for t in value if t and t.strip()][:8]


class SkillImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    markdown: str = Field(min_length=1, max_length=20000)
    filename: str = Field(default="", max_length=120)
    enabled: bool = True


class SkillStore:
    """SQLite-backed store for agent SKILL.md manuals with progressive disclosure catalog."""

    def __init__(self, path: Path | None):
        self.path = path
        self._mem: dict[str, dict[str, Any]] = {}
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as conn, conn:
                with suppress(sqlite3.OperationalError):
                    conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS agent_skills (
                        skill_id TEXT PRIMARY KEY,
                        slug TEXT NOT NULL UNIQUE,
                        name TEXT NOT NULL,
                        description TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        builtin INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
        self._seed_builtins()

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    def _seed_builtins(self) -> None:
        existing_slugs = {item["slug"] for item in self.list_skills()}
        now = _now_iso()
        for item in DEFAULT_BUILTIN_SKILLS:
            if item["slug"] in existing_slugs:
                continue
            row = {
                "skill_id": f"builtin_{item['slug']}",
                "slug": item["slug"],
                "name": item["name"],
                "description": item["description"],
                "content": item["content"],
                "tags_json": json.dumps(item.get("tags") or [], ensure_ascii=False),
                "enabled": 1,
                "builtin": 1,
                "created_at": now,
                "updated_at": now,
            }
            if self.path is None:
                self._mem[row["skill_id"]] = row
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute("""
                        INSERT OR IGNORE INTO agent_skills (
                            skill_id, slug, name, description, content,
                            tags_json, enabled, builtin, created_at, updated_at
                        ) VALUES (
                            :skill_id, :slug, :name, :description, :content,
                            :tags_json, :enabled, :builtin, :created_at, :updated_at
                        )
                    """, row)

    @staticmethod
    def _row_to_public(row: dict[str, Any]) -> dict[str, Any]:
        tags = []
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(row.get("tags_json") or "[]")
            if isinstance(parsed, list):
                tags = [str(x) for x in parsed]
        return {
            "skill_id": row["skill_id"],
            "slug": row["slug"],
            "name": row["name"],
            "description": row["description"],
            "content": row["content"],
            "tags": tags,
            "enabled": bool(row["enabled"]),
            "builtin": bool(row["builtin"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_skills(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        if self.path is None:
            items = [self._row_to_public(r) for r in self._mem.values()]
        else:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT * FROM agent_skills ORDER BY builtin DESC, created_at ASC").fetchall()
            items = [self._row_to_public(dict(r)) for r in rows]
        if enabled_only:
            items = [item for item in items if item["enabled"]]
        return items

    def get_skill(self, skill_id_or_slug: str) -> dict[str, Any] | None:
        key = (skill_id_or_slug or "").strip()
        if not key:
            return None
        if self.path is None:
            for row in self._mem.values():
                if row["skill_id"] == key or row["slug"] == key:
                    return self._row_to_public(row)
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM agent_skills WHERE skill_id=? OR slug=?",
                (key, key),
            ).fetchone()
        return self._row_to_public(dict(row)) if row else None

    def upsert_skill(self, body: SkillUpsert, *, skill_id: str | None = None) -> dict[str, Any]:
        existing = self.get_skill(skill_id) if skill_id else None
        if skill_id and existing is None:
            raise ProviderError(404, "skill_not_found", "技能手册不存在。")
        sid = skill_id or uuid4().hex[:12]
        slug = _slugify(body.slug or (existing["slug"] if existing else body.name))
        conflict = self.get_skill(slug)
        if conflict is not None and conflict["skill_id"] != sid:
            slug = f"{slug[:40]}-{uuid4().hex[:4]}"
        now = _now_iso()
        row = {
            "skill_id": sid,
            "slug": slug,
            "name": body.name,
            "description": body.description,
            "content": body.content,
            "tags_json": json.dumps(body.tags, ensure_ascii=False),
            "enabled": 1 if body.enabled else 0,
            "builtin": 1 if (existing and existing["builtin"]) else 0,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        if self.path is None:
            self._mem[sid] = row
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO agent_skills (
                        skill_id, slug, name, description, content,
                        tags_json, enabled, builtin, created_at, updated_at
                    ) VALUES (
                        :skill_id, :slug, :name, :description, :content,
                        :tags_json, :enabled, :builtin, :created_at, :updated_at
                    )
                    ON CONFLICT(skill_id) DO UPDATE SET
                        slug=excluded.slug,
                        name=excluded.name,
                        description=excluded.description,
                        content=excluded.content,
                        tags_json=excluded.tags_json,
                        enabled=excluded.enabled,
                        updated_at=excluded.updated_at
                """, row)
        result = self.get_skill(sid)
        assert result is not None
        return result

    def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any]:
        existing = self.get_skill(skill_id)
        if existing is None:
            raise ProviderError(404, "skill_not_found", "技能手册不存在。")
        now = _now_iso()
        if self.path is None:
            self._mem[existing["skill_id"]]["enabled"] = 1 if enabled else 0
            self._mem[existing["skill_id"]]["updated_at"] = now
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    "UPDATE agent_skills SET enabled=?, updated_at=? WHERE skill_id=?",
                    (1 if enabled else 0, now, existing["skill_id"]),
                )
        result = self.get_skill(existing["skill_id"])
        assert result is not None
        return result

    def delete_skill(self, skill_id: str) -> None:
        existing = self.get_skill(skill_id)
        if existing is None:
            raise ProviderError(404, "skill_not_found", "技能手册不存在。")
        if self.path is None:
            self._mem.pop(existing["skill_id"], None)
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM agent_skills WHERE skill_id=?", (existing["skill_id"],))

    def import_markdown(self, body: SkillImportRequest) -> dict[str, Any]:
        fallback = Path(body.filename).stem if body.filename else ""
        parsed = parse_skill_markdown(body.markdown, fallback_name=fallback)
        return self.upsert_skill(
            SkillUpsert(
                slug=parsed["slug"],
                name=parsed["name"],
                description=parsed["description"],
                content=parsed["content"],
                tags=parsed["tags"],
                enabled=body.enabled,
            )
        )

    def catalog_prompt_block(self, *, max_items: int = 24) -> str:
        """Return compact, cache-friendly skill directory (Progressive Disclosure Level 1)."""
        skills = self.list_skills(enabled_only=True)[:max_items]
        if not skills:
            return ""
        lines = ["\n可用技能手册（仅在任务匹配时调用 _load_skill 读取完整步骤，不要无故加载）："]
        for item in skills:
            desc = item["description"].replace("\n", " ")[:90]
            lines.append(f"- {item['slug']}: {item['name']} — {desc}")
        return "\n".join(lines)


class LoadSkillTool:
    """Progressive Disclosure Level 2 tool: loads full SKILL.md content on demand."""

    def __init__(self, store: SkillStore):
        self.store = store
        self.spec = ToolSpec(
            SKILL_LOAD_TOOL_NAME,
            "按 slug 读取指定技能手册的完整操作步骤。仅当任务匹配技能目录中的某项技能时调用。",
            {
                "type": "object",
                "properties": {
                    "slug": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 64,
                        "description": "技能目录中的 slug 标识。",
                    }
                },
                "required": ["slug"],
                "additionalProperties": False,
            },
            permission="read",
        )

    async def run(self, arguments: dict[str, Any], *, trace: dict | None = None) -> dict[str, Any]:
        slug = str((arguments or {}).get("slug") or "").strip()
        skill = self.store.get_skill(slug)
        if skill is None or not skill["enabled"]:
            available = [s["slug"] for s in self.store.list_skills(enabled_only=True)]
            return {"error": "skill_not_found", "message": f"未找到已启用的技能：{slug}", "available_slugs": available}
        return {
            "slug": skill["slug"],
            "name": skill["name"],
            "instructions": skill["content"],
        }
