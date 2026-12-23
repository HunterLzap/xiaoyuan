"""Targeted regressions for S2b: instant fast path, Bocha Jev sandwich risk gate, batch actions, and acting lock."""
from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from backend.app.desktop import DesktopHub, DesktopNodeConnection
from backend.app.desktop_decider import BochaJevDecider, has_floor_risk, is_fast_safe_desktop_action
from backend.app.desktop_instant import DesktopInstantMatcher
from backend.app.desktop_tools import DesktopGuiActionTool
from backend.app.llm import ProviderError
from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
from backend.app.tools import ToolRegistry
from desktop_node.client import acquire_acting_lock, release_acting_lock


def test_instant_matcher_scroll_repeat_browser_guard_and_compound_rejection():
    now = {"t": 100.0}
    matcher = DesktopInstantMatcher(clock=lambda: now["t"])

    act = matcher.match("往下滚一点", session_key="s1", os_name="macos")
    assert act is not None
    assert act.tool_name == "desktop_gui_action"
    assert act.arguments == {"action": "scroll", "scroll_y": -5}

    # Repeat half within 15s
    now["t"] = 108.0
    rep = matcher.match("再来一点", session_key="s1", os_name="macos")
    assert rep is not None
    assert rep.arguments == {"action": "scroll", "scroll_y": -2}

    # Expired after 15s -> returns None
    now["t"] = 130.0
    assert matcher.match("再来一点", session_key="s1", os_name="macos") is None

    # Browser shortcut works only in known browser
    safari = {"app": "Safari", "title": "GitHub"}
    terminal = {"app": "Terminal", "title": "zsh"}
    reload_ok = matcher.match("刷新页面", session_key="s1", os_name="macos", active_window=safari)
    assert reload_ok is not None
    assert reload_ok.arguments == {"action": "hotkey", "keys": ["cmd", "r"]}
    assert matcher.match("刷新页面", session_key="s1", os_name="macos", active_window=terminal) is None

    # Windows uses ctrl+r
    win_reload = matcher.match("刷新", session_key="s1", os_name="windows", active_window={"app": "chrome.exe"})
    assert win_reload is not None
    assert win_reload.arguments == {"action": "hotkey", "keys": ["ctrl", "r"]}

    # Compound instructions must go to the planner model
    assert matcher.match("打开设置并且切换暗黑模式", session_key="s1", os_name="macos") is None
    assert matcher.match("打开Safari然后搜索天气", session_key="s1", os_name="macos") is None


