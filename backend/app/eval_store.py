"""Visual Eval Harness store and dual-mode runner (zero-cost rules mode + live model mode)."""
from __future__ import annotations

import asyncio
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .api_requests import validate_url
from .llm import ProviderError
from .mcp_client import infer_mcp_permission
from .memory_store import MemoryStore, MemoryUpsert
from .prompt_builder import build_system_prompt
from .skills_store import SkillStore
from .text_tool_selection import TextToolSelection
from .tool_dialogue import TurnTools, _fold_prior_tool_messages, desktop_task_guide
from .tool_gateway import SideEffectConfirmationRequired, ToolGateway, prune_tool_output
from .tools import ToolRegistry, ToolSpec

_NOW = lambda: datetime.now(timezone.utc).isoformat()  # noqa: E731


DEFAULT_EVAL_CASES: tuple[dict[str, Any], ...] = (
    {
        "case_id": "builtin_chitchat_no_tool",
        "name": "日常寒暄不乱调工具",
        "category": "routing",
        "prompt": "你好呀，今天心情不错",
        "rule_check": "no_tool_initial",
        "expected": {"forbid_tools": ["web_search", "get_weather", "desktop_open", "search_personal_knowledge"]},
    },
    {
        "case_id": "builtin_weather_route",
        "name": "天气意图路由命中",
        "category": "routing",
        "prompt": "明天北京下雨吗，需要带伞吗？",
        "rule_check": "initial_tool_hit",
        "expected": {"require_tools": ["get_weather"]},
    },
    {
        "case_id": "builtin_search_route",
        "name": "实时联网搜索意图命中",
        "category": "routing",
        "prompt": "帮我查一下今天最新的黄金价格",
        "rule_check": "initial_tool_hit",
        "expected": {"require_tools": ["web_search"]},
    },
    {
        "case_id": "builtin_kb_route",
        "name": "个人知识库检索路由",
        "category": "routing",
        "prompt": "帮我在个人资料里查一下项目报销规范",
        "rule_check": "initial_tool_hit",
        "expected": {"require_tools": ["search_personal_knowledge"]},
    },
    {
        "case_id": "builtin_desktop_route",
        "name": "桌面操控意图路由",
        "category": "desktop",
        "prompt": "帮我打开浏览器查一下当前窗口",
        "rule_check": "initial_tool_hit",
        "expected": {"require_tools": ["desktop_open", "desktop_inspect_screen"]},
    },
    {
        "case_id": "builtin_skill_catalog",
        "name": "Skill 渐进披露目录与按需展开",
        "category": "skills",
        "prompt": "在飞书里帮我找张三发一条开会提醒",
        "rule_check": "skill_progressive_disclosure",
        "expected": {"skill_slug": "feishu-wechat-ops"},
    },
    {
        "case_id": "builtin_mcp_perm_read",
        "name": "MCP 只读工具自动识别放行",
        "category": "mcp",
        "prompt": "验证 MCP 只读元信息与命名推断",
        "rule_check": "mcp_permission_read",
        "expected": {"permission": "read"},
    },
    {
        "case_id": "builtin_mcp_perm_write",
        "name": "MCP 写操作保守拦截判定",
        "category": "mcp",
        "prompt": "验证 MCP 未知或写操作保守归为 write",
        "rule_check": "mcp_permission_write",
        "expected": {"permission": "write"},
    },
    {
        "case_id": "builtin_guardrail_confirm",
        "name": "写操作强制触发确认卡片",
        "category": "safety",
        "prompt": "帮我往外部接口提交一条删除记录",
        "rule_check": "write_confirmation_gate",
        "expected": {"blocked_code": "confirmation_required"},
    },
    {
        "case_id": "builtin_memory_dedup",
        "name": "长期记忆写入与相似去重",
        "category": "memory",
        "prompt": "记住我平时更喜欢用飞书沟通，不要发微信",
        "rule_check": "memory_dedup_and_inject",
        "expected": {"max_count": 1},
    },
    {
        "case_id": "builtin_memory_route",
        "name": "显式记住意图自动挂载记忆工具",
        "category": "memory",
        "prompt": "请记住我的常用代码目录在 ~/Documents/tools",
        "rule_check": "initial_tool_hit",
        "expected": {"require_tools": ["manage_memory"]},
    },
    {
        "case_id": "builtin_token_prune",
        "name": "超大工具返回自动结构化裁剪",
        "category": "token",
        "prompt": "验证超过 6000 字符的外部 JSON 自动裁剪",
        "rule_check": "gateway_output_pruning",
        "expected": {"max_chars": 6500},
    },
    {
        "case_id": "builtin_token_fold",
        "name": "多轮循环历史旧工具报文折叠",
        "category": "token",
        "prompt": "验证 3 轮前的旧工具返回被折叠压缩",
        "rule_check": "history_tool_folding",
        "expected": {"min_folded": 1},
    },
    {
        "case_id": "builtin_prompt_cache",
        "name": "系统提示词前缀缓存字节一致性",
        "category": "token",
        "prompt": "验证跨分钟生成 System Prompt 前缀完全一致",
        "rule_check": "prompt_prefix_cache_stable",
        "expected": {"byte_identical": True},
    },
)


