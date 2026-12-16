"""Unified FastAPI routes for MCP servers, SKILL.md manuals, transparent long-term memories, and Eval Harness."""
from __future__ import annotations

from collections.abc import Callable
from fastapi import FastAPI, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict

from .eval_store import EvalCaseUpsert, EvalFromSessionRequest, EvalJudgeUpdate, EvalRunStartRequest, JevJudgeClient
from .llm import ProviderError
from .mcp_client import MCPServerUpsert, MCPToolPolicyUpdate
from .memory_store import CATEGORY_LABELS, MAX_MEMORIES, MemorySettingsUpdate, MemoryUpsert
from .skills_store import SkillImportRequest, SkillUpsert, export_skill_markdown


class _ToggleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def register_harness_routes(app: FastAPI, *, refresh_tools: Callable[[], None]) -> None:
    # ------------------------------------------------------------------
    # MCP Servers
    # ------------------------------------------------------------------
    @app.get("/api/mcp/servers")
    async def list_mcp_servers():
        return {"servers": app.state.mcp_store.list_servers()}

    @app.post("/api/mcp/servers")
    async def create_mcp_server(body: MCPServerUpsert):
        async with app.state.operation_lock:
            server = app.state.mcp_store.upsert_server(body)
            refresh_tools()
            return server

    @app.put("/api/mcp/servers/{server_id}")
    async def update_mcp_server(server_id: str, body: MCPServerUpsert):
        async with app.state.operation_lock:
            server = app.state.mcp_store.upsert_server(body, server_id=server_id)
            refresh_tools()
            return server

    @app.put("/api/mcp/servers/{server_id}/enabled")
    async def toggle_mcp_server(server_id: str, body: _ToggleBody):
        async with app.state.operation_lock:
            server = app.state.mcp_store.set_enabled(server_id, body.enabled)
            refresh_tools()
            return server

    @app.delete("/api/mcp/servers/{server_id}", status_code=204)
    async def delete_mcp_server(server_id: str):
        async with app.state.operation_lock:
            app.state.mcp_store.delete_server(server_id)
            refresh_tools()
        return Response(status_code=204)

    @app.post("/api/mcp/servers/{server_id}/sync")
    async def sync_mcp_server(server_id: str):
        server = await app.state.mcp_store.sync_server(server_id)
        async with app.state.operation_lock:
            refresh_tools()
        return server

    @app.put("/api/mcp/servers/{server_id}/tools/{remote_name}")
    async def update_mcp_tool_policy(server_id: str, remote_name: str, body: MCPToolPolicyUpdate):
        async with app.state.operation_lock:
            server = app.state.mcp_store.set_tool_policy(server_id, remote_name, body.policy)
            refresh_tools()
            return server

    # ------------------------------------------------------------------
    # Skills (SKILL.md)
    # ------------------------------------------------------------------
    @app.get("/api/skills")
    async def list_skills():
        return {"skills": app.state.skill_store.list_skills()}

    @app.post("/api/skills")
    async def create_skill(body: SkillUpsert):
        async with app.state.operation_lock:
            skill = app.state.skill_store.upsert_skill(body)
            refresh_tools()
            return skill

    @app.put("/api/skills/{skill_id}")
    async def update_skill(skill_id: str, body: SkillUpsert):
        async with app.state.operation_lock:
            skill = app.state.skill_store.upsert_skill(body, skill_id=skill_id)
            refresh_tools()
            return skill

    @app.put("/api/skills/{skill_id}/enabled")
    async def toggle_skill(skill_id: str, body: _ToggleBody):
        async with app.state.operation_lock:
            skill = app.state.skill_store.set_enabled(skill_id, body.enabled)
            refresh_tools()
            return skill

    @app.delete("/api/skills/{skill_id}", status_code=204)
    async def delete_skill(skill_id: str):
        async with app.state.operation_lock:
            app.state.skill_store.delete_skill(skill_id)
            refresh_tools()
        return Response(status_code=204)

    @app.post("/api/skills/import-md")
    async def import_skill_md(body: SkillImportRequest):
        async with app.state.operation_lock:
            skill = app.state.skill_store.import_markdown(body)
            refresh_tools()
            return skill

    @app.get("/api/skills/{skill_id}/export-md")
    async def export_skill_md(skill_id: str):
        skill = app.state.skill_store.get_skill(skill_id)
        if skill is None:
            raise ProviderError(404, "skill_not_found", "技能手册不存在。")
        return PlainTextResponse(
            export_skill_markdown(skill),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{skill["slug"]}.SKILL.md"'},
        )

    # ------------------------------------------------------------------
    # Long-term Memories
    # ------------------------------------------------------------------
    @app.get("/api/memories")
    async def list_memories(category: str | None = None, q: str = ""):
        store = app.state.memory_store
        return {
            "memories": store.list_memories(category=category, query=q),
            "auto_extract_enabled": store.auto_extract_enabled(),
            "max_memories": MAX_MEMORIES,
            "categories": CATEGORY_LABELS,
        }

    @app.post("/api/memories")
    async def create_memory(body: MemoryUpsert):
        return app.state.memory_store.upsert_memory(body)

    @app.put("/api/memories/settings")
    async def update_memory_settings(body: MemorySettingsUpdate):
        enabled = app.state.memory_store.set_auto_extract_enabled(body.auto_extract_enabled)
        return {"auto_extract_enabled": enabled}

    @app.put("/api/memories/{memory_id}")
    async def update_memory(memory_id: str, body: MemoryUpsert):
        return app.state.memory_store.upsert_memory(body, memory_id=memory_id)

    @app.delete("/api/memories/{memory_id}", status_code=204)
    async def delete_memory(memory_id: str):
        app.state.memory_store.delete_memory(memory_id)
        return Response(status_code=204)

    # ------------------------------------------------------------------
    # Eval Harness & Decision Judge (TokenDance Jev)
    # ------------------------------------------------------------------
    def _fallback_tokendance_key() -> str:
        cfg = app.state.service.settings
        base = (getattr(cfg, "base_url", "") or "").lower()
        key = cfg.api_key.get_secret_value().strip() if getattr(cfg, "api_key", None) else ""
        if key and "tokendance.space" in base:
            return key
        return ""

    def _resolve_judge_client(*, require_enabled: bool = True) -> JevJudgeClient | None:
        raw = app.state.eval_store.get_judge_raw()
        if require_enabled and not raw["enabled"]:
            return None
        api_key = (raw.get("api_key") or "").strip() or _fallback_tokendance_key()
        if not api_key:
            return None
        return JevJudgeClient(raw["endpoint"], raw["model"], api_key)

    @app.get("/api/eval/judge")
    async def get_eval_judge():
        return app.state.eval_store.get_judge_public(fallback_key_available=bool(_fallback_tokendance_key()))

    @app.put("/api/eval/judge")
    async def save_eval_judge(body: EvalJudgeUpdate):
        app.state.eval_store.save_judge_config(body)
        return app.state.eval_store.get_judge_public(fallback_key_available=bool(_fallback_tokendance_key()))

    @app.post("/api/eval/judge/test")
    async def test_eval_judge(body: EvalJudgeUpdate | None = None):
        raw = app.state.eval_store.get_judge_raw()
        endpoint = body.endpoint if body is not None else raw["endpoint"]
        model = body.model if body is not None else raw["model"]
        if body is not None and body.clear_api_key:
            api_key = _fallback_tokendance_key()
        elif body is not None and body.api_key and body.api_key.strip():
            api_key = body.api_key.strip()
        else:
            api_key = (raw.get("api_key") or "").strip() or _fallback_tokendance_key()
        client = JevJudgeClient(endpoint, model, api_key)
        return await client.test_connection()

    @app.get("/api/eval/cases")
    async def list_eval_cases(category: str | None = None, include_internal: bool = False):
        return {
            "cases": app.state.eval_store.list_cases(
                category=category,
                live_only=not include_internal,
            )
        }

    @app.post("/api/eval/cases")
    async def create_eval_case(body: EvalCaseUpsert):
        return app.state.eval_store.upsert_case(body)

    @app.put("/api/eval/cases/{case_id}")
    async def update_eval_case(case_id: str, body: EvalCaseUpsert):
        return app.state.eval_store.upsert_case(body, case_id=case_id)

    @app.delete("/api/eval/cases/{case_id}", status_code=204)
    async def delete_eval_case(case_id: str):
        app.state.eval_store.delete_case(case_id)
        return Response(status_code=204)

    @app.post("/api/eval/cases/from-session")
    async def create_eval_case_from_session(body: EvalFromSessionRequest):
        expected = {}
        if body.expected_keywords:
            expected["expected_keywords"] = body.expected_keywords
        if body.expected_tools:
            expected["expected_tools"] = body.expected_tools
        return app.state.eval_store.upsert_case(
            EvalCaseUpsert(
                name=body.name,
                category=body.category or "regression",
                prompt=body.prompt,
                rule_check="custom_live",
                expected=expected,
                enabled=True,
            )
        )

    @app.get("/api/eval/runs")
    async def list_eval_runs(limit: int = 20):
        runs = app.state.eval_store.list_runs(limit=max(1, min(50, limit)))
        return {"runs": runs}

    @app.get("/api/eval/runs/{run_id}")
    async def get_eval_run(run_id: str):
        return app.state.eval_store.get_run(run_id)

    @app.post("/api/eval/runs")
    async def start_eval_run(body: EvalRunStartRequest):
        all_cases = app.state.eval_store.list_cases(
            category=body.category,
            enabled_only=True,
            live_only=(body.mode == "live"),
        )
        if body.case_ids:
            wanted = set(body.case_ids)
            cases = [c for c in all_cases if c["case_id"] in wanted]
        else:
            cases = all_cases
        if not cases:
            raise ProviderError(422, "eval_no_cases", "当前没有可运行的已启用评测用例。")
        service = app.state.service
        provider = None
        if body.mode == "live":
            cfg = service.settings
            if getattr(cfg, "voice_mode", "realtime") == "realtime" and getattr(cfg, "rt_api_key", None) and cfg.rt_api_key.get_secret_value().strip():
                provider = service._get_channel_provider("realtime", cfg)
            else:
                provider = service.provider
            if provider is None and getattr(cfg, "rt_api_key", None) and cfg.rt_api_key.get_secret_value().strip():
                provider = service._get_channel_provider("realtime", cfg)
            if provider is None:
                raise ProviderError(400, "model_not_configured", "请先在「模型」页配置可用的百炼实时或对话模型。")
        judge_client = _resolve_judge_client(require_enabled=True) if body.mode == "live" else None
        return app.state.eval_runner.start(
            mode=body.mode,
            cases=cases,
            provider=provider,
            settings=service.settings,
            service=service,
            skill_store=app.state.skill_store,
            memory_store=app.state.memory_store,
            judge_client=judge_client,
        )

    @app.post("/api/eval/runs/{run_id}/cancel")
    async def cancel_eval_run(run_id: str):
        cancelled = app.state.eval_runner.cancel(run_id)
        return {"run_id": run_id, "cancelled": cancelled}