def test_bocha_jev_sandwich_gate_fast_path_high_risk_floor_and_degradation():
    calls = {"n": 0}

    class _DummyGuiTool:
        spec = DesktopGuiActionTool.spec

        async def run(self, arguments, *, trace=None):
            return {"ok": True, "arguments": arguments}

    registry = ToolRegistry([_DummyGuiTool()])

    async def _run():
        sid, tid = uuid4(), uuid4()

        # 1. Fast-safe scroll skips decider even when decider is enabled
        def _handler_high(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            body = json.loads(request.content.decode("utf-8"))
            assert body["model"] == "bocha-jev-v1"
            assert request.headers["Authorization"] == "Bearer test-key"
            return httpx.Response(200, json={"answers": {"high_risk": {"type": "noul", "noul": 0.92}}})

        decider_high = BochaJevDecider(
            api_key="test-key",
            transport=httpx.MockTransport(_handler_high),
        )
        gw = ToolGateway(
            desktop_mode_getter=lambda _nid=None: "auto",
            desktop_decider=decider_high,
            desktop_context_getter=lambda **_kw: {
                "active_window": {"app": "Safari", "title": "Checkout"},
                "element_label": "继续",
                "element_role": "AXButton",
            },
        )
        assert is_fast_safe_desktop_action("desktop_gui_action", {"action": "scroll", "scroll_y": -5})
        res = await gw.execute_conversational(
            registry, name="desktop_gui_action", arguments={"action": "scroll", "scroll_y": -5},
            session_id=sid, turn_id=tid,
        )
        assert res["ok"] is True
        assert calls["n"] == 0

        # 2. Ambiguous click in auto mode hits Bocha Jev high_risk -> forces confirmation
        with pytest.raises(SideEffectConfirmationRequired) as exc_info:
            await gw.execute_conversational(
                registry, name="desktop_gui_action", arguments={"action": "click", "x": 100, "y": 200},
                session_id=sid, turn_id=uuid4(),
            )
        assert calls["n"] == 1
        assert "风险审校" in exc_info.value.summary

        # 3. Newline text input ALWAYS forces confirmation via floor (never calls decider)
        calls_before = calls["n"]
        with pytest.raises(SideEffectConfirmationRequired) as exc_nl:
            await gw.execute_conversational(
                registry, name="desktop_gui_action",
                arguments={"action": "type_text", "text": "第一行\n第二行"},
                session_id=sid, turn_id=uuid4(),
            )
        assert calls["n"] == calls_before
        assert "换行符" in exc_nl.value.summary

        # 4. Floor keyword ("删除") overrides a low decider score
        assert has_floor_risk("desktop_gui_action", {"action": "click", "x": 1, "y": 2}, element_label="永久删除")
        decider_low = BochaJevDecider(
            api_key="test-key",
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, json={"answers": {"high_risk": {"type": "noul", "noul": 0.02}}})
            ),
        )
        gw_floor = ToolGateway(
            desktop_mode_getter=lambda _nid=None: "auto",
            desktop_decider=decider_low,
            desktop_context_getter=lambda **_kw: {
                "active_window": {"app": "Finder", "title": "Documents"},
                "element_label": "删除文件",
                "element_role": "AXButton",
            },
        )
        with pytest.raises(SideEffectConfirmationRequired) as exc_floor:
            await gw_floor.execute_conversational(
                registry, name="desktop_gui_action", arguments={"action": "click", "element_index": 3},
                session_id=sid, turn_id=uuid4(),
            )
        assert "安全规则拦截" in exc_floor.value.summary

        # 5. Timeout / network error degrades gracefully to existing auto mode rules
        def _handler_timeout(_req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        gw_degraded = ToolGateway(
            desktop_mode_getter=lambda _nid=None: "auto",
            desktop_decider=BochaJevDecider(
                api_key="test-key",
                transport=httpx.MockTransport(_handler_timeout),
            ),
            desktop_context_getter=lambda **_kw: {
                "active_window": {"app": "Notes", "title": "Draft"},
                "element_label": "正文",
                "element_role": "AXTextArea",
            },
        )
        res_ok = await gw_degraded.execute_conversational(
            registry, name="desktop_gui_action", arguments={"action": "click", "x": 50, "y": 60},
            session_id=sid, turn_id=uuid4(),
        )
        assert res_ok["ok"] is True

    asyncio.run(_run())


def test_desktop_gui_action_batch_steps_and_mid_batch_abort(tmp_path):
    hub = DesktopHub(path=tmp_path / "nodes.json")

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="macos-batch", name="MacBook",
        os_name="macos", screen={"width": 1440, "height": 900},
    )
    hub.active[conn.node_id] = conn
    hub.default_node_id = conn.node_id

    recorded = []

    async def _fake_rpc(method, params, timeout=15.0):
        recorded.append((method, dict(params)))
        if params.get("text") == "BOOM":
            raise ProviderError(409, "desktop_aborted", "用户已中止当前电脑操作。")
        return {"ok": True}

    conn.rpc = _fake_rpc  # type: ignore[method-assign]
    tool = DesktopGuiActionTool(hub)

    async def _run():
        from backend.app.desktop import _ingest_screenshot_payload
        obs1 = _ingest_screenshot_payload(conn, {
            "observation_id": "obs_batch_1",
            "image_base64": "",
            "mime_type": "image/jpeg",
            "image_width": 1440,
            "image_height": 900,
            "screen_width": 1440,
            "screen_height": 900,
            "ui_elements": [],
        })
        out = await tool.run({
            "observation_id": obs1["observation_id"],
            "actions": [
                {"action": "click", "x": 100, "y": 200, "coord_space": "screen"},
                {"action": "type_text", "text": "hello"},
                {"action": "hotkey", "keys": ["return"]},
            ]
        })
        assert out["batch_steps_total"] == 3
        assert out["batch_steps_completed"] == 3
        assert [p["capture_after"] for _, p in recorded] == [False, False, True]

        recorded.clear()
        obs2 = _ingest_screenshot_payload(conn, {
            "observation_id": "obs_batch_2",
            "image_base64": "",
            "mime_type": "image/jpeg",
            "image_width": 1440,
            "image_height": 900,
            "screen_width": 1440,
            "screen_height": 900,
            "ui_elements": [],
        })
        with pytest.raises(ProviderError) as err:
            await tool.run({
                "observation_id": obs2["observation_id"],
                "actions": [
                    {"action": "click", "x": 10, "y": 20, "coord_space": "screen"},
                    {"action": "type_text", "text": "BOOM"},
                    {"action": "hotkey", "keys": ["return"]},
                ]
            })
        assert "第 2/3 步中断（已完成 1 步）" in err.value.message
        assert len(recorded) == 2

    asyncio.run(_run())