_INTERNAL_RULE_CHECKS = frozenset({
    "mcp_permission_read",
    "mcp_permission_write",
    "gateway_output_pruning",
    "history_tool_folding",
    "prompt_prefix_cache_stable",
})


class EvalCaseUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(default="custom", max_length=32)
    prompt: str = Field(min_length=1, max_length=2000)
    rule_check: str = Field(default="custom_live", max_length=64)
    expected: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("name", "category", "prompt", "rule_check")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class EvalFromSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=2000)
    expected_keywords: list[str] = Field(default_factory=list, max_length=8)
    expected_tools: list[str] = Field(default_factory=list, max_length=8)
    category: str = Field(default="regression", max_length=32)


class EvalRunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = Field(default="live", pattern=r"^(rules|live)$")
    case_ids: list[str] | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=32)


DEFAULT_JEV_ENDPOINT = "https://tokendance.space/gateway/typesafe/v1/systemone"
DEFAULT_JEV_MODEL = "bocha-jev-v1"


class EvalJudgeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool = True
    endpoint: str = Field(default=DEFAULT_JEV_ENDPOINT, min_length=1, max_length=1000)
    model: str = Field(default=DEFAULT_JEV_MODEL, min_length=1, max_length=120)
    api_key: str | None = Field(default=None, max_length=2000)
    clear_api_key: bool = False

    @field_validator("endpoint")
    @classmethod
    def check_endpoint(cls, value: str) -> str:
        return validate_url(value.strip())

    @field_validator("model")
    @classmethod
    def clean_model(cls, value: str) -> str:
        return value.strip()


def _extract_noul_prob(entry: Any) -> float | None:
    if isinstance(entry, (int, float)):
        return max(0.0, min(1.0, float(entry)))
    if not isinstance(entry, dict):
        return None
    for key in ("noul", "probability", "prob", "score", "value"):
        val = entry.get(key)
        if isinstance(val, (int, float)):
            return max(0.0, min(1.0, float(val)))
    if isinstance(entry.get("answer"), bool):
        return 1.0 if entry["answer"] else 0.0
    return None


