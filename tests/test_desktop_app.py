"""Unit tests for Phase 2A lightweight desktop companion app (desktop_app)."""
from __future__ import annotations

import os
from pathlib import Path
import stat

from desktop_app.config import DesktopAppConfig, derive_ws_url, load_config, normalize_web_url, save_config
from desktop_app.setup_ui import render_setup_html
from desktop_app.tray import _make_tray_image
from desktop_node.client import DesktopNodeController


def test_desktop_app_config_url_derivation_and_0600_persistence(tmp_path: Path):
    assert normalize_web_url("ryan406.online/xiaoyuan") == "https://ryan406.online/xiaoyuan/"
    assert derive_ws_url("https://ryan406.online/xiaoyuan/") == "wss://ryan406.online/xiaoyuan/desktop/v1/"
    assert derive_ws_url("http://127.0.0.1:8003/") == "ws://127.0.0.1:8003/desktop/v1/"

    cfg_path = tmp_path / "desktop_client.json"
    saved = save_config(
        DesktopAppConfig(
            web_url="https://ryan406.online/xiaoyuan",
            token="secret-desktop-token",
            default_mode="auto",
            idle_timeout_seconds=600,
            autostart=True,
        ),
        cfg_path,
    )
    assert saved.is_paired is True
    assert saved.ws_url == "wss://ryan406.online/xiaoyuan/desktop/v1/"
    if os.name != "nt":
        assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

    loaded = load_config(cfg_path)
    assert loaded.token == "secret-desktop-token"
    assert loaded.default_mode == "auto"
    assert loaded.autostart is True


def test_setup_html_and_tray_icon_and_controller():
    cfg = DesktopAppConfig(web_url="https://ryan406.online/xiaoyuan/", token="")
    html = render_setup_html(cfg, {"platform": "macos", "accessibility": False, "screen_recording": True})
    assert "连接小圆工作台" in html
    assert "https://ryan406.online/xiaoyuan/" in html

    for connected, mode in [(False, "off"), (True, "confirm"), (True, "auto")]:
        img = _make_tray_image(connected, mode)
        assert img.size == (64, 64)

    events: list[dict] = []
    ctrl = DesktopNodeController(initial_mode="confirm", on_state_change=events.append)
    ctrl.notify(connected=True)
    assert events[-1] == {"connected": True, "mode": "confirm", "paused": False, "last_error": ""}
    ctrl.request_mode("auto")
    assert ctrl.mode == "auto"
    ctrl.request_pause(True)
    assert ctrl.paused is True
    assert events[-1]["paused"] is True
    ctrl.request_abort()
    assert ctrl.mode == "off"


def test_phase2b_sensitive_guardrail_pause_and_quickbar(tmp_path: Path):
    import asyncio
    from uuid import uuid4
    import pytest
    from fastapi.testclient import TestClient

    from backend.app.config import Settings
    from backend.app.desktop import DesktopHub, DesktopNodeConnection, match_sensitive_app
    from backend.app.main import create_app
    from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
    from backend.app.tools import ToolRegistry, ToolSpec
    from desktop_app.quickbar import render_quickbar_html

    assert "小圆快捷条" in render_quickbar_html()
    assert match_sensitive_app(app_name="WeChat", window_title="聊天") == "wechat"
    assert match_sensitive_app(target="支付宝") == "支付宝"
    assert match_sensitive_app(app_name="Safari", window_title="Weather") == ""

    sent: list[dict] = []

    class _FakeWS:
        async def send_json(self, payload):
            sent.append(payload)

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    conn = DesktopNodeConnection(
        ws=_FakeWS(), hub=hub, node_id="mac-2b", name="Mac", os_name="macos", control_mode="auto",
    )
    conn.last_screenshot = {"active_window": {"app": "WeChat", "title": "工作群"}}
    hub.active["mac-2b"] = conn
    hub.default_node_id = "mac-2b"

    class _StubTool:
        def __init__(self, name):
            self.spec = ToolSpec(name, name, {"type": "object", "properties": {}}, permission="write")

        async def run(self, arguments, *, trace=None):
            return {"ok": True}

    reg = ToolRegistry([_StubTool("desktop_gui_action")])
    gw = ToolGateway(
        desktop_mode_getter=hub.get_control_mode,
        sensitive_guardrail_checker=hub.check_sensitive_guardrail,
    )
    # Even in auto mode, active WeChat window downgrades to mandatory confirmation!
    with pytest.raises(SideEffectConfirmationRequired) as guard_err:
        asyncio.run(gw.execute_conversational(
            reg, name="desktop_gui_action", arguments={"action": "click"}, session_id=uuid4(), turn_id=uuid4(),
        ))
    assert "高敏应用护栏" in guard_err.value.summary

    # Clearing sensitive window lets auto mode run freely again
    conn.last_screenshot = {"active_window": {"app": "Notes", "title": "备忘录"}}
    out = asyncio.run(gw.execute_conversational(
        reg, name="desktop_gui_action", arguments={"action": "click"}, session_id=uuid4(), turn_id=uuid4(),
    ))
    assert out == {"ok": True}

    # Pause & Resume via /api/desktop/pause and /health
    settings = Settings(_env_file=None, api_key="", model="")
    app = create_app(settings=settings, desktop_hub=hub)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        r1 = client.post("/api/desktop/pause", json={"paused": True}, headers={"x-local-settings": "1", "Origin": "http://localhost"})
        assert r1.status_code == 200 and r1.json()["paused"] is True
        assert client.get("/health").json()["desktop_paused"] is True
        assert {"type": "pause_state", "paused": True} in sent

        r2 = client.post("/api/desktop/pause", json={"paused": False}, headers={"x-local-settings": "1", "Origin": "http://localhost"})
        assert r2.status_code == 200 and r2.json()["paused"] is False
        assert client.get("/health").json()["desktop_paused"] is False