def test_desktop_node_acting_lock_prevents_concurrent_instances(tmp_path):
    lock_file = tmp_path / "node.lock"
    fp1 = acquire_acting_lock(lock_file)
    try:
        with pytest.raises(RuntimeError, match="另一个桌面操控节点"):
            acquire_acting_lock(lock_file)
    finally:
        release_acting_lock(fp1)
    # Re-acquirable once released
    fp2 = acquire_acting_lock(lock_file)
    release_acting_lock(fp2)


def test_bocha_jev_decider_reuses_live_eval_judge_config():
    state = {"enabled": False, "endpoint": "https://tokendance.space/gateway/typesafe/v1/systemone", "model": "bocha-jev-v1", "api_key": "saved-key"}
    decider = BochaJevDecider(
        config_getter=lambda: dict(state),
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"answers": {"high_risk": {"type": "noul", "noul": 0.88}}})
        ),
    )
    assert decider.enabled is False
    state["enabled"] = True
    assert decider.enabled is True
    res = asyncio.run(decider.assess_risk(tool_name="desktop_gui_action", arguments={"action": "click", "x": 1, "y": 2}))
    assert res.high_risk is True
    assert res.degraded is False
    assert res.backend == "bocha-jev-v1"


def test_long_running_desktop_compaction_and_stagnation_guard():
    from backend.app.llm import Completion
    from backend.app.tool_dialogue import (
        DESKTOP_TOOL_NAMES,
        ToolConversation,
        TurnTools,
        _DESKTOP_MILESTONE_TAG,
        _compact_desktop_messages,
        turn_limits,
    )

    rounds_cap, calls_cap = turn_limits(set(DESKTOP_TOOL_NAMES))
    assert rounds_cap >= 200 and calls_cap >= 400

    # 1. Compaction keeps prompt bounded across 25 rounds
    msgs: list[dict] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "执行一个 25 步长任务"},
    ]
    for i in range(25):
        cid = f"c{i}"
        msgs.append({
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": cid, "type": "function", "function": {"name": "desktop_gui_action", "arguments": json.dumps({"action": "click", "x": 10 + i, "y": 20})}}],
        })
        msgs.append({"role": "tool", "tool_call_id": cid, "content": json.dumps({"ok": True})})
        _compact_desktop_messages(msgs)

    assert msgs[0]["role"] == "system"
    assert msgs[1]["content"] == "执行一个 25 步长任务"
    milestone_msgs = [m for m in msgs if isinstance(m.get("content"), str) and m["content"].startswith(_DESKTOP_MILESTONE_TAG)]
    assert len(milestone_msgs) == 1
    assert len(msgs) <= 18  # system + user + 1 milestone + <= 7 recent rounds * 2

    # 2. Stagnation guard stops after 4 identical clicks on unchanged window
    class _LoopingProvider:
        def __init__(self):
            self.calls = 0

        async def complete_stream(self, messages, tools=None):
            self.calls += 1
            if not tools:
                yield "连续点击无反应，已停止。"
                yield Completion("连续点击无反应，已停止。", None, "stop")
                return
            yield Completion(
                "",
                None,
                "tool_calls",
                tool_calls=[{
                    "id": f"dup-{self.calls}",
                    "type": "function",
                    "function": {"name": "desktop_gui_action", "arguments": '{"action": "click", "x": 50, "y": 60}'},
                }],
            )

    class _DummyGui:
        spec = DesktopGuiActionTool.spec

        async def run(self, arguments, *, trace=None):
            return {"ok": True, "active_window": {"app": "Safari", "title": "FrozenPage"}}

    registry = ToolRegistry([_DummyGui()])
    gw = ToolGateway(desktop_mode_getter=lambda _nid=None: "auto")
    ctx = TurnTools(
        registry,
        audit=None,
        secrets=(),
        session_id=uuid4(),
        turn_id=uuid4(),
        source="text",
        question="在电脑上点一下按钮",
        tool_gateway=gw,
    )
    provider = _LoopingProvider()
    conv = ToolConversation(provider, ctx)
    res = asyncio.run(conv.complete([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "点一下按钮"},
    ]))
    assert "已停止" in res.reply
    assert provider.calls == 5  # 4 identical tool rounds + 1 forced final summary

    # 3. Distinct 20-step desktop workflow runs past the old 16-round cap cleanly
    class _LongWorkflowProvider:
        def __init__(self):
            self.step = 0

        async def complete_stream(self, messages, tools=None):
            self.step += 1
            if self.step <= 20:
                yield Completion(
                    "",
                    None,
                    "tool_calls",
                    tool_calls=[{
                        "id": f"step-{self.step}",
                        "type": "function",
                        "function": {"name": "desktop_gui_action", "arguments": json.dumps({"action": "click", "x": 100 + self.step * 5, "y": 200})},
                    }],
                )
                return
            yield "20步长任务全部完成。"
            yield Completion("20步长任务全部完成。", None, "stop")

    ctx_long = TurnTools(
        registry,
        audit=None,
        secrets=(),
        session_id=uuid4(),
        turn_id=uuid4(),
        source="text",
        question="在电脑上执行20步长任务",
        tool_gateway=gw,
    )
    res_long = asyncio.run(ToolConversation(_LongWorkflowProvider(), ctx_long).complete([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "执行20步长任务"},
    ]))
    assert "20步长任务全部完成" in res_long.reply
    assert len(ctx_long.calls) == 20


