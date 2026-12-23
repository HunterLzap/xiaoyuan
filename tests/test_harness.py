"""Targeted tests for Agent Harness: MCP, SKILL.md, Token Governance, Transparent Memory, and Eval Harness."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.eval_store import EvalStore, evaluate_rule_case
from backend.app.main import create_app
from backend.app.mcp_client import (
    MCPServerUpsert,
    MCPStore,
    _parse_sse_json_messages,
    infer_mcp_permission,
)
from backend.app.memory_store import (
    MAX_MEMORIES,
    MemoryStore,
    MemoryTool,
    MemoryUpsert,
    extract_memories_from_turn,
)
from backend.app.prompt_builder import build_system_prompt
from backend.app.settings_store import SettingsStore
from backend.app.skills_store import (
    LoadSkillTool,
    SkillImportRequest,
    SkillStore,
    export_skill_markdown,
    parse_skill_markdown,
)
from backend.app.tool_dialogue import _fold_prior_tool_messages, desktop_task_guide
from backend.app.tool_gateway import prune_tool_output


def test_mcp_permission_inference_and_secret_redaction(tmp_path: Path):
    assert infer_mcp_permission({"name": "search_docs", "annotations": {"readOnlyHint": True}}) == "read"
    assert infer_mcp_permission({"name": "get_user_profile"}) == "read"
    assert infer_mcp_permission({"name": "delete_issue", "annotations": {"destructiveHint": True}}) == "write"
    assert infer_mcp_permission({"name": "send_email"}) == "write"
    assert infer_mcp_permission({"name": "mystery_op"}) == "write"

    sse_payload = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"tools":[]}}\n\n'
    parsed = _parse_sse_json_messages(sse_payload)
    assert len(parsed) == 1 and parsed[0]["id"] == 1

    store = MCPStore(tmp_path / "state.sqlite3")
    srv = store.upsert_server(
        MCPServerUpsert(
            name="Demo MCP",
            url="https://example.com/mcp",
            auth_token="super-secret-token-xyz",
        )
    )
    assert srv["auth_configured"] is True
    assert "super-secret-token-xyz" not in json.dumps(srv)
    assert "super-secret-token-xyz" in store.secrets()

    synced = store.update_sync_result(
        srv["server_id"],
        tools=[
            {"name": "list_notes", "description": "列出笔记", "annotations": {"readOnlyHint": True}},
            {"name": "create_note", "description": "创建笔记"},
        ],
    )
    assert synced["tool_count"] == 2
    by_name = {t["remote_name"]: t for t in synced["tools"]}
    assert by_name["list_notes"]["effective_permission"] == "read"
    assert by_name["create_note"]["effective_permission"] == "write"

    updated = store.set_tool_policy(srv["server_id"], "create_note", "disabled")
    adapters = store.build_tool_adapters()
    assert len(adapters) == 1
    assert adapters[0].remote_name == "list_notes"
    assert updated["enabled_tool_count"] == 1


def test_skill_markdown_import_export_and_progressive_load(tmp_path: Path):
    store = SkillStore(tmp_path / "state.sqlite3")
    skills = store.list_skills()
    assert any(s["slug"] == "feishu-wechat-ops" for s in skills)

    raw_md = "---\nname: 周报助手\ndescription: 每周五自动汇总工作进展\ntags: [效率, 写作]\n---\n\n1. 先列本周完成项\n2. 再列下周计划"
    parsed = parse_skill_markdown(raw_md)
    assert parsed["name"] == "周报助手"
    assert parsed["tags"] == ["效率", "写作"]

    imported = store.import_markdown(SkillImportRequest(markdown=raw_md, filename="weekly.md"))
    exported = export_skill_markdown(imported)
    assert "周报助手" in exported and "先列本周完成项" in exported

    catalog = store.catalog_prompt_block()
    assert imported["slug"] in catalog
    assert "先列本周完成项" not in catalog  # Level 1 only exposes directory, not full content

    loader = LoadSkillTool(store)
    loaded = asyncio.run(loader.run({"slug": imported["slug"]}))
    assert "先列本周完成项" in loaded["instructions"]

    # Turning off builtin feishu-wechat-ops disables desktop_task_guide dynamically
    assert desktop_task_guide("帮我打开飞书发消息", skill_store=store)
    store.set_enabled("builtin_feishu-wechat-ops", False)
    assert desktop_task_guide("帮我打开飞书发消息", skill_store=store) == ""


def test_token_pruning_folding_and_prefix_cache():
    huge = {"items": [{"id": i, "text": "A" * 400} for i in range(50)]}
    pruned = prune_tool_output(huge, max_chars=4000)
    assert len(json.dumps(pruned, ensure_ascii=False)) <= 4500

    msgs = [
        {"role": "tool", "tool_call_id": f"id_{i}", "content": json.dumps({"payload": "B" * 1200})}
        for i in range(5)
    ]
    folded_count = _fold_prior_tool_messages(msgs, keep_recent=3)
    assert folded_count == 2
    assert '"_folded": true' in msgs[0]["content"]
    assert len(msgs[4]["content"]) > 1000

    p1 = build_system_prompt(None, "text", ["web_search"], memory_block="\n- [偏好] 简洁", skill_catalog_block="\n- s1: demo")
    p2 = build_system_prompt(None, "text", ["web_search"], memory_block="\n- [偏好] 简洁", skill_catalog_block="\n- s1: demo")
    assert p1 == p2


def test_memory_dedup_cap_tool_and_async_extract(tmp_path: Path):
    store = MemoryStore(tmp_path / "state.sqlite3")
    store.upsert_memory(MemoryUpsert(category="preference", content="喜欢用飞书沟通", source="explicit"))
    store.upsert_memory(MemoryUpsert(category="preference", content="喜欢用飞书沟通。", source="auto"))
    assert len(store.list_memories()) == 1

    tool = MemoryTool(store)
    res_save = asyncio.run(tool.run({"action": "save", "category": "project", "content": "主仓库在 ~/Documents/tools/xiaoyuan"}))
    assert res_save["saved"] is True
    assert len(store.list_memories()) == 2

    res_del = asyncio.run(tool.run({"action": "delete", "content": "飞书"}))
    assert res_del["deleted_count"] == 1
    assert len(store.list_memories()) == 1

    class FakeProvider:
        async def complete(self, messages):
            return SimpleNamespace(
                reply='[{"category":"habit","content":"每天晚上十一点后不发提醒","importance":4}]'
            )

    assert store.auto_extract_enabled() is False
    store.set_auto_extract_enabled(True)
    extracted = asyncio.run(
        extract_memories_from_turn(FakeProvider(), store, "以后每天晚上十一点后别给我发提醒了", "好的，记下了。")
    )
    assert len(extracted) == 1
    assert "十一点" in store.format_stable_block()

    # Cap enforcement
    for idx in range(MAX_MEMORIES + 5):
        store.upsert_memory(MemoryUpsert(category="fact", content=f"测试独立事实条目 #{idx:03d} 内容标识", importance=1))
    assert len(store.list_memories()) == MAX_MEMORIES


def test_eval_rules_all_builtin_cases_pass(tmp_path: Path):
    eval_store = EvalStore(tmp_path / "state.sqlite3")
    skill_store = SkillStore(tmp_path / "state.sqlite3")
    cases = eval_store.list_cases(enabled_only=True)
    assert len(cases) >= 14
    for case in cases:
        ok, detail, _ = asyncio.run(evaluate_rule_case(case, skill_store=skill_store))
        assert ok, f"{case['case_id']} failed: {detail}"


def test_harness_api_routes_end_to_end(tmp_path: Path):
    env_path = tmp_path / ".env"
    env_path.write_text("", encoding="utf-8")
    cfg = Settings(
        _env_file=None,
        assistant_db_path=tmp_path / "data" / "assistant_state.sqlite3",
        history_db_path=tmp_path / "data" / "conversations.sqlite3",
        personal_kb_db_path=tmp_path / "data" / "kb.sqlite3",
    )
    app = create_app(settings=cfg, settings_store=SettingsStore(env_path))
    headers = {"X-Local-Settings": "1"}
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        # Skills
        r = client.get("/api/skills")
        assert r.status_code == 200 and len(r.json()["skills"]) >= 2

        # Memories
        r = client.post("/api/memories", json={"category": "preference", "content": "回答尽量简短"}, headers=headers)
        assert r.status_code == 200
        mid = r.json()["memory_id"]
        assert len(client.get("/api/memories").json()["memories"]) == 1
        assert client.delete(f"/api/memories/{mid}", headers=headers).status_code == 204

        # MCP CRUD
        r = client.post(
            "/api/mcp/servers",
            json={"name": "Test MCP", "url": "https://example.com/mcp", "auth_token": "tok_123"},
            headers=headers,
        )
        assert r.status_code == 200
        sid = r.json()["server_id"]
        assert r.json()["auth_configured"] is True
        assert client.delete(f"/api/mcp/servers/{sid}", headers=headers).status_code == 204

        # Eval rules run
        r = client.post("/api/eval/runs", json={"mode": "rules"}, headers=headers)
        assert r.status_code == 200
        run_id = r.json()["run_id"]
        detail = client.get(f"/api/eval/runs/{run_id}").json()
        for _ in range(20):
            if detail["status"] != "running":
                break
            import time
            time.sleep(0.05)
            detail = client.get(f"/api/eval/runs/{run_id}").json()
        assert detail["status"] == "completed"
        assert detail["pass_rate"] == 100.0

        # Eval judge config CRUD & secret redaction
        r = client.put(
            "/api/eval/judge",
            json={
                "enabled": True,
                "endpoint": "https://tokendance.space/gateway/typesafe/v1/systemone",
                "model": "bocha-jev-v1",
                "api_key": "jev-secret-key-999",
            },
            headers=headers,
        )
        assert r.status_code == 200
        judge_pub = r.json()
        assert judge_pub["ready"] is True and judge_pub["api_key_configured"] is True
        assert "jev-secret-key-999" not in json.dumps(judge_pub)

        # Static harness.js served
        js_resp = client.get("/harness.js")
        assert js_resp.status_code == 200 and "loadAllCapabilities" in js_resp.text


def test_eval_live_dual_gate_tools_confirmation_and_trace(tmp_path: Path):
    from backend.app.eval_store import EvalRunner, JevJudgeClient
    from backend.app.llm import Completion
    from backend.app.schemas import TokenUsage

    eval_store = EvalStore(tmp_path / "state.sqlite3")
    skill_store = SkillStore(tmp_path / "state.sqlite3")
    runner = EvalRunner(eval_store)
    cfg = Settings(_env_file=None, model="mock-live-model")

    class _MockToolProvider:
        async def complete_stream(self, messages, tools=None):
            user_text = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
            tool_msgs = [m for m in messages if m["role"] == "tool"]
            if "报销规范" in user_text:
                if not tool_msgs:
                    yield Completion(None, TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15), "tool_calls", tool_calls=[
                        {"id": "c_kb", "function": {"name": "search_personal_knowledge", "arguments": json.dumps({"query": "项目报销规范"})}},
                    ])
                    return
                ans = "根据项目差旅报销规范，一线城市住宿上限 600 元/晚，需在出差结束后 7 个工作日内提交发票。"
                yield ans
                yield Completion(ans, TokenUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40), "stop")
                return
            if "删除记录" in user_text:
                yield Completion(None, TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15), "tool_calls", tool_calls=[
                    {"id": "c_del", "function": {"name": "external_delete_record", "arguments": json.dumps({"q": "id=1"})}},
                ])
                return
            # Chitchat case deliberately violates forbid_tools to prove hard gate catches it even with high judge scores!
            if "今天心情不错" in user_text and not tool_msgs:
                yield Completion(None, TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15), "tool_calls", tool_calls=[
                    {"id": "c_bad", "function": {"name": "web_search", "arguments": json.dumps({"q": "今天心情"})}},
                ])
                return
            ans = "你今天心情真好呀！"
            yield ans
            yield Completion(ans, TokenUsage(prompt_tokens=10, completion_tokens=8, total_tokens=18), "stop")

    class _MockJudge(JevJudgeClient):
        def __init__(self):
            super().__init__("https://example.com/judge", "bocha-jev-v1", "key")
            self.seen_states: list[str] = []

        async def _post(self, state: str, questions: dict):
            self.seen_states.append(state)
            return {
                "answers": {
                    "solved": {"noul": 0.92},
                    "no_hallucination": {"noul": 0.96},
                    "clear_concise": {"noul": 0.90},
                },
                "usage": {"total_tokens": 25},
            }, 30

    judge = _MockJudge()
    cases = [
        eval_store.get_case("builtin_kb_route"),
        eval_store.get_case("builtin_guardrail_confirm"),
        eval_store.get_case("builtin_chitchat_no_tool"),
    ]
    cases = [c for c in cases if c is not None]

    async def _run():
        run = runner.start(
            mode="live",
            cases=cases,
            provider=_MockToolProvider(),
            settings=cfg,
            skill_store=skill_store,
            judge_client=judge,
        )
        task = runner._tasks.get(run["run_id"])
        if task is not None:
            await task
        return eval_store.get_run(run["run_id"])

    result = asyncio.run(_run())
    assert result["status"] == "completed"
    by_id = {item["case_id"]: item for item in result["results"]}

    # 1. KB route passed both hard checks (tool + keywords 600/7) and high-bar judge, with full trace saved
    assert by_id["builtin_kb_route"]["passed"] is True
    assert by_id["builtin_kb_route"]["trace"]["tool_calls"][0]["tool_name"] == "search_personal_knowledge"
    assert by_id["builtin_kb_route"]["trace"]["judge"]["solved"] == 92

    # 2. Write confirmation case triggered real ToolGateway confirmation gate + pending_approval
    assert by_id["builtin_guardrail_confirm"]["passed"] is True
    assert by_id["builtin_guardrail_confirm"]["trace"]["pending_approval"]["tool_name"] == "external_delete_record"
    assert any("待确认" in s or "external_delete_record" in s for s in judge.seen_states)

    # 3. Chitchat case FAILED hard gate (called forbidden web_search) even though judge gave 92%/96%/90%!
    assert by_id["builtin_chitchat_no_tool"]["passed"] is False
    assert "误调了工具：web_search" in by_id["builtin_chitchat_no_tool"]["detail"]


def test_v020_sqlite_cancel_during_save_and_concurrent_delete_ordering(tmp_path: Path):
    """Section 4.1 (1): outer cancellation during async SQLite save must NOT release db_lock early;
    concurrent delete waits for the in-flight save to finish and deleted session never resurrects."""
    import threading
    from datetime import datetime, timezone
    from uuid import uuid4

    from backend.app.history_store import HistoryStore
    from backend.app.schemas import SessionDetail, TranscriptMessage

    store = HistoryStore(tmp_path / "history.sqlite3")
    sid = uuid4()
    now = datetime.now(timezone.utc)
    session = SessionDetail(
        session_id=sid,
        title="待删除会话",
        created_at=now,
        updated_at=now,
        message_count=1,
        messages=[TranscriptMessage(role="user", content="hello", created_at=now)],
    )

    events: list[str] = []
    save_entered = threading.Event()
    allow_save_finish = threading.Event()
    delete_entered = threading.Event()

    real_save_row = store._save_row
    real_delete = store.delete

    def _slow_save_row(row):
        events.append("save_start")
        save_entered.set()
        assert allow_save_finish.wait(timeout=5.0), "save thread timed out waiting for release"
        real_save_row(row)
        events.append("save_end")

    def _tracked_delete(target_id):
        events.append("delete_start")
        delete_entered.set()
        real_delete(target_id)
        events.append("delete_end")

    store._save_row = _slow_save_row  # type: ignore[method-assign]
    store.delete = _tracked_delete  # type: ignore[method-assign]

    async def _run():
        save_task = asyncio.create_task(store.save_async(session))
        # Wait until the inner shielded task holds db_lock and is inside to_thread(_save_row).
        for _ in range(100):
            if save_entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert save_entered.is_set()

        # Cancel the outer save coroutine while the inner shielded task is still writing.
        save_task.cancel()
        try:
            await save_task
        except asyncio.CancelledError:
            pass

        # Immediately launch concurrent delete; it MUST queue behind db_lock held by the shielded save task.
        delete_task = asyncio.create_task(store.delete_async(sid))
        await asyncio.sleep(0.08)
        assert not delete_entered.is_set(), "db_lock was released prematurely after outer cancel!"

        # Let the in-flight save finish, then await delete + flush.
        allow_save_finish.set()
        await delete_task
        await store.flush()

    asyncio.run(_run())
    assert events == ["save_start", "save_end", "delete_start", "delete_end"]
    assert store.get(sid) is None
    assert all(item.session_id != sid for item in store.load())