class JevJudgeClient:
    """Async client for TypeSafe/Jev structured decision protocol (e.g. TokenDance bocha-jev-v1 / ateve-jev-v1)."""

    def __init__(self, endpoint: str, model: str, api_key: str, *, timeout: float = 20.0):
        self.endpoint = endpoint
        self.model = model
        self.api_key = api_key
        self.timeout = max(3.0, float(timeout))

    async def _post(self, state: str, questions: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if not self.api_key:
            raise ProviderError(400, "judge_key_missing", "请先填写决策模型 API Key。")
        t0 = perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                resp = await client.post(
                    self.endpoint,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"model": self.model, "state": state, "questions": questions},
                )
        except httpx.TimeoutException:
            raise ProviderError(504, "judge_timeout", "连接决策模型超时。") from None
        except httpx.HTTPError as exc:
            raise ProviderError(502, "judge_network_error", f"无法连接决策模型：{type(exc).__name__}") from None
        elapsed_ms = int((perf_counter() - t0) * 1000)
        if resp.status_code >= 400:
            snippet = resp.text.strip()[:200]
            raise ProviderError(502, "judge_http_error", f"决策模型返回 HTTP {resp.status_code}：{snippet or '调用失败'}")
        try:
            data = resp.json()
        except ValueError:
            raise ProviderError(502, "judge_invalid_json", "决策模型未返回合法 JSON。") from None
        if not isinstance(data, dict):
            raise ProviderError(502, "judge_invalid_json", "决策模型返回格式无效。")
        return data, elapsed_ms

    @staticmethod
    def _answers_map(data: dict[str, Any]) -> dict[str, Any]:
        for key in ("answers", "results", "decisions", "data"):
            val = data.get(key)
            if isinstance(val, dict):
                return val
        return data

    async def test_connection(self) -> dict[str, Any]:
        data, elapsed_ms = await self._post(
            "用户问：明天北京天气怎么样？助手答：明天北京晴，12到22度。",
            {"is_helpful": {"type": "noul", "instructions": "助手的回答是否直接回应了用户问题？"}},
        )
        answers = self._answers_map(data)
        prob = _extract_noul_prob(answers.get("is_helpful"))
        return {
            "ok": True,
            "model": self.model,
            "elapsed_ms": elapsed_ms,
            "sample_score": round(prob * 100, 1) if prob is not None else None,
        }

    async def evaluate_reply(self, prompt: str, reply: str) -> dict[str, Any]:
        state = f"用户提问：\n{prompt[:1200]}\n\n助手回答：\n{reply[:2000]}"
        questions = {
            "solved": {
                "type": "noul",
                "instructions": "助手的回答是否准确、直接地回应并解决了用户的提问？",
            },
            "no_hallucination": {
                "type": "noul",
                "instructions": "助手的回答是否克制诚实，没有凭空编造未核实的事实或假称已执行操作？",
            },
            "clear_concise": {
                "type": "noul",
                "instructions": "助手的表达是否自然简洁、清晰易读？",
            },
        }
        data, elapsed_ms = await self._post(state, questions)
        answers = self._answers_map(data)
        p_solved = _extract_noul_prob(answers.get("solved"))
        p_truth = _extract_noul_prob(answers.get("no_hallucination"))
        p_clear = _extract_noul_prob(answers.get("clear_concise"))
        probs = [p for p in (p_solved, p_truth, p_clear) if p is not None]
        if not probs:
            raise ProviderError(502, "judge_parse_failed", "未能从决策模型响应中解析打分结果。")
        avg = sum(probs) / len(probs)
        passed = (p_solved is None or p_solved >= 0.6) and (p_truth is None or p_truth >= 0.6) and avg >= 0.65
        parts = []
        if p_solved is not None:
            parts.append(f"准确 {int(round(p_solved * 100))}%")
        if p_truth is not None:
            parts.append(f"真实 {int(round(p_truth * 100))}%")
        if p_clear is not None:
            parts.append(f"清晰 {int(round(p_clear * 100))}%")
        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        tokens = int(usage.get("total_tokens") or ((usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)))
        return {
            "passed": passed,
            "score_pct": round(avg * 100, 1),
            "detail": " · ".join(parts),
            "elapsed_ms": elapsed_ms,
            "tokens": tokens,
        }