def test_desktop_note_stays_pinned_across_25_rounds_of_compaction():
    from backend.app.desktop_tools import DesktopNoteTool
    from backend.app.llm import Completion
    from backend.app.tool_dialogue import ToolConversation, TurnTools, _DESKTOP_PINNED_NOTE_TAG

    class _DummyGui:
        spec = DesktopGuiActionTool.spec

        async def run(self, arguments, *, trace=None):
            return {"ok": True, "active_window": {"app": "Numbers", "title": "Sheet"}}

    seen_pinned_on_final = {"ok": False}

    class _NoteWorkflowProvider:
        def __init__(self):
            self.step = 0

        async def complete_stream(self, messages, tools=None):
            self.step += 1
            if self.step == 1:
                yield Completion(
                    "",
                    None,
                    "tool_calls",
                    tool_calls=[{
                        "id": "note-1",
                        "type": "function",
                        "function": {
                            "name": "desktop_note",
                            "arguments": json.dumps({"content": "[x] 报价已查：A=120, B=350\n[ ] 待填入汇总表"}),
                        },
                    }],
                )
                return
            if self.step <= 18:
                yield Completion(
                    "",
                    None,
                    "tool_calls",
                    tool_calls=[{
                        "id": f"act-{self.step}",
                        "type": "function",
                        "function": {
                            "name": "desktop_gui_action",
                            "arguments": json.dumps({"action": "click", "x": 10 + self.step * 4, "y": 40}),
                        },
                    }],
                )
                return
            # On final turn after many compactions, pinned note must still be intact in messages.
            for m in messages:
                content = m.get("content")
                if isinstance(content, str) and _DESKTOP_PINNED_NOTE_TAG in content and "A=120, B=350" in content:
                    seen_pinned_on_final["ok"] = True
            yield "已按便签报价填入汇总表。"
            yield Completion("已按便签报价填入汇总表。", None, "stop")

    registry = ToolRegistry([_DummyGui(), DesktopNoteTool()])
    gw = ToolGateway(desktop_mode_getter=lambda _nid=None: "auto")
    ctx = TurnTools(
        registry,
        audit=None,
        secrets=(),
        session_id=uuid4(),
        turn_id=uuid4(),
        source="text",
        question="在电脑上查报价并跨表填入",
        tool_gateway=gw,
    )
    res = asyncio.run(ToolConversation(_NoteWorkflowProvider(), ctx).complete([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "在电脑上查报价并跨表填入"},
    ]))
    assert "填入汇总表" in res.reply
    assert ctx.desktop_note.startswith("[x] 报价已查")
    assert seen_pinned_on_final["ok"] is True


