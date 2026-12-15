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