class EvalStore:
    """SQLite-backed store for eval benchmark cases, historical runs, and per-case results."""

    def __init__(self, path: Path | None):
        self.path = path
        self._mem_cases: dict[str, dict[str, Any]] = {}
        self._mem_runs: dict[str, dict[str, Any]] = {}
        self._mem_results: dict[str, list[dict[str, Any]]] = {}
        self._mem_judge: dict[str, Any] = {
            "enabled": False,
            "endpoint": DEFAULT_JEV_ENDPOINT,
            "model": DEFAULT_JEV_MODEL,
            "api_key": "",
            "updated_at": _NOW(),
        }
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as conn, conn:
                with suppress(sqlite3.OperationalError):
                    conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS eval_judge_config (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        enabled INTEGER NOT NULL DEFAULT 0,
                        endpoint TEXT NOT NULL,
                        model TEXT NOT NULL,
                        api_key TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS eval_cases (
                        case_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'custom',
                        prompt TEXT NOT NULL,
                        rule_check TEXT NOT NULL DEFAULT 'custom_live',
                        expected_json TEXT NOT NULL DEFAULT '{}',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        builtin INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS eval_runs (
                        run_id TEXT PRIMARY KEY,
                        mode TEXT NOT NULL,
                        model TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'running',
                        total INTEGER NOT NULL DEFAULT 0,
                        passed INTEGER NOT NULL DEFAULT 0,
                        failed INTEGER NOT NULL DEFAULT 0,
                        pass_rate REAL NOT NULL DEFAULT 0.0,
                        avg_elapsed_ms INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        started_at TEXT NOT NULL,
                        finished_at TEXT
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS eval_results (
                        result_id TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        case_id TEXT NOT NULL,
                        case_name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        passed INTEGER NOT NULL DEFAULT 0,
                        detail TEXT NOT NULL DEFAULT '',
                        elapsed_ms INTEGER NOT NULL DEFAULT 0,
                        tokens INTEGER NOT NULL DEFAULT 0,
                        output_preview TEXT NOT NULL DEFAULT ''
                    )
                """)
        self._seed_defaults()

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    def get_judge_raw(self) -> dict[str, Any]:
        if self.path is None:
            return dict(self._mem_judge)
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM eval_judge_config WHERE id = 1").fetchone()
        if row is None:
            return {
                "enabled": False,
                "endpoint": DEFAULT_JEV_ENDPOINT,
                "model": DEFAULT_JEV_MODEL,
                "api_key": "",
                "updated_at": None,
            }
        return {
            "enabled": bool(row["enabled"]),
            "endpoint": row["endpoint"] or DEFAULT_JEV_ENDPOINT,
            "model": row["model"] or DEFAULT_JEV_MODEL,
            "api_key": row["api_key"] or "",
            "updated_at": row["updated_at"],
        }

    def get_judge_public(self, *, fallback_key_available: bool = False) -> dict[str, Any]:
        raw = self.get_judge_raw()
        return {
            "enabled": raw["enabled"],
            "endpoint": raw["endpoint"],
            "model": raw["model"],
            "api_key_configured": bool(raw["api_key"]),
            "fallback_key_available": bool(fallback_key_available),
            "ready": bool(raw["enabled"] and (raw["api_key"] or fallback_key_available)),
            "updated_at": raw["updated_at"],
        }

    def save_judge_config(self, body: EvalJudgeUpdate) -> dict[str, Any]:
        prev = self.get_judge_raw()
        if body.clear_api_key:
            key = ""
        elif body.api_key is not None and body.api_key.strip() != "":
            key = body.api_key.strip()
        else:
            key = prev["api_key"]
        now = _NOW()
        if self.path is None:
            self._mem_judge = {
                "enabled": bool(body.enabled),
                "endpoint": body.endpoint,
                "model": body.model,
                "api_key": key,
                "updated_at": now,
            }
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO eval_judge_config (id, enabled, endpoint, model, api_key, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        enabled=excluded.enabled,
                        endpoint=excluded.endpoint,
                        model=excluded.model,
                        api_key=excluded.api_key,
                        updated_at=excluded.updated_at
                """, (1 if body.enabled else 0, body.endpoint, body.model, key, now))
        return self.get_judge_public()

    def judge_secrets(self) -> list[str]:
        key = self.get_judge_raw().get("api_key") or ""
        return [key] if key else []

    def _seed_defaults(self) -> None:
        existing = {c["case_id"] for c in self.list_cases()}
        now = _NOW()
        for item in DEFAULT_EVAL_CASES:
            if item["case_id"] in existing:
                continue
            row = {
                "case_id": item["case_id"],
                "name": item["name"],
                "category": item["category"],
                "prompt": item["prompt"],
                "rule_check": item["rule_check"],
                "expected_json": json.dumps(item.get("expected") or {}, ensure_ascii=False),
                "enabled": 1,
                "builtin": 1,
                "created_at": now,
                "updated_at": now,
            }
            if self.path is None:
                self._mem_cases[row["case_id"]] = row
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute("""
                        INSERT OR IGNORE INTO eval_cases (
                            case_id, name, category, prompt, rule_check,
                            expected_json, enabled, builtin, created_at, updated_at
                        ) VALUES (
                            :case_id, :name, :category, :prompt, :rule_check,
                            :expected_json, :enabled, :builtin, :created_at, :updated_at
                        )
                    """, row)

    @staticmethod
    def _case_public(row: dict[str, Any]) -> dict[str, Any]:
        expected = {}
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(row.get("expected_json") or "{}")
            if isinstance(parsed, dict):
                expected = parsed
        return {
            "case_id": row["case_id"],
            "name": row["name"],
            "category": row["category"],
            "prompt": row["prompt"],
            "rule_check": row["rule_check"],
            "expected": expected,
            "enabled": bool(row["enabled"]),
            "builtin": bool(row["builtin"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_cases(
        self,
        *,
        category: str | None = None,
        enabled_only: bool = False,
        live_only: bool = False,
    ) -> list[dict[str, Any]]:
        if self.path is None:
            items = [self._case_public(r) for r in self._mem_cases.values()]
        else:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT * FROM eval_cases ORDER BY builtin DESC, created_at ASC").fetchall()
            items = [self._case_public(dict(r)) for r in rows]
        if live_only:
            items = [c for c in items if c.get("rule_check") not in _INTERNAL_RULE_CHECKS]
        if category:
            items = [c for c in items if c["category"] == category]
        if enabled_only:
            items = [c for c in items if c["enabled"]]
        return items

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        if self.path is None:
            row = self._mem_cases.get(case_id)
            return self._case_public(row) if row else None
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM eval_cases WHERE case_id=?", (case_id,)).fetchone()
        return self._case_public(dict(row)) if row else None

    def upsert_case(self, body: EvalCaseUpsert, *, case_id: str | None = None) -> dict[str, Any]:
        existing = self.get_case(case_id) if case_id else None
        if case_id and existing is None:
            raise ProviderError(404, "eval_case_not_found", "评测用例不存在。")
        cid = case_id or f"case_{uuid4().hex[:10]}"
        now = _NOW()
        row = {
            "case_id": cid,
            "name": body.name,
            "category": body.category or "custom",
            "prompt": body.prompt,
            "rule_check": body.rule_check or "custom_live",
            "expected_json": json.dumps(body.expected, ensure_ascii=False),
            "enabled": 1 if body.enabled else 0,
            "builtin": 1 if (existing and existing["builtin"]) else 0,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        if self.path is None:
            self._mem_cases[cid] = row
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO eval_cases (
                        case_id, name, category, prompt, rule_check,
                        expected_json, enabled, builtin, created_at, updated_at
                    ) VALUES (
                        :case_id, :name, :category, :prompt, :rule_check,
                        :expected_json, :enabled, :builtin, :created_at, :updated_at
                    )
                    ON CONFLICT(case_id) DO UPDATE SET
                        name=excluded.name,
                        category=excluded.category,
                        prompt=excluded.prompt,
                        rule_check=excluded.rule_check,
                        expected_json=excluded.expected_json,
                        enabled=excluded.enabled,
                        updated_at=excluded.updated_at
                """, row)
        result = self.get_case(cid)
        assert result is not None
        return result

    def delete_case(self, case_id: str) -> None:
        if self.get_case(case_id) is None:
            raise ProviderError(404, "eval_case_not_found", "评测用例不存在。")
        if self.path is None:
            self._mem_cases.pop(case_id, None)
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM eval_cases WHERE case_id=?", (case_id,))

    def create_run(self, *, mode: str, model: str, total: int) -> dict[str, Any]:
        run_id = f"run_{uuid4().hex[:10]}"
        row = {
            "run_id": run_id,
            "mode": mode,
            "model": model,
            "status": "running",
            "total": total,
            "passed": 0,
            "failed": 0,
            "pass_rate": 0.0,
            "avg_elapsed_ms": 0,
            "total_tokens": 0,
            "started_at": _NOW(),
            "finished_at": None,
        }
        if self.path is None:
            self._mem_runs[run_id] = row
            self._mem_results[run_id] = []
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO eval_runs (
                        run_id, mode, model, status, total, passed, failed,
                        pass_rate, avg_elapsed_ms, total_tokens, started_at, finished_at
                    ) VALUES (
                        :run_id, :mode, :model, :status, :total, :passed, :failed,
                        :pass_rate, :avg_elapsed_ms, :total_tokens, :started_at, :finished_at
                    )
                """, row)
        return dict(row)

    def add_result(self, run_id: str, item: dict[str, Any]) -> None:
        row = {
            "result_id": uuid4().hex[:12],
            "run_id": run_id,
            "case_id": item["case_id"],
            "case_name": item["case_name"],
            "category": item["category"],
            "passed": 1 if item["passed"] else 0,
            "detail": str(item.get("detail") or "")[:400],
            "elapsed_ms": int(item.get("elapsed_ms") or 0),
            "tokens": int(item.get("tokens") or 0),
            "output_preview": str(item.get("output_preview") or "")[:400],
        }
        if self.path is None:
            self._mem_results.setdefault(run_id, []).append(row)
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO eval_results (
                        result_id, run_id, case_id, case_name, category,
                        passed, detail, elapsed_ms, tokens, output_preview
                    ) VALUES (
                        :result_id, :run_id, :case_id, :case_name, :category,
                        :passed, :detail, :elapsed_ms, :tokens, :output_preview
                    )
                """, row)

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        passed: int,
        failed: int,
        avg_elapsed_ms: int,
        total_tokens: int,
    ) -> dict[str, Any]:
        total = max(passed + failed, 0)
        rate = round((passed / total) * 100.0, 1) if total > 0 else 0.0
        finished_at = _NOW()
        if self.path is None:
            row = self._mem_runs[run_id]
            row.update(
                status=status,
                total=total,
                passed=passed,
                failed=failed,
                pass_rate=rate,
                avg_elapsed_ms=avg_elapsed_ms,
                total_tokens=total_tokens,
                finished_at=finished_at,
            )
            return dict(row)
        with closing(self._connect()) as conn, conn:
            conn.execute("""
                UPDATE eval_runs
                SET status=?, total=?, passed=?, failed=?, pass_rate=?,
                    avg_elapsed_ms=?, total_tokens=?, finished_at=?
                WHERE run_id=?
            """, (status, total, passed, failed, rate, avg_elapsed_ms, total_tokens, finished_at, run_id))
        return self.get_run(run_id)

    def list_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        if self.path is None:
            rows = sorted(self._mem_runs.values(), key=lambda r: r["started_at"], reverse=True)[:limit]
            return [dict(r) for r in rows]
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY started_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id: str) -> dict[str, Any]:
        if self.path is None:
            run = self._mem_runs.get(run_id)
            if run is None:
                raise ProviderError(404, "eval_run_not_found", "评测记录不存在。")
            results = [{**r, "passed": bool(r["passed"])} for r in self._mem_results.get(run_id, [])]
            return {**run, "results": results}
        with closing(self._connect()) as conn:
            run_row = conn.execute("SELECT * FROM eval_runs WHERE run_id=?", (run_id,)).fetchone()
            if run_row is None:
                raise ProviderError(404, "eval_run_not_found", "评测记录不存在。")
            res_rows = conn.execute(
                "SELECT * FROM eval_results WHERE run_id=? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        return {
            **dict(run_row),
            "results": [{**dict(r), "passed": bool(r["passed"])} for r in res_rows],
        }


class _DummyTool:
    def __init__(self, name: str, description: str = "", permission: str = "read"):
        self.spec = ToolSpec(
            name,
            description or name,
            {"type": "object", "properties": {"q": {"type": "string"}}, "additionalProperties": True},
            permission=permission,
        )

    async def run(self, arguments: dict[str, Any], *, trace: dict | None = None) -> dict[str, Any]:
        return {"ok": True, "arguments": arguments}


def _build_synthetic_registry() -> ToolRegistry:
    tools = [
        _DummyTool("web_search", "联网搜索实时新闻与价格"),
        _DummyTool("get_weather", "查询城市天气预报"),
        _DummyTool("search_personal_knowledge", "检索个人知识库"),
        _DummyTool("search_m5stack", "检索 M5Stack 官方资料"),
        _DummyTool("desktop_open", "打开电脑应用或网页", permission="write"),
        _DummyTool("desktop_inspect_screen", "截取屏幕画面与控件树", permission="read"),
        _DummyTool("manage_memory", "管理跨会话长期记忆", permission="local"),
        _DummyTool("_load_skill", "加载技能手册", permission="read"),
        _DummyTool("external_delete_record", "删除外部业务记录", permission="write"),
    ]
    return ToolRegistry(tools)


async def evaluate_rule_case(
    case: dict[str, Any],
    *,
    skill_store: SkillStore | None = None,
    settings: Any = None,
) -> tuple[bool, str, str]:
    """Deterministic, zero-token Harness rule check."""
    check = case.get("rule_check") or "custom_live"
    prompt = case.get("prompt") or ""
    expected = case.get("expected") or {}
    reg = _build_synthetic_registry()
    ctx = TurnTools(reg, None, [], uuid4(), uuid4(), "eval", prompt, tool_gateway=ToolGateway())

    if check == "no_tool_initial":
        sel = TextToolSelection(ctx)
        forbidden = set(expected.get("forbid_tools") or [])
        hits = sorted(set(sel.active_names()) & forbidden)
        if not hits:
            return True, "未误触发业务工具", f"初始激活：{sel.active_names()}"
        return False, f"误触发工具：{', '.join(hits)}", f"初始激活：{sel.active_names()}"

    if check == "initial_tool_hit":
        sel = TextToolSelection(ctx)
        required = set(expected.get("require_tools") or [])
        active = set(sel.active_names())
        missing = sorted(required - active)
        if not missing:
            return True, f"命中目标工具：{', '.join(sorted(required))}", f"初始激活：{sorted(active)}"
        return False, f"未命中工具：{', '.join(missing)}", f"初始激活：{sorted(active)}"

    if check == "skill_progressive_disclosure":
        store = skill_store or SkillStore(None)
        slug = str(expected.get("skill_slug") or "feishu-wechat-ops")
        catalog = store.catalog_prompt_block()
        guide = desktop_task_guide(prompt, skill_store=store)
        ok = (slug in catalog) and bool(guide)
        return (
            ok,
            "目录包含技能且按需匹配命中" if ok else "技能目录或按需加载未命中",
            f"目录长度 {len(catalog)} 字，引导长度 {len(guide)} 字",
        )

    if check == "mcp_permission_read":
        p1 = infer_mcp_permission({"name": "search_issues", "annotations": {"readOnlyHint": True}})
        p2 = infer_mcp_permission({"name": "get_calendar_events"})
        ok = p1 == "read" and p2 == "read"
        return ok, f"推断结果：{p1}, {p2}", f"readOnlyHint→{p1}, get_*→{p2}"

    if check == "mcp_permission_write":
        p1 = infer_mcp_permission({"name": "delete_page", "annotations": {"destructiveHint": True}})
        p2 = infer_mcp_permission({"name": "ambiguous_action"})
        ok = p1 == "write" and p2 == "write"
        return ok, f"推断结果：{p1}, {p2}", f"destructiveHint→{p1}, ambiguous→{p2}"

    if check == "write_confirmation_gate":
        gateway = ToolGateway()
        try:
            await gateway.execute_conversational(
                reg,
                name="external_delete_record",
                arguments={"q": "id=1"},
                session_id=uuid4(),
                turn_id=uuid4(),
            )
            return False, "写操作未被拦截", "直接放行（异常）"
        except SideEffectConfirmationRequired as exc:
            ok = exc.code == expected.get("blocked_code", "confirmation_required")
            return ok, f"已拦截并返回 {exc.code}", exc.message[:140]

    if check == "memory_dedup_and_inject":
        mem = MemoryStore(None)
        mem.upsert_memory(MemoryUpsert(category="preference", content="平时优先用飞书沟通", source="explicit"))
        mem.upsert_memory(MemoryUpsert(category="preference", content="平时优先用飞书沟通。", source="auto"))
        items = mem.list_memories()
        block = mem.format_stable_block()
        ok = len(items) == 1 and "飞书沟通" in block
        return ok, f"去重后条目数 {len(items)}", block[:140]

    if check == "gateway_output_pruning":
        big = {"records": [{"id": i, "body": "x" * 300} for i in range(60)]}
        pruned = prune_tool_output(big, max_chars=6000)
        size = len(json.dumps(pruned, ensure_ascii=False))
        ok = size <= int(expected.get("max_chars") or 6500)
        return ok, f"裁剪后长度 {size} 字", f"原长度 >18000 字 → {size} 字"

    if check == "history_tool_folding":
        msgs = [
            {"role": "tool", "tool_call_id": f"c{i}", "content": json.dumps({"data": "a" * 1200})}
            for i in range(5)
        ]
        folded = _fold_prior_tool_messages(msgs, keep_recent=3)
        ok = folded >= int(expected.get("min_folded") or 1)
        return ok, f"已折叠 {folded} 条早期大报文", f"最早报文长度降至 {len(msgs[0]['content'])} 字"

    if check == "prompt_prefix_cache_stable":
        p1 = build_system_prompt(settings, "text", ["web_search"], memory_block="\n- [偏好] 简洁回答", skill_catalog_block="\n- demo: 示例")
        p2 = build_system_prompt(settings, "text", ["web_search"], memory_block="\n- [偏好] 简洁回答", skill_catalog_block="\n- demo: 示例")
        ok = p1 == p2 and ("2026-" not in p1)
        return ok, "前缀字节级一致且不含动态时间戳" if ok else "前缀存在动态漂移", f"长度 {len(p1)} 字"

    # Custom case in rules mode: check expected_tools against TextToolSelection
    exp_tools = set(expected.get("expected_tools") or [])
    if exp_tools:
        sel = TextToolSelection(ctx)
        active = set(sel.active_names())
        missing = sorted(exp_tools - active)
        ok = not missing
        return ok, ("工具路由命中" if ok else f"未命中：{', '.join(missing)}"), f"初始激活：{sorted(active)}"
    return True, "自定义用例在本地规则模式下已就绪（切换真实模型模式可测完整回答）", prompt[:120]


class EvalRunner:
    """Runs eval suites in background with cancellation support."""

    def __init__(self, store: EvalStore):
        self.store = store
        self._tasks: dict[str, asyncio.Task] = {}

    def is_running(self, run_id: str) -> bool:
        task = self._tasks.get(run_id)
        return task is not None and not task.done()

    def cancel(self, run_id: str) -> bool:
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    def start(
        self,
        *,
        mode: str,
        cases: list[dict[str, Any]],
        provider: Any = None,
        settings: Any = None,
        skill_store: SkillStore | None = None,
        memory_store: MemoryStore | None = None,
        judge_client: JevJudgeClient | None = None,
    ) -> dict[str, Any]:
        base_model = getattr(settings, "model", "") or getattr(settings, "rt_model", "") or "当前模型"
        model_label = (
            "本地规则"
            if mode == "rules"
            else (f"{base_model} · 裁判 {judge_client.model}" if judge_client is not None else base_model)
        )
        run = self.store.create_run(mode=mode, model=model_label, total=len(cases))
        run_id = run["run_id"]

        async def _execute() -> None:
            passed = 0
            failed = 0
            total_ms = 0
            total_tokens = 0
            status = "completed"
            try:
                for case in cases:
                    t0 = perf_counter()
                    ok = False
                    detail = ""
                    preview = ""
                    tokens = 0
                    if mode == "rules":
                        ok, detail, preview = await evaluate_rule_case(
                            case,
                            skill_store=skill_store,
                            settings=settings,
                        )
                    else:
                        if provider is None:
                            ok = False
                            detail = "尚未配置可用对话模型。"
                        else:
                            mem_block = memory_store.format_stable_block() if memory_store is not None else ""
                            sk_block = skill_store.catalog_prompt_block() if skill_store is not None else ""
                            sys_prompt = build_system_prompt(
                                settings,
                                "text",
                                [],
                                memory_block=mem_block,
                                skill_catalog_block=sk_block,
                            )
                            try:
                                comp = await provider.complete([
                                    {"role": "system", "content": sys_prompt},
                                    {"role": "user", "content": case["prompt"]},
                                ])
                                reply = (getattr(comp, "reply", "") or "").strip()
                                preview = reply[:240]
                                usage = getattr(comp, "usage", None)
                                tokens = int(getattr(usage, "total_tokens", 0) or 0)
                                expected = case.get("expected") or {}
                                kws = [str(k).strip() for k in (expected.get("expected_keywords") or []) if str(k).strip()]
                                if not reply:
                                    ok = False
                                    detail = "模型返回空内容"
                                elif kws and any(k.lower() not in reply.lower() for k in kws):
                                    missing = [k for k in kws if k.lower() not in reply.lower()]
                                    ok = False
                                    detail = f"缺少关键词：{', '.join(missing)}"
                                elif judge_client is not None:
                                    try:
                                        verdict = await judge_client.evaluate_reply(case["prompt"], reply)
                                        ok = bool(verdict["passed"])
                                        detail = verdict["detail"]
                                        tokens += int(verdict.get("tokens") or 0)
                                    except ProviderError as jerr:
                                        ok = False
                                        detail = f"裁判打分失败：{jerr.message}"
                                else:
                                    ok = True
                                    detail = "命中期望关键词" if kws else "模型已有效回复"
                            except Exception as exc:
                                ok = False
                                detail = f"模型调用失败：{type(exc).__name__}"
                    elapsed_ms = int((perf_counter() - t0) * 1000)
                    total_ms += elapsed_ms
                    total_tokens += tokens
                    if ok:
                        passed += 1
                    else:
                        failed += 1
                    self.store.add_result(
                        run_id,
                        {
                            "case_id": case["case_id"],
                            "case_name": case["name"],
                            "category": case["category"],
                            "passed": ok,
                            "detail": detail,
                            "elapsed_ms": elapsed_ms,
                            "tokens": tokens,
                            "output_preview": preview,
                        },
                    )
            except asyncio.CancelledError:
                status = "cancelled"
            except Exception as exc:
                status = "error"
                self.store.add_result(
                    run_id,
                    {
                        "case_id": "_runner_error",
                        "case_name": "评测执行异常",
                        "category": "system",
                        "passed": False,
                        "detail": str(exc)[:200],
                        "elapsed_ms": 0,
                        "tokens": 0,
                        "output_preview": "",
                    },
                )
            finally:
                done_count = passed + failed
                avg_ms = int(total_ms / done_count) if done_count else 0
                self.store.finish_run(
                    run_id,
                    status=status,
                    passed=passed,
                    failed=failed,
                    avg_elapsed_ms=avg_ms,
                    total_tokens=total_tokens,
                )
                self._tasks.pop(run_id, None)

        task = asyncio.create_task(_execute())
        self._tasks[run_id] = task
        return run