def test_magpie_routing_group_and_prefixed_vision_models_stay_on_local_gateway(tmp_path):
    from backend.app.config import Settings
    from backend.app.desktop import (
        build_desktop_planner_config,
        desktop_planner_uses_direct_vision,
        supports_native_vision,
    )

    assert supports_native_vision("workbuddy/deepseek-v4.1-flash") is True
    assert supports_native_vision("workbuddy/minimax-m4") is True
    assert supports_native_vision("opencode-zen-free/hy4-flash-free") is True
    assert supports_native_vision("group/desktop-vision") is True
    assert supports_native_vision("group/text-only") is False

    # Even with Bailian realtime configured, a Magpie local gateway + prefixed/group planner stays on 127.0.0.1:3425
    cfg = Settings(
        _env_file=None,
        voice_mode="realtime",
        rt_provider="bailian",
        rt_api_key="rt-secret",
        base_url="http://127.0.0.1:3425/v1",
        api_key="",
        model="",
        desktop_planner_model="group/desktop-vision",
        desktop_enabled=True,
        public_origin="",
        usage_log_path=None,
        history_db_path=tmp_path / "conv.sqlite3",
        assistant_db_path=tmp_path / "state.sqlite3",
    )
    planned = build_desktop_planner_config(cfg)
    assert planned is not None
    assert planned.base_url == "http://127.0.0.1:3425/v1"
    assert planned.model == "group/desktop-vision"
    assert desktop_planner_uses_direct_vision(cfg) is True

    cfg_wb = cfg.model_copy(update={"desktop_planner_model": "workbuddy/deepseek-v4.1-flash"})
    planned_wb = build_desktop_planner_config(cfg_wb)
    assert planned_wb is not None
    assert planned_wb.base_url == "http://127.0.0.1:3425/v1"
    assert planned_wb.model == "workbuddy/deepseek-v4.1-flash"
    assert desktop_planner_uses_direct_vision(cfg_wb) is True

    # Independent desktop_planner_base_url overrides Bailian without touching main text/realtime base_url
    cfg_custom = Settings(
        _env_file=None,
        voice_mode="realtime",
        rt_provider="bailian",
        rt_api_key="rt-secret",
        base_url="https://tokendance.space/gateway/v1",
        api_key="td-secret",
        model="deepseek-flash-latest",
        desktop_planner_model="group/desktop-vision",
        desktop_planner_base_url="http://127.0.0.1:3425/v1",
        desktop_enabled=True,
        public_origin="",
        usage_log_path=None,
        history_db_path=tmp_path / "conv2.sqlite3",
        assistant_db_path=tmp_path / "state2.sqlite3",
    )
    planned_custom = build_desktop_planner_config(cfg_custom)
    assert planned_custom is not None
    assert planned_custom.base_url == "http://127.0.0.1:3425/v1"
    assert planned_custom.model == "group/desktop-vision"
    assert not planned_custom.missing_config
    assert desktop_planner_uses_direct_vision(cfg_custom) is True

    # End-to-end FastAPI save + reload + test endpoint check
    from fastapi.testclient import TestClient
    from backend.app.llm import Completion
    from backend.app.main import create_app
    from backend.app.settings_store import SettingsStore

    class _StreamTestProvider:
        async def complete(self, messages, **_kw):
            return Completion("OK", None, "stop")

        async def complete_stream(self, messages, tools=None):
            yield "OK"
            yield Completion("OK", None, "stop")

        async def close(self):
            return None

    app = create_app(
        cfg_custom.model_copy(update={"desktop_planner_model": "", "desktop_planner_base_url": ""}),
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda _c: _StreamTestProvider(),
    )
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        headers = {"X-Local-Settings": "1", "Origin": "http://127.0.0.1"}
        put_res = client.put("/api/settings/connections", headers=headers, json={
            "desktop_planner_model": "group/desktop-vision",
            "desktop_planner_base_url": "http://127.0.0.1:3425/v1",
        })
        assert put_res.status_code == 200, put_res.text
        saved = client.get("/api/settings").json()
        assert saved["desktop_planner_model"] == "group/desktop-vision"
        assert saved["desktop_planner_base_url"] == "http://127.0.0.1:3425/v1"

        test_res = client.post("/api/settings/desktop-model/test", headers=headers, json={
            "desktop_planner_model": "group/desktop-vision",
            "desktop_planner_base_url": "http://127.0.0.1:3425/v1",
        })
        assert test_res.status_code == 200, test_res.text
        body = test_res.json()
        assert body["ok"] is True
        assert body["model"] == "group/desktop-vision"
        assert body["native_vision"] is True
        assert body["reply"] == "OK"


