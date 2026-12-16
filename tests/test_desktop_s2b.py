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
        out = await tool.run({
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
        with pytest.raises(ProviderError) as err:
            await tool.run({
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