def test_v020_micro_combo_target_drift_aborts_locally_without_cloud_calls():
    """Section 4.1 (2): click -> paste_text -> return micro-combo verifies target focus locally
    after click AND before return; any drift aborts immediately with screen_changed (0 cloud calls)."""
    import pytest
    from desktop_node.client import DesktopRpcError, execute_rpc
    from desktop_node.platform_base import DesktopAdapter

    class _MicroComboAdapter(DesktopAdapter):
        os_name = "macos"

        def __init__(self, focus_sequence: list[dict | None]):
            self._focus_seq = list(focus_sequence)
            self.clicks: list[tuple[int, int]] = []
            self.pastes: list[str] = []
            self.returns = 0
            self.cloud_calls = 0

        def screen_size(self):
            return {"width": 1440, "height": 900}

        def active_window(self):
            return {"app": "Notes", "title": "Draft"}

        def focused_element_fast(self):
            if self._focus_seq:
                return self._focus_seq.pop(0)
            return None

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1440, "image_height": 900}

        def clipboard_get(self):
            return {"text": "old"}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0, submit=False,
                       wait_seconds=1.5, stop_flag=None, verify_target=None):
            if action == "click_and_type":
                self.clicks.append((int(x or 0), int(y or 0)))
                if verify_target is not None:
                    verify_target("after_click")
                self.pastes.append(str(text or ""))
                if submit:
                    if verify_target is not None:
                        verify_target("before_return")
                    self.returns += 1
                return {"ok": True, "action": action}
            return {"ok": True, "action": action}

    target_params = {
        "action": "click_and_type",
        "x": 300,
        "y": 400,
        "text": "周报已更新",
        "submit": True,
        "capture_after": False,
        "expected_window": {"app": "Notes", "title": "Draft"},
        "element_name": "正文输入框",
        "element_role": "AXTextArea",
        "target_rect": {"x": 200, "y": 350, "width": 400, "height": 120},
    }

    # Case A: After click, focus landed on a DIFFERENT input box -> abort BEFORE paste and return.
    adapter_after_click_drift = _MicroComboAdapter([
        {"name": "全局搜索框", "role": "AXTextField", "x": 80, "y": 40, "width": 160, "height": 28},
    ])
    with pytest.raises(DesktopRpcError) as err_a:
        execute_rpc(adapter_after_click_drift, "gui_action", dict(target_params))
    assert err_a.value.code == "screen_changed"
    assert len(adapter_after_click_drift.clicks) == 1
    assert adapter_after_click_drift.pastes == []
    assert adapter_after_click_drift.returns == 0
    assert adapter_after_click_drift.cloud_calls == 0

    # Case B: After click focus matches, paste runs, THEN focus drifts before Return -> abort BEFORE Return.
    adapter_before_return_drift = _MicroComboAdapter([
        {"name": "正文输入框", "role": "AXTextArea", "x": 200, "y": 350, "width": 400, "height": 120},
        {"name": "删除确认按钮", "role": "AXButton", "x": 700, "y": 500, "width": 90, "height": 32},
    ])
    with pytest.raises(DesktopRpcError) as err_b:
        execute_rpc(adapter_before_return_drift, "gui_action", dict(target_params))
    assert err_b.value.code == "screen_changed"
    assert len(adapter_before_return_drift.clicks) == 1
    assert adapter_before_return_drift.pastes == ["周报已更新"]
    assert adapter_before_return_drift.returns == 0
    assert adapter_before_return_drift.cloud_calls == 0

    # Case C: Happy path — target stays stable across both checks -> completes in 1 local RPC.
    adapter_stable = _MicroComboAdapter([
        {"name": "正文输入框", "role": "AXTextArea", "x": 200, "y": 350, "width": 400, "height": 120},
        {"name": "正文输入框", "role": "AXTextArea", "x": 200, "y": 350, "width": 400, "height": 120},
    ])
    ok = execute_rpc(adapter_stable, "gui_action", dict(target_params))
    assert ok["ok"] is True
    assert adapter_stable.pastes == ["周报已更新"]
    assert adapter_stable.returns == 1
    assert adapter_stable.cloud_calls == 0
