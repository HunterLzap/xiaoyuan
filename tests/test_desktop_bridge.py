"""Tests for cross-platform Windows & macOS Desktop Node bridge, approvals, agent_profile, and Computer Use."""
from __future__ import annotations

import asyncio
import base64
import ctypes
import json
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

from dotenv import dotenv_values
from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from backend.app import ack_cache
from backend.app.config import Settings
from backend.app.desktop import (
    DesktopHub,
    DesktopNodeConnection,
    build_desktop_planner_config,
    desktop_planner_uses_direct_vision,
    is_sensitive_path,
    supports_native_vision,
)
from backend.app.desktop_tools import (
    DesktopGuiActionTool,
    DesktopInspectScreenTool,
    DesktopReadFileTool,
)
from backend.app.devices import DeviceHub, create_gateway
from backend.app.error_log import ErrorLogStore
from backend.app.llm import Completion, ProviderError
from backend.app.main import create_app
from backend.app.prompt_builder import build_system_prompt
from backend.app.realtime import RealtimeTurn
from backend.app.schemas import ChatRequest
from backend.app.service import ChatService
from backend.app.settings_store import SettingsStore
from backend.app.tools import ToolRegistry
from backend.app.text_tool_selection import TextToolSelection
from backend.app.tool_gateway import SideEffectConfirmationStore
from backend.app.tool_dialogue import ToolConversation, _normalize_tool_arguments, _progress_detail
from desktop_node.client import _describe_rpc_for_hud, _handle_request, default_node_id, execute_rpc
from desktop_node.platform_base import DesktopAdapter, DesktopRpcError
from desktop_node.platform_macos import MacOSDesktopAdapter
from desktop_node.platform_windows import WindowsDesktopAdapter

HEADERS = {"X-Local-Settings": "1", "Origin": "http://127.0.0.1"}


class _ScriptedLLM:
    def __init__(self, steps):
        self.steps = list(steps)
        self.seen_tools: list[list[str]] = []

    async def complete_stream(self, messages, tools=None):
        self.seen_tools.append([item["function"]["name"] for item in (tools or [])])
        step = self.steps.pop(0)
        for item in step:
            yield item

    async def close(self):
        return None


def _base_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        voice_mode="pipeline",
        provider="tokendance",
        base_url="https://example.invalid/v1",
        api_key="test-key",
        model="gpt-test",
        tts_provider="openai",
        tts_api_key="tts-key",
        tts_model="tts-1",
        tts_voice="alloy",
        m5stack_enabled=False,
        personal_kb_enabled=False,
        weather_enabled=False,
        desktop_enabled=True,
        usage_log_path=None,
        history_db_path=tmp_path / "conversations.sqlite3",
        personal_kb_db_path=tmp_path / "personal_kb.sqlite3",
        assistant_db_path=tmp_path / "assistant_state.sqlite3",
    )


def test_desktop_admin_blocks_public_proxy(tmp_path):
    origin = "https://assistant.example.test"
    proxy_key = "test-proxy-credential-for-desktop-admin"
    settings = Settings.model_validate({
        **_base_settings(tmp_path).model_dump(),
        "public_origin": origin,
        "admin_proxy_token": proxy_key,
    })
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    hub.saved_nodes["offline-node"] = {"node_id": "offline-node", "name": "My Mac", "os": "macos", "screen": {"width": 1470, "height": 956}}
    app = create_app(settings, provider=_ScriptedLLM([]), desktop_hub=hub,
                     settings_store=SettingsStore(tmp_path / ".env"),
                     _allow_unauthenticated_public_for_tests=True)
    headers = {"X-Assistant-Admin": proxy_key, "X-Local-Settings": "1", "Origin": origin}
    routes = (
        ("GET", "/api/desktop", None),
        ("POST", "/api/desktop/token/rotate", None),
        ("PUT", "/api/desktop/default", {"node_id": "offline-node"}),
        ("DELETE", "/api/desktop/nodes/offline-node", None),
        ("GET", "/api/desktop/nodes/offline-node/screenshot", None),
        ("POST", "/api/desktop/nodes/offline-node/screenshot", None),
    )
    token = hub.gateway_token
    with TestClient(app, base_url=origin, client=("127.0.0.1", 50000)) as client:
        health_res = client.get("/health", headers=headers)
        assert health_res.status_code == 200
        assert token not in health_res.text
        assert health_res.json()["desktop_nodes"] == [{
            "node_id": "offline-node", "name": "My Mac", "os": "macos",
            "online": False, "paused": False, "control_mode": "off", "is_default": False,
            "screen": {"width": 1470, "height": 956},
            "connected_at": None, "last_seen_at": None,
        }]
        for method, path, body in routes:
            response = client.request(method, path, headers=headers, json=body)
            assert response.status_code == 403, (method, path)
            assert response.json()["detail"]["code"] == "desktop_admin_local_only"
            assert token not in response.text
    assert hub.gateway_token == token


def test_desktop_admin_preserves_local_pairing_without_exposing_token_elsewhere(tmp_path):
    settings = _base_settings(tmp_path).model_copy(update={"desktop_enabled": False})
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    app = create_app(settings, provider=_ScriptedLLM([]), desktop_hub=hub,
                     settings_store=SettingsStore(tmp_path / ".env"),
                     _allow_unauthenticated_public_for_tests=True)
    base_url = "http://127.0.0.1"
    with TestClient(app, base_url=base_url, client=("127.0.0.1", 50000)) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["desktop_enabled"] is False
        assert hub.gateway_token not in health.text
        assert client.get("/api/desktop").json()["gateway_token"] == hub.gateway_token
        foreign_origin = client.get("/api/desktop", headers={"Origin": "https://visitor.example.test"})
        assert foreign_origin.status_code == 403
        assert hub.gateway_token not in foreign_origin.text

    with TestClient(app, base_url=base_url, client=("192.0.2.10", 50000)) as client:
        response = client.get("/api/desktop")
        assert response.status_code == 403
        assert hub.gateway_token not in response.text


def test_desktop_sensitive_path_guard_blocks_credentials():
    for path in (
        ".env",
        "~/.env.local",
        "~/.ssh/id_rsa",
        "/Users/demo/.ssh/id_ed25519",
        "C:\\Users\\demo\\project\\.env",
        "/tmp/cert.pem",
        "/opt/xiaodan/data/desktop_nodes.json",
    ):
        assert is_sensitive_path(path) is True
    assert is_sensitive_path("~/Desktop/notes.md") is False


def test_desktop_gateway_auth_reconnect_and_rpc_roundtrip(tmp_path):
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", port=8003)
    device_hub = DeviceHub(tmp_path / "devices.json")
    gw = create_gateway(device_hub, desktop_hub=hub)
    token = hub.gateway_token
    assert len(token) >= 20

    with TestClient(gw) as client:
        # 1. Invalid token is rejected without registering any node.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/desktop/v1/", headers={"Authorization": "Bearer wrong-token"}):
                pass
        assert hub.active == {}

        # 2. First Mac node connects cleanly.
        with client.websocket_connect("/desktop/v1/", headers={"Authorization": f"Bearer {token}"}) as ws1:
            ws1.send_json({
                "type": "hello",
                "node_id": "macos-work",
                "name": "MacBook Pro",
                "os": "macos",
                "hostname": "ryan-mbp",
                "screen": {"width": 2880, "height": 1800},
                "capabilities": ["screenshot", "clipboard", "files", "open", "gui"],
            })
            welcome = ws1.receive_json()
            assert welcome["type"] == "welcome"
            assert welcome["node_id"] == "macos-work"
            assert hub.default_node_id == "macos-work"

            # 3. Same node_id reconnect evicts stale socket cleanly instead of 403 zombie lockout.
            with client.websocket_connect("/desktop/v1/", headers={"Authorization": f"Bearer {token}"}) as ws2:
                ws2.send_json({
                    "type": "hello",
                    "node_id": "macos-work",
                    "name": "MacBook Pro",
                    "os": "macos",
                    "hostname": "ryan-mbp",
                    "screen": {"width": 2880, "height": 1800},
                    "capabilities": ["screenshot", "gui"],
                })
                welcome2 = ws2.receive_json()
                assert welcome2["type"] == "welcome"
                assert "macos-work" in hub.active
                assert hub.resolve_node("mac").node_id == "macos-work"


def test_desktop_computer_use_screenshot_vision_and_scaling(tmp_path):
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", port=8003)
    fake_png = base64.b64encode(b"FAKEJPEGDATA").decode("ascii")
    recorded_gui: list[dict] = []

    class _FakeWs:
        async def send_json(self, _data):
            pass

        async def close(self, code=1000):
            pass

    fake_conn = DesktopNodeConnection(
        ws=_FakeWs(), hub=hub, node_id="win-desktop", name="Windows Desk",  # type: ignore[arg-type]
        os_name="windows", hostname="win-pc", arch="AMD64",
        capabilities=["screenshot", "gui"], screen={"width": 2560, "height": 1440},
    )

    async def _fake_conn_rpc(action, params=None, timeout=25.0):
        if action == "screenshot":
            return {
                "image_base64": fake_png,
                "mime_type": "image/jpeg",
                "image_width": 1280,
                "image_height": 720,
                "screen_width": 2560,
                "screen_height": 1440,
                "active_window": {"app": "Code", "title": "xiaoyuan - VS Code"},
            }
        if action == "gui_action":
            recorded_gui.append(params)
            return {"ok": True, **params}
        raise AssertionError(f"unexpected action {action}")

    fake_conn.rpc = _fake_conn_rpc  # type: ignore[method-assign]
    hub.active["win-desktop"] = fake_conn

    async def fake_analyze(**kwargs):
        assert kwargs["img_w"] == 1280
        assert kwargs["scr_w"] == 2560
        return {"vision_analysis": "设置按钮大约在图像坐标 [640, 360]。"}

    hub._analyze_screenshot = fake_analyze  # type: ignore[method-assign]

    async def run():
        inspect_tool = DesktopInspectScreenTool(hub)
        res = await inspect_tool.run({"question": "设置按钮在哪"})
        assert res["screen"] == {"width": 2560, "height": 1440}
        assert res["image"]["width"] == 1280
        assert res["active_window"]["title"] == "xiaoyuan - VS Code"
        assert "640, 360" in res["vision_analysis"]
        assert hub.active["win-desktop"].last_screenshot["bytes"] == b"FAKEJPEGDATA"

        # Image pixel (640, 360) in 1280x720 must map cleanly to logical screen (1280, 720) in 2560x1440.
        gui_tool = DesktopGuiActionTool(hub)
        click_res = await gui_tool.run({
            "action": "click",
            "x": 640,
            "y": 360,
            "coord_space": "image",
            "observation_id": res["observation_id"],
        })
        assert click_res["screen_coords"] == {"x": 1280, "y": 720}
        assert len(recorded_gui) == 1
        assert recorded_gui[0]["action"] == "click"
        assert recorded_gui[0]["x"] == 1280
        assert recorded_gui[0]["y"] == 720
        assert recorded_gui[0]["capture_after"] is True
        assert recorded_gui[0]["observation_id"] == res["observation_id"]

        # Credential reads stay rejected even before RPC.
        read_tool = DesktopReadFileTool(hub)
        with pytest.raises(ProviderError) as err:
            await read_tool.run({"path": "~/.ssh/id_ed25519"})
        assert err.value.code == "access_denied"

    asyncio.run(run())


def test_approval_card_rest_and_chat_execution_persistence(tmp_path):
    llm = _ScriptedLLM([
        # Turn 1: agent attempts desktop_open -> blocked cleanly by SideEffectConfirmationStore -> asks user.
        [
            Completion(
                reply="",
                usage=None,
                finish_reason="tool_calls",
                tool_calls=[{
                    "id": "call-open-1",
                    "type": "function",
                    "function": {"name": "desktop_open", "arguments": '{"target": "https://example.com"}'},
                }],
            ),
        ],
        [
            "我准备在电脑上打开 https://example.com，请点击确认执行或直接回复确认。",
            Completion(reply="我准备在电脑上打开 https://example.com，请点击确认执行或直接回复确认。", usage=None, finish_reason="stop"),
        ],
        # Turn 2: after user clicks 确认执行 and sends confirmation turn -> retries and completes!
        [
            Completion(
                reply="",
                usage=None,
                finish_reason="tool_calls",
                tool_calls=[{
                    "id": "call-open-2",
                    "type": "function",
                    "function": {"name": "desktop_open", "arguments": '{"target": "https://example.com"}'},
                }],
            ),
        ],
        [
            "已为你打开 https://example.com。",
            Completion(reply="已为你打开 https://example.com。", usage=None, finish_reason="stop"),
        ],
    ])
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", port=8003)
    opened: list[dict] = []

    class _FakeDesktopNode:
        node_id = "mac-main"
        name = "My Mac"
        os_name = "macos"
        hostname = "mac"
        arch = "arm64"
        control_mode = "confirm"
        capabilities = ["screenshot", "open", "gui", "shell"]
        screen = {"width": 1440, "height": 900}
        connected_at = "2026-11-16T00:00:00+00:00"
        last_seen_at = "2026-11-16T00:00:00+00:00"
        last_screenshot = None

        class _FakeWs:
            async def close(self, code=1000):
                pass

        ws = _FakeWs()

        def close(self):
            pass

        def public(self):
            return {"node_id": self.node_id, "name": self.name, "os": self.os_name, "online": True}

        async def rpc(self, action, params=None, timeout=25.0):
            opened.append({"action": action, "params": params})
            return {"ok": True, "opened": params["target"]}

    hub.active["mac-main"] = _FakeDesktopNode()  # type: ignore[assignment]
    cfg = _base_settings(tmp_path)
    app = create_app(
        cfg,
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda c: llm,
        desktop_hub=hub,
    )

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        sel = client.put("/api/assistant/selection", json={"selected_tool_ids": ["desktop_control"], "selected_kb_ids": []}, headers=HEADERS)
        assert sel.status_code == 200

        # Also save agent_profile and verify prompt builder sees it.
        prof_res = client.put("/api/settings/assistant", json={"agent_profile": "Mac 代码目录在 ~/Projects"}, headers=HEADERS)
        assert prof_res.status_code == 200
        assert prof_res.json()["text"]["agent_profile"] == "Mac 代码目录在 ~/Projects"
        prompt = build_system_prompt(app.state.service.settings, "text", ["desktop_open"])
        assert "Mac 代码目录在 ~/Projects" in prompt

        # Turn 1: blocked -> pending_approval returned & persisted in SQLite transcript.
        res1 = client.post("/chat", json={"message": "打开 https://example.com"})
        assert res1.status_code == 200
        data1 = res1.json()
        sid = data1["session_id"]
        pa = data1["pending_approval"]
        assert pa is not None
        assert pa["tool_name"] == "desktop_open"
        assert pa["status"] == "pending"
        assert opened == []

        # Interactive REST approval button click.
        app_res = client.post(
            f"/api/approvals/{pa['approval_id']}",
            json={"decision": "approve", "session_id": sid},
            headers=HEADERS,
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "approved"

        # Turn 2: follow-up executes tool cleanly and updates prior message approval status to consumed.
        res2 = client.post("/chat", json={"message": "确认执行", "session_id": sid})
        assert res2.status_code == 200
        assert len(opened) == 1
        assert opened[0]["params"]["target"] == "https://example.com"
        assert res2.json()["pending_approval"] is None

        detail = client.get(f"/sessions/{sid}").json()
        first_assistant = [m for m in detail["messages"] if m["role"] == "assistant"][0]
        assert first_assistant["pending_approval"]["status"] == "consumed"

        # Verify RealtimeTurn also exposes guarded desktop write tools safely.
        ctx = app.state.service.tool_context(UUID(sid), uuid4(), "device_voice", "打开电脑")
        rt = RealtimeTurn(app.state.service, UUID(sid), "device_voice", lambda *a: None, True)
        rt.tool_context = ctx
        rt_names = {item["name"] for item in rt._realtime_tool_definitions()}
        assert {"desktop_inspect_screen", "desktop_open", "desktop_gui_action"} <= rt_names

        # Check admin /api/desktop & screenshot route without token leak in /health.
        health = client.get("/health").json()
        assert health["desktop_enabled"] is True
        assert health["desktop_online_nodes"] == 1
        assert "gateway_token" not in json.dumps(health)

        desk = client.get("/api/desktop", headers=HEADERS).json()
        assert desk["online_count"] == 1
        assert hub.gateway_token in desk["commands"]["macos"]
        assert hub.gateway_token in desk["commands"]["windows"]


def test_cross_platform_adapters_and_safety_flags(tmp_path):
    (tmp_path / "readme.txt").write_text("hello desktop node", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123", encoding="utf-8")

    class _DummyAdapter(DesktopAdapter):
        os_name = "windows"

        def screen_size(self):
            return {"width": 1920, "height": 1080}

        def active_window(self):
            return {"app": "Explorer", "title": "Desktop"}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1280, "image_height": 720}

        def clipboard_get(self):
            return {"text": "clip"}

        def clipboard_set(self, text):
            return {"ok": True, "length": len(text)}

        def open_target(self, target, kind="auto"):
            return {"ok": True, "opened": target}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0):
            return {"ok": True, "action": action, "x": x, "y": y}

    adapter = _DummyAdapter()
    listing = execute_rpc(adapter, "list_dir", {"path": str(tmp_path)})
    names = [e["name"] for e in listing["entries"]]
    assert "readme.txt" in names

    content = execute_rpc(adapter, "read_file", {"path": str(tmp_path / "readme.txt")})
    assert content["content"] == "hello desktop node"

    with pytest.raises(DesktopRpcError) as env_err:
        execute_rpc(adapter, "read_file", {"path": str(tmp_path / ".env")})
    assert env_err.value.code == "access_denied"

    with pytest.raises(DesktopRpcError) as gui_err:
        execute_rpc(adapter, "gui_action", {"action": "click", "x": 10, "y": 10}, allow_gui=False)
    assert gui_err.value.code == "gui_disabled"

    with pytest.raises(DesktopRpcError) as sh_err:
        execute_rpc(adapter, "run_command", {"command": "echo hi"}, allow_shell=False)
    assert sh_err.value.code == "shell_disabled"

    assert default_node_id("macos", "Ryan's MBP") == "macos-ryan-s-mbp"
    assert default_node_id("windows", "DESKTOP_01") == "windows-desktop_01"


def test_windows_and_macos_adapter_logic_with_os_mocks(monkeypatch):
    # Verify WindowsDesktopAdapter ctypes GUI dispatch without invoking real Win32 API.
    win_calls = []

    class _FakeUser32:
        def GetSystemMetrics(self, idx):
            return 2560 if idx == 0 else 1440

        def GetForegroundWindow(self):
            return 0

        def SetCursorPos(self, x, y):
            win_calls.append(("SetCursorPos", x, y))
            return 1

        def mouse_event(self, flags, dx, dy, data, extra):
            win_calls.append(("mouse_event", flags, data))

        def SendInput(self, count, arr, size):
            win_calls.append(("SendInput", count))
            return count

    monkeypatch.setattr("desktop_node.platform_windows.ctypes", SimpleNamespace(
        windll=SimpleNamespace(user32=_FakeUser32()),
        POINTER=lambda x: x,
        sizeof=lambda x: 40,
        c_void_p=int,
        Structure=object,
        Union=object,
    ), raising=False)
    win = WindowsDesktopAdapter()
    assert win.screen_size() == {"width": 2560, "height": 1440}
    assert win.gui_action("click", x=100, y=200)["ok"] is True
    assert ("SetCursorPos", 100, 200) in win_calls
    mac_events = []

    class _FakeCG:
        class CGPoint:
            def __init__(self, x, y):
                self.x, self.y = x, y

        def CGMainDisplayID(self):
            return 1

        def CGDisplayPixelsWide(self, did):
            return 1728

        def CGDisplayPixelsHigh(self, did):
            return 1117

        def CGEventCreateMouseEvent(self, src, typ, pt, btn):
            return ("mouse", typ, pt.x, pt.y, btn)

        def CGEventCreateKeyboardEvent(self, src, code, down):
            return ["key", code, down, 0]

        def CGEventSetFlags(self, ev, flags):
            ev[3] = flags

        def CGEventPost(self, tap, ev):
            mac_events.append(ev)

        def CFRelease(self, ev):
            pass

    mac = MacOSDesktopAdapter()
    mac._cg = _FakeCG()
    assert mac.screen_size() == {"width": 1728, "height": 1117}
    assert mac.gui_action("click", x=300, y=400)["ok"] is True
    assert any(e[0] == "mouse" and e[2] == 300.0 and e[3] == 400.0 for e in mac_events)
    assert mac.gui_action("hotkey", keys=["cmd", "c"])["ok"] is True
    assert any(isinstance(e, list) and e[0] == "key" and e[1] == 8 for e in mac_events)

    # Confirm SideEffectConfirmationStore expires old pending actions and scopes desktop lease safely.
    store = SideEffectConfirmationStore(ttl_seconds=5.0)
    sid, t1, t2, t3 = uuid4(), uuid4(), uuid4(), uuid4()
    assert store.authorize(sid, t1, "desktop_open", {"target": "Safari"}) == "ask"
    pending = store.latest_for_turn(sid, t1)
    assert pending is not None and pending["status"] == "pending"
    assert store.decide(pending["approval_id"], "deny", session_id=sid)["status"] == "denied"
    store.begin_turn(sid, t2, "好")
    assert store.confirmed_action(sid, t2) is None

    # Granting desktop lease unlocks subsequent interactive desktop GUI actions but NEVER desktop_run_command.
    assert store.authorize(sid, t2, "desktop_open", {"target": "飞书"}) == "ask"
    p_open = store.latest_for_turn(sid, t2)
    assert p_open is not None
    assert store.decide(p_open["approval_id"], "approve_desktop_lease", session_id=sid)["status"] == "approved"
    store.begin_turn(sid, t3, "确认执行")
    assert store.authorize(sid, t3, "desktop_gui_action", {"action": "click", "x": 10, "y": 20}) == "execute"
    assert store.authorize(sid, t3, "desktop_set_clipboard", {"text": "abc"}) == "execute"
    assert store.authorize(sid, t3, "desktop_run_command", {"command": "whoami"}) == "ask"
    p_cmd = store.latest_for_turn(sid, t3)
    assert p_cmd is not None
    with pytest.raises(ProviderError) as lease_err:
        store.decide(p_cmd["approval_id"], "approve_desktop_lease", session_id=sid)
    assert lease_err.value.code == "lease_not_allowed"


def test_realtime_bailian_vision_fallback_and_app_alias(tmp_path, monkeypatch):
    # 1. Localized macOS app alias resolves /Applications/Lark.app when present.
    app_dir = tmp_path / "Applications"
    app_dir.mkdir()
    lark = app_dir / "Lark.app"
    lark.mkdir()
    monkeypatch.setattr("desktop_node.platform_macos.Path.home", lambda: tmp_path / "home")
    orig_path = MacOSDesktopAdapter._resolve_app_bundle

    def _patched_resolve(self, target):
        if target == "飞书":
            for cand in ("Lark", "Feishu"):
                p = app_dir / f"{cand}.app"
                if p.exists():
                    return str(p)
        return orig_path(self, target)

    monkeypatch.setattr(MacOSDesktopAdapter, "_resolve_app_bundle", _patched_resolve)
    launched = []

    def _fake_run(cmd, **kwargs):
        launched.append(cmd)
        if cmd == ["open", "-a", "飞书"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="Unable to find application named '飞书'")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("desktop_node.platform_macos.subprocess.run", _fake_run)
    res = MacOSDesktopAdapter().open_target("飞书", kind="app")
    assert res["ok"] is True
    assert res["opened"].endswith("Lark.app")
    assert launched[-1] == ["open", str(lark)]

    # 2. Realtime mode uses Bailian compatible-mode + qwen3-vl-plus fallback when text model is blank.
    rt_settings = Settings(
        _env_file=None,
        voice_mode="realtime",
        rt_provider="bailian",
        rt_workspace="ws-test",
        rt_api_key="rt-secret",
        model="",
    )
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", settings_getter=lambda: rt_settings)
    captured_requests = []

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            self.is_closed = False

        async def post(self, url, headers=None, json=None, timeout=None):
            captured_requests.append((url, headers, json))
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"choices": [{"message": {"content": "屏幕左上角看到飞书搜索框 [500, 250, 700, 350]"}}]},
            )

    monkeypatch.setattr("backend.app.desktop.httpx.AsyncClient", _FakeHttpClient)
    vision_out = asyncio.run(hub._analyze_screenshot(
        b64=base64.b64encode(b"img").decode("ascii"),
        mime="image/jpeg",
        question="飞书搜索框在哪",
        img_w=1280,
        img_h=800,
        scr_w=1470,
        scr_h=956,
        os_name="macos",
    ))
    assert "飞书搜索框" in vision_out["vision_analysis"]
    assert vision_out["vision_coord_space"] == "norm1000"
    assert vision_out["suggested_screen_coords"][0]["screen_x"] == 882
    assert vision_out["suggested_screen_coords"][0]["screen_y"] == 287
    fake_conn = SimpleNamespace(last_screenshot={"image_width": 1280, "image_height": 800, "screen_width": 1470, "screen_height": 956}, screen={"width": 1470, "height": 956})
    assert hub.convert_coordinates(fake_conn, 600, 300, coord_space="norm1000") == (882, 287)  # type: ignore[arg-type]
    assert captured_requests[0][0] == "https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert captured_requests[0][2]["model"] == "qwen3-vl-plus"


def test_error_log_store_redaction_and_routes(tmp_path):
    db_path = tmp_path / "assistant_state.sqlite3"
    store = ErrorLogStore(path=db_path, max_rows=55)
    for idx in range(60):
        store.record("model", f"err_{idx}", f"sample error {idx}")
    listed = store.list(limit=100)
    assert listed["total"] == 55

    store.record(
        "device",
        "device_realtime_error",
        "connect failed https://host/v1?key=topsecret_val Header: Bearer abcdef123456 with my-raw-secret",
        detail={"token": "hidden_tok", "url": "wss://host/ws?token=tok_xyz"},
        secrets=("my-raw-secret",),
    )
    reopened = ErrorLogStore(path=db_path, max_rows=55)
    dev_rows = reopened.list(source="device")
    assert dev_rows["total"] == 1
    row = dev_rows["items"][0]
    assert "topsecret_val" not in row["message"]
    assert "abcdef123456" not in row["message"]
    assert "my-raw-secret" not in row["message"]
    assert row["detail"]["token"] == "[已隐藏]"
    assert "tok_xyz" not in row["detail"]["url"]

    cfg = _base_settings(tmp_path)
    app = create_app(
        cfg,
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda c: _ScriptedLLM([]),
    )
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        app.state.error_log.record("desktop", "desktop_rpc_timeout", "mac rpc timed out")
        res = client.get("/api/insights/errors", params={"source": "desktop", "q": "timed out"})
        assert res.status_code == 200
        payload = res.json()
        assert payload["total"] == 1
        assert payload["items"][0]["code"] == "desktop_rpc_timeout"

        cleared = client.delete("/api/insights/errors", headers=HEADERS)
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] >= 1
        assert client.get("/api/insights/errors").json()["total"] == 0


def test_windows_app_resolver_shortcuts_and_uwp(tmp_path, monkeypatch):
    monkeypatch.setattr("desktop_node.platform_windows.Path.home", lambda: tmp_path / "home")
    prog_data = tmp_path / "ProgramData"
    start_programs = prog_data / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    start_programs.mkdir(parents=True)
    feishu_lnk = start_programs / "Feishu.lnk"
    feishu_lnk.write_text("", encoding="utf-8")

    monkeypatch.setenv("ProgramData", str(prog_data))
    monkeypatch.delenv("AppData", raising=False)
    monkeypatch.delenv("PUBLIC", raising=False)

    adapter = WindowsDesktopAdapter.__new__(WindowsDesktopAdapter)
    assert adapter._resolve_windows_app("飞书") == ("file", str(feishu_lnk))

    # Remove shortcuts and test UWP Get-StartApps JSON fallback.
    feishu_lnk.unlink()
    monkeypatch.setattr(
        "desktop_node.platform_windows.subprocess.run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0,
            stdout=json.dumps([{"Name": "WeChat", "AppID": "Tencent.WeChat_8wekyb3d8bbwe!App"}]),
            stderr="",
        ),
    )
    assert adapter._resolve_windows_app("微信") == ("uwp", "Tencent.WeChat_8wekyb3d8bbwe!App")


def test_chat_stream_sse_progress_and_multistep_desktop_limit(tmp_path, monkeypatch):
    # 1. TextToolSelection matches "打开飞书找张三聊天" directly without saying "电脑/桌面".
    cfg = _base_settings(tmp_path)
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", port=8003)
    app = create_app(
        cfg,
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda c: _ScriptedLLM([
            # Turn 1: initial open blocked before lease -> short-circuits confirmation prompt without 2nd LLM call
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "c-ask", "type": "function",
                "function": {"name": "desktop_open", "arguments": '{"target": "飞书"}'},
            }])],
            # Turn 2: after approve_desktop_lease -> server runs preconfirmed desktop_open immediately, then 5 follow-up rounds (= 6 total RPCs)
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "r2", "type": "function",
                "function": {"name": "desktop_inspect_screen", "arguments": '{"question": "飞书是否前置"}'},
            }])],
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "r3", "type": "function",
                "function": {"name": "desktop_gui_action", "arguments": '{"action": "hotkey", "keys": ["command", "k"]}'},
            }])],
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "r4", "type": "function",
                "function": {"name": "desktop_gui_action", "arguments": '{"action": "type_text", "text": "张三"}'},
            }])],
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "r5", "type": "function",
                "function": {"name": "desktop_inspect_screen", "arguments": '{"question": "联系人位置"}'},
            }])],
            [Completion(reply="", usage=None, finish_reason="tool_calls", tool_calls=[{
                "id": "r6", "type": "function",
                "function": {"name": "desktop_gui_action", "arguments": '{"action": "click", "x": 180, "y": 140, "observation_id": "obs_feishu_2"}'},
            }])],
            ["已打开飞书并切换到张三的对话框。", Completion(reply="已打开飞书并切换到张三的对话框。", usage=None, finish_reason="stop")],
        ]),
        desktop_hub=hub,
    )
    rpc_calls = []
    screenshot_seq = [0]

    class _StreamWs:
        async def send_json(self, _data):
            pass

        async def close(self, code=1000):
            pass

    stream_conn = DesktopNodeConnection(
        ws=_StreamWs(), hub=hub, node_id="mac-main", name="My Mac",  # type: ignore[arg-type]
        os_name="macos", hostname="mac", arch="arm64",
        capabilities=["screenshot", "open", "gui", "shell"],
        screen={"width": 1470, "height": 956}, control_mode="confirm",
    )

    async def _stream_rpc(action, params=None, timeout=25.0):
        rpc_calls.append(action)
        if action == "screenshot":
            screenshot_seq[0] += 1
            return {
                "observation_id": f"obs_feishu_{screenshot_seq[0]}",
                "image_base64": base64.b64encode(b"fake").decode("ascii"),
                "mime_type": "image/jpeg",
                "image_width": 1280,
                "image_height": 800,
                "screen_width": 1470,
                "screen_height": 956,
                "active_window": {"app": "Lark", "title": "飞书"},
            }
        return {"ok": True}

    stream_conn.rpc = _stream_rpc  # type: ignore[method-assign]
    hub.active["mac-main"] = stream_conn
    monkeypatch.setattr(
        "backend.app.desktop.DesktopHub._analyze_screenshot",
        lambda self, **kw: asyncio.sleep(0, result={"vision_analysis": "搜索框在左侧"}),
    )

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        sel = client.put("/api/assistant/selection", json={"selected_tool_ids": ["desktop_control"], "selected_kb_ids": []}, headers=HEADERS)
        assert sel.status_code == 200

        # Check TextToolSelection preloading on app-launch phrasing without saying "电脑"
        ctx = app.state.service.tool_context(app.state.service.new_session(), uuid4(), "text", "帮我打开飞书找张三聊天")
        tts = TextToolSelection(ctx)
        assert "desktop_open" in tts.active_names()
        assert "desktop_gui_action" in tts.active_names()

        res1 = client.post("/chat", json={"message": "帮我打开飞书找张三聊天"})
        assert res1.status_code == 200, res1.text
        r1 = res1.json()
        sid = r1["session_id"]
        pa_id = r1["pending_approval"]["approval_id"]
        dec = client.post(
            f"/api/approvals/{pa_id}",
            json={"decision": "approve_desktop_lease", "session_id": sid},
            headers=HEADERS,
        )
        assert dec.status_code == 200

        # Stream turn 2 over /chat/stream SSE and verify real-time tool events + 6-round completion.
        with client.stream("POST", "/chat/stream", json={"session_id": sid, "message": "确认执行"}) as stream_res:
            assert stream_res.status_code == 200
            raw_sse = "".join(stream_res.iter_text())

        events = []
        for block in raw_sse.strip().split("\n\n"):
            ev_name, ev_data = "", ""
            for line in block.splitlines():
                if line.startswith("event:"):
                    ev_name = line[6:].strip()
                elif line.startswith("data:"):
                    ev_data = line[5:].strip()
            if ev_name and ev_data:
                events.append((ev_name, json.loads(ev_data)))

        tool_events = [item for item in events if item[0] == "tool"]
        assert any(ev["phase"] == "start" and ev["tool_name"] == "desktop_open" and ev["detail"] == "飞书" for _, ev in tool_events)
        assert any(ev["phase"] == "end" and ev["tool_name"] == "desktop_gui_action" and ev["status"] == "ok" for _, ev in tool_events)
        done_payload = [ev for kind, ev in events if kind == "done"][-1]
        assert "已打开飞书" in done_payload["reply"]
        assert len(rpc_calls) == 6
        # Verify masking in progress summary for typed text
        type_ev = [ev for _, ev in tool_events if ev.get("tool_name") == "desktop_gui_action" and "输入" in ev.get("detail", "")]
        assert type_ev and "张三" not in type_ev[0]["detail"]
        assert "2 字" in type_ev[0]["detail"]


def test_desktop_node_hud_description_and_handle_request():
    assert _describe_rpc_for_hud("open", {"target": "飞书"}) == ("正在打开", "")
    assert _describe_rpc_for_hud("gui_action", {"action": "type_text", "text": "top-secret"}) == ("正在输入", "")
    assert _describe_rpc_for_hud("gui_action", {"action": "hotkey", "keys": ["command", "k"]}) == ("正在操作", "")

    events = []

    class _FakeHud:
        def show(self, label, detail=""):
            events.append(("show", label, detail))

        def schedule_hide(self, delay=4.5):
            events.append(("schedule_hide", delay))

        def suspend_for_capture(self):
            return None

        def restore_after_capture(self, state):
            return None

    class _FakeWs:
        def __init__(self):
            self.sent = []

        async def send(self, text):
            self.sent.append(json.loads(text))

    class _FakeAdapter:
        os_name = "macos"

        def screen_size(self):
            return {"width": 1000, "height": 800}

        def visible_windows(self):
            return []

        def capture_screenshot(self, **kw):
            return {"image_base64": "x"}

    ws = _FakeWs()
    asyncio.run(_handle_request(
        ws,
        _FakeAdapter(),  # type: ignore[arg-type]
        {"request_id": "req-hud-1", "action": "screenshot", "params": {}},
        allow_shell=True,
        allow_gui=True,
        hud=_FakeHud(),
    ))
    assert events[0] == ("show", "正在查看屏幕", "")
    assert events[1][0] == "schedule_hide"
    assert ws.sent[0]["ok"] is True

    # Verify Tauri NDJSON HUD event channel (replaces legacy Swift/Tk overlay)
    sent_payloads = []
    from desktop_node.overlay import ScreenOverlayHUD
    hud = ScreenOverlayHUD(enabled=True, emit=sent_payloads.append)
    hud.show("正在打开")
    assert sent_payloads[0] == {"event": "hud", "op": "status", "label": "正在打开", "tone": "active"}
    hud.hide()
    assert sent_payloads[1] == {"event": "hud", "op": "hide", "label": "", "tone": "idle"}


def test_ui_tree_element_index_and_click_and_type(tmp_path, monkeypatch):
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    rpc_calls = []

    class _UiWs:
        async def send_json(self, _data):
            pass

        async def close(self, code=1000):
            pass

    ui_conn = DesktopNodeConnection(
        ws=_UiWs(), hub=hub, node_id="mac-ui", name="My Mac",  # type: ignore[arg-type]
        os_name="macos", hostname="mac", arch="arm64",
        capabilities=["screenshot", "open", "gui", "shell"],
        screen={"width": 1470, "height": 956},
    )

    async def _ui_rpc(action, params=None, timeout=25.0):
        rpc_calls.append((action, params))
        if action == "screenshot":
            return {
                "image_base64": base64.b64encode(b"img").decode("ascii"),
                "mime_type": "image/jpeg",
                "image_width": 1280,
                "image_height": 800,
                "screen_width": 1470,
                "screen_height": 956,
                "active_window": {"app": "飞书", "title": "飞书"},
                "focused_element": {"role": "AXTextField", "name": "搜索", "value": ""},
                "ui_elements": [
                    {"index": 0, "role": "AXButton", "name": "搜索（⌘＋K）", "value": "", "x": 34, "y": 143, "focused": False},
                ],
            }
        return {
            "ok": True,
            "action": params["action"],
            "active_window": {"app": "飞书", "title": "飞书"},
            "focused_element": {"role": "AXTextField", "name": "搜索", "value": "Friday"},
        }

    ui_conn.rpc = _ui_rpc  # type: ignore[method-assign]
    hub.active["mac-ui"] = ui_conn
    vision_called = []

    async def _fake_vision(**kw):
        vision_called.append(kw["question"])
        return {"vision_analysis": "搜索下拉列表显示 Friday [40, 220, 220, 260]"}

    monkeypatch.setattr(hub, "_analyze_screenshot", _fake_vision)

    async def _run():
        inspected = await DesktopInspectScreenTool(hub).run({})
        assert vision_called and "联系人列表" in vision_called[0]
        assert inspected["ui_elements"][0]["name"] == "搜索（⌘＋K）"
        assert "element_index" in inspected["targeting_hint"]
        assert rpc_calls[-1][0] == "screenshot"

        gui = DesktopGuiActionTool(hub)
        res = await gui.run({
            "action": "click_and_type",
            "element_index": 0,
            "text": "Friday",
            "submit": True,
            "observation_id": inspected["observation_id"],
        })
        assert res["screen_coords"] == {"x": 34, "y": 143}
        assert res["matched_element"]["name"] == "搜索（⌘＋K）"
        assert res["focused_element"]["value"] == "Friday"
        assert rpc_calls[-1][1]["submit"] is True

        inspected2 = await DesktopInspectScreenTool(hub).run({})
        with pytest.raises(ProviderError) as err:
            await gui.run({"action": "click", "element_index": 5, "observation_id": inspected2["observation_id"]})
        assert err.value.code == "invalid_element_index"

        # Verify key_press + string keys coercion via TurnTools + ToolGateway and DSML cleanup
        from backend.app.tool_dialogue import TurnTools, _strip_dsml
        from backend.app.tool_gateway import ToolGateway
        assert _strip_dsml("已完成部分。\n<｜DSML｜calls>\n</｜DSML｜calls>") == "已完成部分。"
        gw = ToolGateway()
        sid, tid = uuid4(), uuid4()
        tt = TurnTools(ToolRegistry([gui]), None, (), sid, tid, "text", tool_gateway=gw)
        blocked_out = await tt.execute("desktop_gui_action", '{"action":"key_press","keys":"Escape"}', "call-esc-ask")
        assert blocked_out["error"] == "confirmation_required"
        gw.confirmations.decide(blocked_out["approval_id"], "approve_desktop_lease", session_id=sid)
        out_esc = await tt.execute("desktop_gui_action", '{"action":"key_press","keys":"Escape"}', "call-esc-ok")
        assert out_esc["ok"] is True
        assert rpc_calls[-1][1]["action"] == "hotkey"
        assert rpc_calls[-1][1]["keys"] == ["Escape"]

    asyncio.run(_run())

    # Test shared _paste_via_clipboard flow cleanly
    clip_ops = []

    class _FakeClipAdapter(DesktopAdapter):
        os_name = "macos"

        def __init__(self):
            self.actions = []
            self._clip = "old-clip"

        def screen_size(self):
            return {"width": 100, "height": 100}

        def active_window(self):
            return {"app": "飞书", "title": ""}

        def capture_screenshot(self, **kw):
            return {}

        def clipboard_get(self):
            clip_ops.append(("get", self._clip))
            return {"text": self._clip, "truncated": "false"}

        def clipboard_set(self, text):
            clip_ops.append(("set", text))
            self._clip = text
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0, submit=False, _readback=True):
            self.actions.append((action, keys))
            return {"ok": True}

    ca = _FakeClipAdapter()
    assert ca._paste_via_clipboard("你好", ["command", "v"], "return", submit=True) is True
    assert ca.actions == [("hotkey", ["command", "v"]), ("hotkey", ["return"])]
    assert clip_ops == [("get", "old-clip"), ("set", "你好"), ("set", "old-clip")]


def test_desktop_planner_routing_in_realtime_mode(tmp_path):
    rt_cfg = Settings(
        _env_file=None,
        voice_mode="realtime",
        rt_provider="bailian",
        rt_workspace="ws-plan",
        rt_api_key="rt-secret",
        model="",
        desktop_enabled=True,
        usage_log_path=None,
        history_db_path=tmp_path / "conv.sqlite3",
        assistant_db_path=tmp_path / "state.sqlite3",
    )
    planner_cfg = build_desktop_planner_config(rt_cfg)
    assert planner_cfg is not None
    assert planner_cfg.voice_mode == "pipeline"
    assert planner_cfg.model == "qwen3.5-plus"
    assert planner_cfg.base_url == "https://ws-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    assert desktop_planner_uses_direct_vision(rt_cfg) is True

    # Even when a text-only daily model (deepseek-flash-latest) is configured alongside Bailian realtime,
    # leaving desktop_planner_model blank auto-routes desktop tasks to Bailian qwen3.5-plus.
    from pydantic import SecretStr
    mixed_default_cfg = rt_cfg.model_copy(update={
        "provider": "tokendance",
        "base_url": "https://tokendance.space/gateway/v1",
        "api_key": SecretStr("td-secret"),
        "model": "deepseek-flash-latest",
        "desktop_planner_model": "",
    })
    mixed_default = build_desktop_planner_config(mixed_default_cfg)
    assert mixed_default is not None
    assert mixed_default.provider == "bailian"
    assert mixed_default.model == "qwen3.5-plus"
    assert desktop_planner_uses_direct_vision(mixed_default_cfg) is True

    override_cfg = rt_cfg.model_copy(update={"desktop_planner_model": "qwen-max"})
    assert build_desktop_planner_config(override_cfg).model == "qwen-max"  # type: ignore[union-attr]
    assert desktop_planner_uses_direct_vision(override_cfg) is False

    # When main text model points to tokendance/deepseek while desktop_planner_model is qwen3.5-flash,
    # it must route qwen3.5-flash to Bailian compatible-mode + rt_api_key rather than tokendance.
    mixed_cfg = rt_cfg.model_copy(update={
        "provider": "tokendance",
        "base_url": "https://tokendance.space/gateway/v1",
        "api_key": SecretStr("td-secret"),
        "model": "deepseek-flash-latest",
        "desktop_planner_model": "qwen3.5-flash",
    })
    mixed_plan = build_desktop_planner_config(mixed_cfg)
    assert mixed_plan is not None
    assert mixed_plan.provider == "bailian"
    assert mixed_plan.base_url == "https://ws-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    assert mixed_plan.api_key.get_secret_value() == "rt-secret"
    assert mixed_plan.model == "qwen3.5-flash"
    assert desktop_planner_uses_direct_vision(mixed_cfg) is True

    base_calls = []
    planner_calls = []

    class _BaseProvider:
        async def complete(self, messages):
            base_calls.append(messages[-1]["content"])
            return Completion(reply="普通聊天用默认引擎", usage=None, finish_reason="stop")

        async def complete_stream(self, messages, tools=None):
            base_calls.append(messages[-1]["content"])
            yield "普通聊天用默认引擎"
            yield Completion(reply="普通聊天用默认引擎", usage=None, finish_reason="stop")

        async def close(self):
            return None

    class _PlannerProvider:
        def __init__(self, cfg):
            self.cfg = cfg
            self.closed = False

        async def complete_stream(self, messages, tools=None):
            planner_calls.append((self.cfg.model, [t["function"]["name"] for t in (tools or [])]))
            yield "已切换到强规划模型执行。"
            yield Completion(reply="已切换到强规划模型执行。", usage=None, finish_reason="stop")

        async def close(self):
            self.closed = True

    created_planners = []

    def _planner_factory(cfg):
        p = _PlannerProvider(cfg)
        created_planners.append(p)
        return p

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    service = ChatService(rt_cfg, _BaseProvider(), planner_factory=_planner_factory)
    from backend.app.desktop_tools import build_desktop_tools
    service.tools = ToolRegistry(build_desktop_tools(hub))

    async def _run():
        # Ordinary greeting keeps default realtime engine
        r_plain = await service.chat(ChatRequest(message="你好呀"))
        assert "普通聊天" in r_plain.reply
        assert len(base_calls) == 1 and len(planner_calls) == 0

        # Desktop task automatically routes to planner_factory (`qwen3.5-plus`) and closes it cleanly
        r_desk = await service.chat(ChatRequest(message="打开飞书找张三聊天"))
        assert r_desk.model == "qwen3.5-plus"
        assert "强规划" in r_desk.reply
        assert len(planner_calls) == 1
        assert created_planners[0].closed is True

    asyncio.run(_run())


def test_direct_vision_som_injects_image_and_prunes_prior_frames(tmp_path, monkeypatch):
    from backend.app.desktop_tools import build_desktop_tools
    from backend.app.llm import Completion
    from backend.app.schemas import ChatRequest
    from backend.app.service import ChatService
    from backend.app.tools import ToolRegistry

    # Fail loudly if two-hop VLM fallback _analyze_screenshot were ever called in direct_vision mode.
    async def _forbid_vlm(*args, **kwargs):
        raise AssertionError("_analyze_screenshot must not run when direct_vision=True")

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    monkeypatch.setattr(hub, "_analyze_screenshot", _forbid_vlm)

    rt_cfg = Settings(
        _env_file=None,
        voice_mode="realtime",
        rt_provider="bailian",
        rt_api_key="rt-secret",
        model="",
        desktop_enabled=True,
        usage_log_path=None,
        history_db_path=tmp_path / "conv.sqlite3",
        assistant_db_path=tmp_path / "state.sqlite3",
    )

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    from backend.app.desktop import DesktopNodeConnection
    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="macos-test", name="MacBook",
        os_name="macos", screen={"width": 1440, "height": 900},
    )
    frame_no = {"n": 0}

    async def _fake_rpc(action, params=None, timeout=15.0):
        assert action == "screenshot"
        assert params and params.get("som") is True
        frame_no["n"] += 1
        raw_b64 = base64.b64encode(b"raw-jpeg").decode("ascii")
        som_b64 = base64.b64encode(f"som-frame-{frame_no['n']}".encode("ascii")).decode("ascii")
        return {
            "image_base64": raw_b64,
            "mime_type": "image/jpeg",
            "som_image_base64": som_b64,
            "som_mime_type": "image/jpeg",
            "som_annotated": True,
            "image_width": 1280,
            "image_height": 800,
            "screen_width": 1440,
            "screen_height": 900,
            "active_window": {"app": "Feishu", "title": "Feishu"},
            "ui_elements": [
                {"index": 0, "role": "AXTextField", "name": "搜索", "x": 180, "y": 42, "width": 220, "height": 28},
                {"index": 1, "role": "AXGroup", "name": "Friday", "x": 200, "y": 145, "width": 260, "height": 48},
            ],
        }

    monkeypatch.setattr(conn, "rpc", _fake_rpc)
    hub.active["macos-test"] = conn

    captured_rounds: list[list[dict]] = []

    class _MultimodalPlanner:
        def __init__(self, cfg):
            self.cfg = cfg

        async def complete_stream(self, messages, tools=None):
            # Snapshot deep copies of messages seen at each round
            captured_rounds.append(json.loads(json.dumps(messages)))
            step = len(captured_rounds)
            if step == 1:
                yield Completion(
                    reply=None, usage=None, finish_reason="tool_calls",
                    tool_calls=[{"id": "c1", "type": "function", "function": {"name": "desktop_inspect_screen", "arguments": "{}"}}],
                )
                return
            if step == 2:
                yield Completion(
                    reply=None, usage=None, finish_reason="tool_calls",
                    tool_calls=[{"id": "c2", "type": "function", "function": {"name": "desktop_inspect_screen", "arguments": "{}"}}],
                )
                return
            yield "已在 SoM 截图中定位 Friday 并准备就绪。"
            yield Completion(reply="已在 SoM 截图中定位 Friday 并准备就绪。", usage=None, finish_reason="stop")

        async def close(self):
            return None

    class _DummyBase:
        async def close(self):
            return None

    service = ChatService(rt_cfg, _DummyBase(), planner_factory=_MultimodalPlanner)
    service.tools = ToolRegistry(build_desktop_tools(hub))

    async def _run():
        resp = await service.chat(ChatRequest(message="看下屏幕上的飞书界面"))
        assert resp.model == "qwen3.5-plus"
        assert "Friday" in resp.reply

    asyncio.run(_run())
    assert len(captured_rounds) == 3

    # Round 2 sees annotated frame 1 directly via user multimodal message
    round2_images = [
        part["image_url"]["url"]
        for m in captured_rounds[1]
        if isinstance(m.get("content"), list)
        for part in m["content"]
        if isinstance(part, dict) and part.get("type") == "image_url"
    ]
    assert len(round2_images) == 1
    assert base64.b64encode(b"som-frame-1").decode("ascii") in round2_images[0]

    # Round 3 has pruned frame 1 to text stub and sends ONLY frame 2 (O(1) image tokens)
    round3_images = [
        part["image_url"]["url"]
        for m in captured_rounds[2]
        if isinstance(m.get("content"), list)
        for part in m["content"]
        if isinstance(part, dict) and part.get("type") == "image_url"
    ]
    assert len(round3_images) == 1
    assert base64.b64encode(b"som-frame-2").decode("ascii") in round3_images[0]
    assert any(
        isinstance(m.get("content"), str) and "已省略更早一轮截图" in m["content"]
        for m in captured_rounds[2]
    )


def test_bailian_qwen35_disables_thinking_for_desktop_tools_and_som_boxes(tmp_path):
    from desktop_node.som import annotate_screenshot_som, build_som_boxes
    from backend.app.llm import OpenAICompatibleProvider

    # 1. Verify OpenAICompatibleProvider sets extra_body={"enable_thinking": False} only when desktop tools active
    cfg = Settings(
        _env_file=None,
        provider="bailian",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="sk-test",
        model="qwen3.5-plus",
        usage_log_path=None,
    )
    provider = OpenAICompatibleProvider(cfg)
    recorded_kwargs = []

    class _FakeStream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    async def _fake_create(**kwargs):
        recorded_kwargs.append(kwargs)
        return _FakeStream()

    provider.client.chat.completions.create = _fake_create  # type: ignore[method-assign]

    async def _check_calls():
        async for _ in provider.complete_stream(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "desktop_inspect_screen", "parameters": {}}}],
        ):
            pass
        async for _ in provider.complete_stream(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "get_weather", "parameters": {}}}],
        ):
            pass
        await provider.close()

    asyncio.run(_check_calls())
    assert recorded_kwargs[0].get("extra_body") == {"enable_thinking": False}
    assert "extra_body" not in recorded_kwargs[1]
    assert supports_native_vision("qwen3.5-plus") and supports_native_vision("qwen3.5-flash")
    assert not supports_native_vision("qwen-plus") and not supports_native_vision("deepseek-flash-latest")

    # 2. Verify SoM box projection preserves exact indices even when huge container elements are skipped
    elements = [
        {"index": 0, "x": 720, "y": 450, "width": 1430, "height": 890},  # full-screen backdrop -> skipped
        {"index": 3, "x": 180, "y": 90, "width": 200, "height": 40},    # valid control -> keeps idx=3
    ]
    boxes = build_som_boxes(elements, image_width=1280, image_height=800, screen_width=1440, screen_height=900)
    assert len(boxes) == 1
    assert boxes[0]["idx"] == 3
    assert boxes[0]["left"] < 160 < boxes[0]["left"] + boxes[0]["width"]

    if sys.platform == "darwin":
        ppm = tmp_path / "t.ppm"
        jpg = tmp_path / "t.jpg"
        ppm.write_bytes(b"P6\n160 100\n255\n" + b"\xee\xee\xee" * (160 * 100))
        subprocess.run(["sips", "-s", "format", "jpeg", str(ppm), "--out", str(jpg)], check=True, capture_output=True)
        out_jpg, ok = annotate_screenshot_som(
            jpg.read_bytes(),
            [{"index": 3, "x": 60, "y": 40, "width": 60, "height": 24}],
            image_width=160, image_height=100, screen_width=160, screen_height=100,
        )
        assert ok is True and out_jpg.startswith(b"\xff\xd8")


def test_unified_connections_saves_desktop_models(tmp_path):
    cfg = _base_settings(tmp_path)
    app = create_app(cfg, settings_store=SettingsStore(tmp_path / ".env"))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        resp = client.put(
            "/api/settings/connections",
            json={
                "voice_mode": "realtime",
                "rt_provider": "bailian",
                "rt_workspace": "",
                "rt_model": "qwen3.8-omni-flash-realtime",
                "rt_voice": "Tina",
                "rt_api_key": "rt-k",
                "base_url": cfg.base_url,
                "provider": cfg.provider,
                "desktop_planner_model": "qwen3.5-flash",
                "desktop_vision_model": "qwen3-vl-plus",
            },
            headers=HEADERS,
        )
        assert resp.status_code == 200
        body = resp.json()["text"]
        assert body["desktop_planner_model"] == "qwen3.5-flash"
        assert body["desktop_vision_model"] == "qwen3-vl-plus"
        fetched = client.get("/api/settings").json()
        assert fetched["desktop_planner_model"] == "qwen3.5-flash"
        assert fetched["desktop_vision_model"] == "qwen3-vl-plus"
        page = client.get("/").text
        assert "model-overview-panel" in page and "desktop-model-panel" in page
        assert 'id="stop-turn"' in page and "desktop-model-summary" not in page


def test_gui_action_normalization_error_detail_and_circuit_breaker(tmp_path):
    from backend.app.llm import Completion
    from backend.app.schemas import ChatRequest
    from backend.app.service import ChatService
    from backend.app.tool_dialogue import _normalize_tool_arguments
    from backend.app.tools import ToolRegistry, ToolSpec

    # 1. Null optional fields, float coords, type/content aliases, coordinate pairs all normalize cleanly
    n1 = _normalize_tool_arguments("desktop_gui_action", {
        "action": "click_and_type",
        "element_index": 0.0,
        "text": "你好",
        "x": None,
        "y": None,
        "coord_space": None,
        "submit": "false",
        "keys": None,
        "scroll_y": None,
        "node_id": None,
        "button": "left",
    })
    assert n1 == {"action": "click_and_type", "element_index": 0, "text": "你好", "submit": False}

    n2 = _normalize_tool_arguments("desktop_gui_action", {
        "action": "type",
        "content": "你好",
        "coordinate": [864.4, 838.6],
    })
    assert n2 == {"action": "type_text", "text": "你好", "x": 864, "y": 839}

    # 2. SchemaValidationError surfaces exact field detail & circuit breaker halts after 3 error rounds
    class _BrokenTool:
        spec = ToolSpec(
            "desktop_bad_demo",
            "demo",
            {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"], "additionalProperties": False},
            permission="read",
        )

        async def run(self, arguments, *, trace=None):
            return {"ok": True}

    calls_seen = []

    class _AlwaysWrongProvider:
        async def complete_stream(self, messages, tools=None):
            calls_seen.append((len(calls_seen), len(tools or [])))
            if tools:
                yield Completion(
                    reply=None, usage=None, finish_reason="tool_calls",
                    tool_calls=[{"id": f"e{len(calls_seen)}", "type": "function", "function": {"name": "desktop_bad_demo", "arguments": '{"count":"bad"}'}}],
                )
                return
            # Expect final forced summary turn with tools=[] and circuit breaker notice
            assert any("连续 3 轮工具调用出错" in str(m.get("content") or "") for m in messages)
            yield "参数有误已停止尝试。"
            yield Completion(reply="参数有误已停止尝试。", usage=None, finish_reason="stop")

        async def close(self):
            return None

    cfg = _base_settings(tmp_path).model_copy(update={"desktop_planner_model": "gpt-4o"})
    svc = ChatService(cfg, _AlwaysWrongProvider())
    svc.tools = ToolRegistry([_BrokenTool()])

    async def _run():
        res = await svc.chat(ChatRequest(message="执行演示"))
        assert "停止尝试" in res.reply
        # Confirm SchemaValidationError detail reached the model directly
        with pytest.raises(Exception) as exc_info:
            await svc.tools.call("desktop_bad_demo", {"count": "bad"}, confirmed=True)
        assert "count" in str(exc_info.value)

    asyncio.run(_run())
    # Must stop after 3 failing tool rounds + 1 forced summary turn = 4 LLM calls total (NOT 17!)
    assert [n_tools for _, n_tools in calls_seen] == [1, 1, 1, 0]


def test_chat_cancel_and_text_stop_intent(tmp_path):
    cfg = _base_settings(tmp_path)
    started_evt = asyncio.Event()
    cancelled_evt = asyncio.Event()

    class _HangingProvider:
        async def complete_stream(self, messages, tools=None):
            started_evt.set()
            try:
                await asyncio.sleep(10)
                yield "done"
                yield Completion(reply="done", usage=None, finish_reason="stop")
            except asyncio.CancelledError:
                cancelled_evt.set()
                raise

        async def close(self):
            return None

    from backend.app.llm import Completion
    app = create_app(cfg, settings_store=SettingsStore(tmp_path / ".env"), provider_factory=lambda _c: _HangingProvider())
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        sid = str(app.state.service.new_session())

        async def _drive_cancel():
            import httpx
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as ac:
                chat_task = asyncio.create_task(ac.post("/chat", json={"message": "一直跑", "session_id": sid}))
                await asyncio.wait_for(started_evt.wait(), timeout=2.0)
                stop_res = await ac.post("/chat", json={"message": "停止", "session_id": sid})
                assert stop_res.status_code == 200
                assert stop_res.json()["reply"] == "已停止当前操作。"
                first_res = await asyncio.wait_for(chat_task, timeout=2.0)
                assert first_res.status_code in (409, 200)
                assert cancelled_evt.is_set()

        asyncio.run(_drive_cancel())

        # Direct /chat/cancel endpoint on explicit unknown/idle session stays safe and well-typed
        res = client.post("/chat/cancel", json={"session_id": sid}, headers=HEADERS)
        assert res.status_code == 200 and res.json()["ok"] is True


def test_desktop_tool_rounds_prune_only_prior_ui_elements(tmp_path, monkeypatch):
    metadata = {
        "node_id": "node",
        "active_window": {"title": "窗口"},
        "screen": {"width": 1280, "height": 720},
        "captured_at": "2026-11-24T00:00:00Z",
        "vision_analysis": "窗口说明",
    }
    first = {**metadata, "ui_elements": [{"index": 0}, {"index": 1}]}
    latest = {**metadata, "ui_elements": [{"index": 2}]}
    results = iter((first, latest))
    seen = []

    async def inspect_screen(**kwargs):
        return next(results)

    class Planner:
        async def complete_stream(self, messages, tools=None):
            seen.append([json.loads(msg["content"]) for msg in messages if msg["role"] == "tool"])
            if len(seen) <= 2:
                yield Completion(None, None, "tool_calls", tool_calls=[{
                    "id": f"inspect-{len(seen)}",
                    "type": "function",
                    "function": {"name": "desktop_inspect_screen", "arguments": "{}"},
                }])
            else:
                yield Completion(None, None, "stop")

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    monkeypatch.setattr(hub, "inspect_screen", inspect_screen)
    service = ChatService(_base_settings(tmp_path), None)
    service.tools = ToolRegistry([DesktopInspectScreenTool(hub)])
    context = service.tool_context(service.new_session(), uuid4(), "text", "查看电脑屏幕")

    asyncio.run(ToolConversation(Planner(), context).complete([{"role": "user", "content": "查看电脑屏幕"}]))

    assert seen[1] == [first]
    assert seen[2] == [
        {
            **metadata,
            "ui_elements_omitted": 2,
            "ui_elements_note": "已省略更早一轮的控件树，请以最新一次 desktop_inspect_screen 的 ui_elements 为准",
        },
        latest,
    ]
    assert context.outputs["inspect-1"] == first
    assert context.outputs["inspect-2"] == latest


def test_desktop_disconnect_closes_shared_vision_client_and_clears_screen_cache(tmp_path):
    async def scenario():
        hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
        vision_client = hub._get_vision_client()
        assert isinstance(vision_client, httpx.AsyncClient)
        assert hub._get_vision_client() is vision_client

        async def close_socket(code):
            assert code == 1001

        conn = DesktopNodeConnection(
            ws=SimpleNamespace(close=close_socket), hub=hub, node_id="node", name="PC", os_name="windows",
            last_screenshot={"bytes": b"raw"}, last_som_screenshot={"data_url": "frame"},
            last_ui_elements=[{"index": 0}],
        )
        hub.active[conn.node_id] = conn
        await hub.disconnect()

        assert vision_client.is_closed and hub._vision_client is None
        assert conn.last_screenshot is None
        assert conn.last_som_screenshot is None
        assert conn.last_ui_elements == []
        replacement = hub._get_vision_client()
        assert replacement is not vision_client and not replacement.is_closed
        await hub.disconnect()

    asyncio.run(scenario())


def test_desktop_rpc_error_is_recorded_once_through_fastapi(tmp_path):
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    app = create_app(
        _base_settings(tmp_path),
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda cfg: _ScriptedLLM([]),
        desktop_hub=hub,
    )

    async def send_json(message):
        conn.handle_message({
            "type": "rpc_response", "request_id": message["request_id"], "ok": False,
            "error": {"code": "desktop_rpc_failed", "message": "操作失败"},
        })

    conn = DesktopNodeConnection(
        ws=SimpleNamespace(send_json=send_json), hub=hub, node_id="node", name="PC", os_name="windows",
    )
    errors = []

    @app.get("/test-desktop-rpc")
    async def invoke_rpc():
        try:
            return await conn.rpc("screenshot")
        except ProviderError as error:
            errors.append(error)
            raise

    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        response = client.get("/test-desktop-rpc")
        assert response.status_code == 502
        assert response.json()["detail"]["code"] == "desktop_rpc_failed"
        rows = app.state.error_log.list(source="desktop")
        assert rows["total"] == 1
        assert rows["items"][0]["detail"] == {"node_id": "node", "action": "screenshot"}
        assert len(errors) == 1 and getattr(errors[0], "_error_logged", False) is True


def test_focus_and_wait_actions_activate_existing_windows_and_preserve_rpc_validation(tmp_path, monkeypatch):
    match = {"active_window": {"app": "Editor", "title": "Draft"}, "focused_element": None}
    mac = MacOSDesktopAdapter()
    win = WindowsDesktopAdapter.__new__(WindowsDesktopAdapter)
    monkeypatch.setattr(mac, "_has_accessibility_access", lambda: True)
    monkeypatch.setattr(mac, "post_action_readback", lambda: match)
    monkeypatch.setattr(win, "post_action_readback", lambda: match)
    sleep = Mock()
    monkeypatch.setattr("desktop_node.platform_base.time.sleep", sleep)

    script = Mock(return_value=SimpleNamespace(returncode=0, stdout="focused"))
    monkeypatch.setattr("desktop_node.platform_macos.subprocess.run", script)
    assert mac.gui_action("focus_window", text="DRAFT")["active_window"] == match["active_window"]
    assert script.call_args.args[0][-1] == "DRAFT"
    script.return_value.stdout = "not_found"
    with pytest.raises(DesktopRpcError) as missing_mac:
        mac.gui_action("focus_window", text="Absent")
    assert missing_mac.value.code == "window_not_found"

    def enumerate_windows(callback, data):
        for hwnd in (1, 2):
            if not callback(hwnd, data):
                break

    def copy_title(hwnd, buffer, size):
        buffer.value = "Draft"

    user32 = SimpleNamespace(
        EnumWindows=enumerate_windows, IsWindowVisible=lambda hwnd: hwnd.value == 2,
        GetWindowTextLengthW=lambda hwnd: 5, GetWindowTextW=copy_title,
        IsIconic=lambda hwnd: True, ShowWindow=Mock(), SetForegroundWindow=Mock(return_value=True),
        GetForegroundWindow=Mock(return_value=2), GetWindowThreadProcessId=Mock(),
    )
    kernel32 = SimpleNamespace(OpenProcess=Mock(return_value=0))
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *_: lambda callback: callback, raising=False)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32), raising=False)
    assert win.gui_action("focus_window", text="DRAFT")["active_window"] == match["active_window"]
    assert user32.ShowWindow.call_args.args[0].value == 2 and user32.ShowWindow.call_args.args[1] == 9
    assert user32.SetForegroundWindow.call_args.args[0].value == 2
    with pytest.raises(DesktopRpcError) as missing_win:
        win.gui_action("focus_window", text="Absent")
    assert missing_win.value.code == "window_not_found"

    def copy_executable(handle, flags, buffer, size):
        buffer.value = "C:/apps/Editor.exe"
        return True

    kernel32.OpenProcess.return_value = 42
    kernel32.QueryFullProcessImageNameW = copy_executable
    kernel32.CloseHandle = Mock()
    assert win.gui_action("focus_window", text="editor.exe")["ok"] is True
    kernel32.CloseHandle.assert_called_once()

    for adapter in (mac, win):
        with pytest.raises(DesktopRpcError) as missing_text:
            adapter.gui_action("focus_window", text=" ")
        assert missing_text.value.code == "invalid_args"
        assert adapter.gui_action("wait")["wait_seconds"] == 1.5
        assert adapter.gui_action("wait", wait_seconds=99)["wait_seconds"] == 5.0
        assert adapter.gui_action("wait", wait_seconds=0)["active_window"] == match["active_window"]
        sleep.assert_called_with(0.2)

    for alias in ("switch_window", "activate"):
        normalized = _normalize_tool_arguments("desktop_gui_action", {"action": alias, "text": "Draft"})
        assert normalized["action"] == "focus_window"
        assert _progress_detail("desktop_gui_action", normalized) == "切换窗口 Draft"
    wait = _normalize_tool_arguments("desktop_gui_action", {"action": "sleep", "wait_seconds": "2.5"})
    assert wait == {"action": "wait", "wait_seconds": 2.5}
    assert _progress_detail("desktop_gui_action", wait) == "等待 2.5s"
    assert execute_rpc(win, "gui_action", wait)["wait_seconds"] == 2.5
    with pytest.raises(DesktopRpcError) as gui_disabled:
        execute_rpc(win, "gui_action", wait, allow_gui=False)
    assert gui_disabled.value.code == "gui_disabled"
    hub = DesktopHub(path=tmp_path / "desktop-nodes.json")
    tool = DesktopGuiActionTool(hub)
    assert tool.spec.permission == "write"
    with pytest.raises(ProviderError) as missing_argument:
        asyncio.run(tool.run({"action": "focus_window", "text": "  "}))
    assert missing_argument.value.code == "tool_arguments"


def test_desktop_screen_preview_is_only_in_tool_sse_and_omitted_from_persistence(tmp_path, monkeypatch):
    cfg = _base_settings(tmp_path)
    hub = DesktopHub(path=tmp_path / "desktop-nodes.json")
    hub.active["demo"] = SimpleNamespace(public=lambda: {"node_id": "demo", "online": True}, close=lambda: None)  # type: ignore[assignment]
    captured_at = "2026-11-24T00:00:00Z"
    image = "data:image/jpeg;base64," + base64.b64encode(b"annotated-frame").decode()
    monkeypatch.setattr(hub, "inspect_screen", AsyncMock(return_value={
        "node_id": "demo", "som_annotated": True, "captured_at": captured_at,
        "ui_elements": [{"index": 0, "name": "Draft"}],
    }))
    monkeypatch.setattr(hub, "latest_vision_frame", Mock(return_value={
        "data_url": image, "som_annotated": True, "captured_at": captured_at,
    }))
    scripted = _ScriptedLLM([
        [Completion("", None, "tool_calls", tool_calls=[{
            "id": "screenshot", "type": "function",
            "function": {"name": "desktop_inspect_screen", "arguments": "{}"},
        }])],
        ["已看到 Draft。", Completion("已看到 Draft。", None, "stop")],
    ])
    app = create_app(cfg, provider=scripted, desktop_hub=hub, settings_store=SettingsStore(tmp_path / ".env"))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        selection = client.put("/api/assistant/selection", headers=HEADERS,
                               json={"selected_tool_ids": ["desktop_control"]})
        assert selection.status_code == 200
        service = app.state.service
        real_context = service.tool_context
        contexts = []

        def capture_context(*args, **kwargs):
            context = real_context(*args, **kwargs)
            contexts.append(context)
            return context

        monkeypatch.setattr(service, "tool_context", capture_context)
        response = client.post("/chat/stream", json={"message": "看看电脑屏幕"})
        assert response.status_code == 200
        previews = []
        sid = None
        for block in response.text.strip().split("\n\n"):
            event, raw = block.split("\ndata: ", 1)
            data = json.loads(raw)
            if event == "event: session":
                sid = data["session_id"]
            if "preview_image_url" in data:
                previews.append((event, data["phase"], data["preview_image_url"]))
        assert previews == [("event: tool", "end", image)]
        assert sid
        context = contexts[0]
        history = service.history_store.get(UUID(sid))
        assert history is not None and history.history_persisted
        assert history.messages[-1].tool_calls[0]["tool_name"] == "desktop_inspect_screen"
        async def await_audits():
            await asyncio.gather(*service.audit_tasks)

        client.portal.call(await_audits)
        entries = app.state.audit.list_tools(tool_name="desktop_inspect_screen")["items"]
        assert entries
        audit = app.state.audit.detail(entries[0]["id"], "tool_call")
        for record in (context.summaries(), context.outputs, history.model_dump_json(), audit):
            serialized = json.dumps(record, ensure_ascii=False)
            assert image not in serialized and "preview_image_url" not in serialized

        hub.latest_vision_frame.return_value["data_url"] = "data:image/jpeg;base64," + "A" * (350 * 1024)
        oversized = service.tool_context(UUID(sid), uuid4(), "text", "看看电脑屏幕")
        events = []
        oversized.on_progress = events.append
        client.portal.call(oversized.execute, "desktop_inspect_screen", "{}", "oversized")
        assert [event["phase"] for event in events] == ["start", "end"]
        assert all("preview_image_url" not in event for event in events)


def test_ack_routes_use_existing_auth_and_persist_setting(tmp_path, monkeypatch):
    cfg = _base_settings(tmp_path).model_copy(update={
        "rt_voice": "test-voice", "rt_api_key": SecretStr("fixture-bailian-key"),
    })
    cache_dir = tmp_path / "ack"
    monkeypatch.setattr(ack_cache, "_CACHE_DIR", cache_dir)
    store = SettingsStore(tmp_path / ".env")

    async def synthesize(settings, phrases):
        ack_cache._save_cache(cache_dir, settings.rt_voice, settings.rt_model, phrases, [b"\x01\x00"])
        return ack_cache.ack_cache_status(settings.rt_voice)

    generate = AsyncMock(side_effect=synthesize)
    monkeypatch.setattr("backend.app.main.synthesize_ack_phrases", generate)
    app = create_app(cfg, settings_store=store, provider=_ScriptedLLM([]))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        path = "/api/voice/ack"
        assert client.get(path).json() == {"voice": "test-voice", "count": 0, "phrases": []}
        assert client.post(path + "/generate", json={"phrases": ["等一下"]}).status_code == 403
        assert client.post(path + "/generate", headers=HEADERS, json={"phrases": ["a"] * 6}).status_code == 422
        generate.assert_not_awaited()
        result = client.post(path + "/generate", headers=HEADERS, json={"phrases": ["等一下"]})
        assert result.status_code == 200 and result.json()["count"] == 1
        assert client.get(path).json()["phrases"] == ["等一下"]
        settings = client.get("/api/settings").json()
        assert settings["rt_ack_enabled"] is True and settings["rt_ack_cached_count"] == 1
        assert settings["rt_ack_cached_voice"] == "test-voice"
        saved = client.put("/api/settings/connections", headers=HEADERS, json={"rt_ack_enabled": False})
        assert saved.status_code == 200 and client.get("/api/settings").json()["rt_ack_enabled"] is False
        assert dotenv_values(store.path)["AI_RT_ACK_ENABLED"] == "False"
    with TestClient(app, base_url="http://127.0.0.1", client=("192.0.2.4", 50000)) as remote:
        assert remote.get("/api/voice/ack").status_code == 403
        assert remote.post("/api/voice/ack/generate", headers=HEADERS).status_code == 403
    assert generate.await_count == 1


def test_desktop_model_test_endpoint_and_bailian_vision_models(tmp_path):
    from backend.app.desktop import build_desktop_planner_config, supports_native_vision
    from backend.app.llm import Completion

    for model_name in ("qwen3.8-max-0902", "qwen4-max", "qwen3.8-omni-flash", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"):
        assert supports_native_vision(model_name)
        cfg = _base_settings(tmp_path).model_copy(update={
            "voice_mode": "realtime", "rt_provider": "bailian",
            "rt_api_key": SecretStr("bailian-k"), "desktop_planner_model": model_name,
        })
        resolved = build_desktop_planner_config(cfg)
        assert resolved is not None and resolved.model == model_name and resolved.provider == "bailian"

    unconfigured = _base_settings(tmp_path).model_copy(update={
        "voice_mode": "realtime", "rt_provider": "bailian", "rt_api_key": SecretStr(""),
        "api_key": SecretStr(""), "model": "",
    })
    app_unconfigured = create_app(unconfigured, settings_store=SettingsStore(tmp_path / "empty.env"))
    with TestClient(app_unconfigured, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        fail_resp = client.post("/api/settings/desktop-model/test", headers=HEADERS, json={"desktop_planner_model": "qwen3.8-max-0902"})
        assert fail_resp.status_code == 422

    captured = {}

    class FakeAdapter:
        async def complete(self, messages):
            return Completion(reply="OK", usage=None, finish_reason="stop")

        async def close(self):
            captured["closed"] = True

    def factory(cfg):
        captured["model"] = cfg.model
        captured["provider"] = cfg.provider
        return FakeAdapter()

    configured = _base_settings(tmp_path).model_copy(update={
        "voice_mode": "realtime", "rt_provider": "bailian", "rt_api_key": SecretStr("bailian-k"),
    })
    app = create_app(configured, settings_store=SettingsStore(tmp_path / ".env"), provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        resp = client.post("/api/settings/desktop-model/test", headers=HEADERS, json={"desktop_planner_model": "qwen3.8-max-0902"})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["model"] == "qwen3.8-max-0902"
        assert data["native_vision"] is True
        assert data["reply"] == "OK"
    assert captured == {"model": "qwen3.8-max-0902", "provider": "bailian", "closed": True}


def test_capture_after_updates_state_and_populates_direct_vision(tmp_path, monkeypatch):
    from backend.app.desktop import DesktopNodeConnection
    from backend.app.desktop_tools import DesktopOpenTool

    sleeps: list[float] = []
    monkeypatch.setattr("desktop_node.client.time.sleep", sleeps.append)
    monkeypatch.setattr(
        "desktop_node.client.annotate_screenshot_som",
        lambda raw, elems, **kw: (b"SOMJPEG-" + raw, True),
    )

    shot_calls: list[dict] = []

    class _AfterAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 1440, "height": 900}

        def active_window(self):
            return {"app": "Feishu", "title": "Chat"}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            shot_calls.append({"max_width": max_width, "max_height": max_height, "quality": quality})
            return {
                "image_base64": base64.b64encode(b"RAW-AFTER").decode("ascii"),
                "mime_type": "image/jpeg",
                "image_width": 1280,
                "image_height": 800,
                "screen_width": 1440,
                "screen_height": 900,
                "active_window": {"app": "Feishu", "title": "Chat"},
                "focused_element": {"role": "AXTextField", "name": "Search", "value": "hi"},
                "ui_elements": [
                    {"role": "AXButton", "name": "Send", "x": 500, "y": 600, "width": 80, "height": 32},
                ],
            }

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True, "opened": target}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0, submit=False, wait_seconds=1.5):
            return {"ok": True, "action": action, "active_window": {"app": "Old", "title": "Old"}}

    adapter = _AfterAdapter()
    plain_shot = execute_rpc(adapter, "screenshot", {})
    assert shot_calls[-1] == {"max_width": 1024, "max_height": 640, "quality": 65}
    assert plain_shot["som_annotated"] is True

    click_res = execute_rpc(adapter, "gui_action", {"action": "click", "x": 10, "y": 20})
    assert sleeps[-1] == 0.45
    assert shot_calls[-1] == {"max_width": 1024, "max_height": 640, "quality": 65}
    assert click_res["after_screenshot"]["som_annotated"] is True

    sleeps.clear()
    wait_res = execute_rpc(adapter, "gui_action", {"action": "wait", "wait_seconds": 0.2})
    assert sleeps == []
    assert "after_screenshot" in wait_res

    sleeps.clear()
    open_res = execute_rpc(adapter, "open", {"target": "Feishu"})
    assert sleeps == [1.0]
    assert open_res["after_screenshot"]["som_annotated"] is True

    sleeps.clear()
    no_cap = execute_rpc(adapter, "open", {"target": "Feishu", "capture_after": False})
    assert sleeps == []
    assert "after_screenshot" not in no_cap

    # End-to-end backend tool ingestion: updates conn state, populates trace["vision_image"], strips base64.
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-after", name="Mac",  # type: ignore[arg-type]
        os_name="macos", screen={"width": 1440, "height": 900},
    )

    async def _fake_rpc(action, params=None, timeout=15.0):
        assert params and params.get("capture_after") is True
        if action == "gui_action":
            return execute_rpc(adapter, "gui_action", params)
        if action == "open":
            return execute_rpc(adapter, "open", params)
        raise AssertionError(f"unexpected rpc {action}")

    monkeypatch.setattr(conn, "rpc", _fake_rpc)
    hub.active["mac-after"] = conn

    async def _verify_tools():
        from backend.app.desktop import _ingest_screenshot_payload
        seed_obs = _ingest_screenshot_payload(conn, plain_shot)
        gui_trace: dict = {"direct_vision": True}
        gui_out = await DesktopGuiActionTool(hub).run(
            {
                "action": "click",
                "x": 100,
                "y": 100,
                "coord_space": "screen",
                "observation_id": seed_obs["observation_id"],
            },
            trace=gui_trace,
        )
        assert conn.last_screenshot is not None and conn.last_screenshot["bytes"] == b"RAW-AFTER"
        assert len(conn.last_ui_elements) == 1 and conn.last_ui_elements[0]["name"] == "Send"
        assert conn.last_som_screenshot is not None
        assert gui_trace.get("vision_image") == conn.last_som_screenshot
        assert base64.b64encode(b"SOMJPEG-RAW-AFTER").decode("ascii") in gui_trace["vision_image"]["data_url"]
        assert gui_out["active_window"] == {"app": "Feishu", "title": "Chat"}
        assert gui_out["focused_element"]["name"] == "Search"
        assert gui_out["ui_elements"][0]["name"] == "Send"
        assert "x" not in gui_out["ui_elements"][0]
        assert conn.last_ui_elements[0]["x"] == 500
        serialized_gui = json.dumps(gui_out, ensure_ascii=False)
        assert "after_screenshot" not in gui_out
        assert gui_out.get("after_screenshot_captured") is True
        assert "verified_on_screen" not in gui_out
        assert "image_base64" not in serialized_gui
        assert "som_image_base64" not in serialized_gui

        # When direct_vision is False, still ingests & strips base64, without setting trace["vision_image"].
        plain_trace: dict = {"direct_vision": False}
        open_out = await DesktopOpenTool(hub).run({"target": "Feishu"}, trace=plain_trace)
        assert "vision_image" not in plain_trace
        assert open_out["active_window"] == {"app": "Feishu", "title": "Chat"}
        assert open_out["ui_elements"][0]["name"] == "Send"
        assert "after_screenshot" not in open_out
        assert "image_base64" not in json.dumps(open_out, ensure_ascii=False)

        open_vision_trace: dict = {"direct_vision": True}
        await DesktopOpenTool(hub).run({"target": "Feishu"}, trace=open_vision_trace)
        assert open_vision_trace.get("vision_image") == conn.last_som_screenshot

    asyncio.run(_verify_tools())


def test_spoken_confirm_deny_desktop_verbs_and_offline_fastfail(tmp_path):
    from backend.app.text_tool_selection import DESKTOP_INTENT_RE
    from backend.app.tool_gateway import SideEffectConfirmationStore

    # 1. Spoken desktop action verbs matched
    for phrase in ("往下滑一点", "帮我切换窗口", "输入测试文字", "关掉窗口"):
        assert DESKTOP_INTENT_RE.search(phrase), phrase

    # 2. Spoken confirm/deny with optional wake prefix + confirmed_action carries arguments
    store = SideEffectConfirmationStore()
    sid = uuid4()
    t1, t2, t3, t4 = uuid4(), uuid4(), uuid4(), uuid4()
    assert store.authorize(sid, t1, "desktop_open", {"target": "Calculator", "kind": "app"}) == "ask"
    store.begin_turn(sid, t2, "小塔菲，打开吧！")
    confirmed = store.confirmed_action(sid, t2)
    assert confirmed is not None
    assert confirmed["tool_name"] == "desktop_open"
    assert confirmed["arguments"] == {"target": "Calculator", "kind": "app"}
    assert store.has_desktop_lease(sid) is True

    assert store.authorize(sid, t3, "desktop_run_command", {"command": "ls"}) == "ask"
    store.begin_turn(sid, t4, "别开了")
    assert store.denied_action(sid, t4) == {"tool_name": "desktop_run_command"}

    sid2, t5, t6, t7, t8 = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    assert store.authorize(sid2, t5, "desktop_open", {"target": "Calculator"}) == "ask"
    store.begin_turn(sid2, t6, "需要。")
    confirmed2 = store.confirmed_action(sid2, t6)
    assert confirmed2 is not None and confirmed2["tool_name"] == "desktop_open"
    assert store.authorize(sid2, t7, "desktop_run_command", {"command": "ls"}) == "ask"
    store.begin_turn(sid2, t8, "不需要")
    assert store.denied_action(sid2, t8) == {"tool_name": "desktop_run_command"}

    # 3. Offline desktop 0-token fast-fail
    cfg = _base_settings(tmp_path)
    hub = DesktopHub(path=tmp_path / "desktop-nodes.json")
    llm = _ScriptedLLM([])  # Must never be called when 0 desktop nodes are online
    app = create_app(cfg, provider=llm, desktop_hub=hub, settings_store=SettingsStore(tmp_path / ".env"))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        sel = client.put("/api/assistant/selection", json={"selected_tool_ids": ["desktop_control"]}, headers=HEADERS)
        assert sel.status_code == 200
        res = client.post("/chat", json={"message": "帮我打开计算器"})
        assert res.status_code == 200
        payload = res.json()
        assert "没有在线的电脑节点" in payload["reply"]
        assert payload["usage"] is None


def test_same_turn_duplicate_desktop_open_is_idempotent(tmp_path):
    from backend.app.desktop_tools import build_desktop_tools
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tool_gateway import ToolGateway
    from backend.app.tools import ToolRegistry

    hub = DesktopHub(path=tmp_path / "desktop-nodes.json")
    open_calls = []

    class _FakeNode:
        node_id = "mac-dup"
        name = "Mac"
        os_name = "macos"
        screen = {"width": 1280, "height": 800}

        async def rpc(self, action, params=None, timeout=25.0):
            open_calls.append((action, params))
            return {"ok": True, "opened": params["target"]}

    hub.active["mac-dup"] = _FakeNode()  # type: ignore[assignment]
    gateway = ToolGateway()
    sid, t1, t2 = uuid4(), uuid4(), uuid4()
    assert gateway.confirmations.authorize(sid, t1, "desktop_open", {"target": "https://www.google.com"}) == "ask"
    gateway.confirmations.begin_turn(sid, t2, "打开吧")
    ctx = TurnTools(ToolRegistry(build_desktop_tools(hub)), None, [], sid, t2, "text", "打开吧", tool_gateway=gateway)

    async def _run():
        first = await ctx.execute("desktop_open", '{"target": "https://www.google.com"}', "c1")
        second = await ctx.execute("desktop_open", '{"target": " https://www.google.com "}', "c2")
        assert first["opened"] == "https://www.google.com"
        assert second == {"ok": True, "already_opened": True, "target": " https://www.google.com "}
        assert len(open_calls) == 1

    asyncio.run(_run())


def test_confirmation_shortcircuit_drops_pretool_promise_text():
    from backend.app.llm import Completion
    from backend.app.tool_dialogue import ToolConversation, TurnTools
    from backend.app.tool_gateway import ToolGateway
    from backend.app.tools import ToolRegistry, ToolSpec

    class _DummyWriteTool:
        spec = ToolSpec("desktop_open", "open", {"type": "object", "properties": {"target": {"type": "string"}}}, permission="write")
        async def run(self, arguments, *, trace=None):
            return {"ok": True}

    class _PromiseProvider:
        async def complete_stream(self, messages, tools=None):
            yield "好嘞，塔菲这就给你打开喵！"
            yield Completion(
                "好嘞，塔菲这就给你打开喵！",
                None,
                "tool_calls",
                tool_calls=[{"id": "c1", "type": "function", "function": {"name": "desktop_open", "arguments": '{"target":"Calculator"}'}}],
            )

    ctx = TurnTools(ToolRegistry([_DummyWriteTool()]), None, [], uuid4(), uuid4(), "voice", "打开计算器", tool_gateway=ToolGateway())
    conv = ToolConversation(_PromiseProvider(), ctx)
    res = asyncio.run(conv.complete([{"role": "system", "content": "sys"}, {"role": "user", "content": "打开计算器"}]))
    assert res.reply == "需要你确认一下：要我帮你打开 Calculator 吗？"


def test_desktop_control_modes_and_idle_timeout(tmp_path):
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
    from backend.app.tools import ToolRegistry, ToolSpec

    sent: list[dict] = []

    class _FakeWS:
        async def send_json(self, payload):
            sent.append(payload)

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    conn = DesktopNodeConnection(
        ws=_FakeWS(), hub=hub, node_id="mac-test", name="Mac", os_name="macos",
        control_mode="confirm", idle_timeout_seconds=600.0,
    )
    hub.active["mac-test"] = conn
    hub.default_node_id = "mac-test"

    assert hub.get_control_mode() == "confirm"
    # Simulate 10-minute idle timeout in confirm mode -> auto switches to off.
    assert conn.check_idle_timeout(now=conn.confirm_active_since + 601.0) is True
    assert hub.get_control_mode() == "off"

    # Switching modes pushes set_mode to node and off blocks RPC.
    res_auto = asyncio.run(hub.set_control_mode("auto"))
    assert res_auto["control_mode"] == "auto"
    assert sent[-1] == {"type": "set_mode", "mode": "auto"}

    res_off = asyncio.run(hub.set_control_mode("off"))
    assert res_off["control_mode"] == "off"
    assert {"type": "set_mode", "mode": "off"} in sent
    assert sent[-1] == {"type": "abort"}
    with pytest.raises(ProviderError) as off_err:
        asyncio.run(conn.rpc("screenshot"))
    assert off_err.value.code == "desktop_control_off"

    # ToolGateway enforces 3-tier mode semantics: auto skips prompt for GUI/open but ALWAYS prompts for run_command.
    class _StubTool:
        def __init__(self, name):
            self.spec = ToolSpec(name, name, {"type": "object", "properties": {}}, permission="write")
            self.calls = 0

        async def run(self, arguments, *, trace=None):
            self.calls += 1
            return {"ok": True}

    open_tool = _StubTool("desktop_open")
    cmd_tool = _StubTool("desktop_run_command")
    reg = ToolRegistry([open_tool, cmd_tool])
    gw = ToolGateway(desktop_mode_getter=hub.get_control_mode)
    sid, tid = uuid4(), uuid4()

    # off mode rejects desktop write tools immediately
    with pytest.raises(ProviderError) as gw_off:
        asyncio.run(gw.execute_conversational(reg, name="desktop_open", arguments={}, session_id=sid, turn_id=tid))
    assert gw_off.value.code == "desktop_control_off"

    # auto mode runs desktop_open without confirmation, but desktop_run_command still requires confirmation
    asyncio.run(hub.set_control_mode("auto"))
    out = asyncio.run(gw.execute_conversational(reg, name="desktop_open", arguments={}, session_id=sid, turn_id=tid))
    assert out == {"ok": True}
    assert open_tool.calls == 1
    with pytest.raises(SideEffectConfirmationRequired) as cmd_req:
        asyncio.run(gw.execute_conversational(reg, name="desktop_run_command", arguments={"command": "ls"}, session_id=sid, turn_id=tid))
    assert cmd_req.value.tool_name == "desktop_run_command"

    # API route /api/desktop/mode + /health + /ui/ static asset serving
    settings = Settings(_env_file=None, api_key="", model="")
    app = create_app(settings=settings, desktop_hub=hub)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        h = client.get("/health").json()
        assert h["desktop_control_mode"] == "auto"
        assert h["desktop_nodes"][0]["control_mode"] == "auto"

        sw = client.post("/api/desktop/mode", json={"mode": "confirm"}, headers={"x-local-settings": "1", "Origin": "http://localhost"})
        assert sw.status_code == 200
        assert sw.json()["control_mode"] == "confirm"

        css_ok = client.get("/ui/tokens/tokens.css")
        assert css_ok.status_code == 200
        assert "--ui-bg" in css_ok.text
        bad = client.get("/ui/../main.py")
        assert bad.status_code == 404


def test_sensitive_guardrail_not_bypassed_by_lease_and_pause_off_no_deadlock(tmp_path):
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.llm import ProviderError
    from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
    from backend.app.tools import ToolRegistry, ToolSpec

    hub = DesktopHub(path=tmp_path / "desktop-guardrail.json")

    class _FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, data):
            self.sent.append(data)

    ws = _FakeWS()
    conn = DesktopNodeConnection(ws=ws, hub=hub, node_id="mac-g1", name="Mac", os_name="macos", control_mode="confirm")
    hub.active[conn.node_id] = conn
    hub.default_node_id = conn.node_id

    class _StubTool:
        def __init__(self, name):
            self.spec = ToolSpec(name, name, {"type": "object", "properties": {}, "additionalProperties": True}, permission="write")
            self.calls = 0

        async def run(self, arguments, *, trace=None):
            self.calls += 1
            return {"ok": True}

    open_tool = _StubTool("desktop_open")
    gui_tool = _StubTool("desktop_gui_action")
    reg = ToolRegistry([open_tool, gui_tool])
    gw = ToolGateway(
        desktop_mode_getter=hub.get_control_mode,
        sensitive_guardrail_checker=hub.check_sensitive_guardrail,
    )
    sid, t1, t2, t3 = uuid4(), uuid4(), uuid4(), uuid4()

    # 1. Confirm a normal app (Safari) -> grants 10-minute lease
    with pytest.raises(SideEffectConfirmationRequired):
        asyncio.run(gw.execute_conversational(reg, name="desktop_open", arguments={"target": "Safari"}, session_id=sid, turn_id=t1))
    gw.confirmations.begin_turn(sid, t2, "好的")
    asyncio.run(gw.execute_conversational(reg, name="desktop_open", arguments={"target": "Safari"}, session_id=sid, turn_id=t2))
    assert gw.confirmations.has_desktop_lease(sid) is True

    # 2. Sensitive app (WeChat / focus_window text="微信") MUST NOT be bypassed by the active lease!
    with pytest.raises(SideEffectConfirmationRequired) as sens_open:
        asyncio.run(gw.execute_conversational(reg, name="desktop_open", arguments={"target": "WeChat"}, session_id=sid, turn_id=t2))
    assert "高敏应用护栏" in sens_open.value.summary

    with pytest.raises(SideEffectConfirmationRequired) as sens_focus:
        asyncio.run(gw.execute_conversational(
            reg, name="desktop_gui_action", arguments={"action": "focus_window", "text": "微信"}, session_id=sid, turn_id=t3
        ))
    assert "高敏应用护栏" in sens_focus.value.summary

    # 3. Switching control_mode -> off while paused must immediately wake wait_if_paused (no deadlock)
    async def _check_pause_off_and_abort():
        conn.set_control_mode("confirm")
        conn.set_paused(True)
        waiter = asyncio.create_task(conn.wait_if_paused())
        await asyncio.sleep(0.01)
        assert not waiter.done()
        await hub.set_control_mode("off")
        with pytest.raises(ProviderError) as off_err:
            await asyncio.wait_for(waiter, timeout=1.0)
        assert off_err.value.code == "desktop_control_off"
        assert conn.paused is False

        # abort_all while paused must raise desktop_aborted instead of proceeding
        conn.set_control_mode("confirm")
        conn.set_paused(True)
        waiter2 = asyncio.create_task(conn.wait_if_paused())
        await asyncio.sleep(0.01)
        await hub.abort_all()
        with pytest.raises(ProviderError) as abort_err:
            await asyncio.wait_for(waiter2, timeout=1.0)
        assert abort_err.value.code == "desktop_aborted"

    asyncio.run(_check_pause_off_and_abort())


def test_desktop_steer_lease_new_and_undeclared_require_reconfirmation(tmp_path):
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.desktop_tools import DESKTOP_TASK_SCOPE_NAME, build_desktop_tools
    from backend.app.llm import Completion
    from backend.app.tool_dialogue import ToolConversation, TurnTools
    from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
    from backend.app.tools import ToolRegistry

    hub = DesktopHub(path=tmp_path / "desktop-steer-lease.json")
    open_calls: list[dict] = []

    class _FakeWS:
        async def send_json(self, _data):
            return None

    conn = DesktopNodeConnection(
        ws=_FakeWS(), hub=hub, node_id="mac-steer-unit", name="Mac", os_name="macos",  # type: ignore[arg-type]
        control_mode="confirm",
    )
    conn.active_window_info = lambda: {"app": "Notes", "title": "Draft"}

    async def _fake_rpc(action, params=None, timeout=15.0):
        if action == "open":
            open_calls.append(dict(params or {}))
            return {"ok": True, "opened": (params or {}).get("target")}
        return {"ok": True}

    conn.rpc = _fake_rpc  # type: ignore[method-assign]
    hub.active[conn.node_id] = conn
    hub.default_node_id = conn.node_id

    gw = ToolGateway(
        desktop_mode_getter=hub.get_control_mode,
        sensitive_guardrail_checker=hub.check_sensitive_guardrail,
    )
    reg = ToolRegistry(build_desktop_tools(hub))
    sid = uuid4()

    # 1. Normal non-steer turn never exposes desktop_task_scope.
    ctx_normal = TurnTools(reg, None, [], sid, uuid4(), "voice", "打开备忘录", tool_gateway=gw)
    assert DESKTOP_TASK_SCOPE_NAME not in {d["name"] for d in ctx_normal.definitions()}

    # 2. Grant both a normal 10-min lease (Notes) and a WeChat sensitive lease, then suspend general lease.
    t1, t2 = uuid4(), uuid4()
    assert gw.confirmations.authorize(sid, t1, "desktop_open", {"target": "Notes"}) == "ask"
    p_notes = gw.confirmations.latest_for_turn(sid, t1)
    assert p_notes is not None
    gw.confirmations.decide(p_notes["approval_id"], "approve_desktop_lease", session_id=sid)
    gw.confirmations.begin_turn(sid, t1, "确认")

    assert gw.confirmations.authorize(sid, t2, "desktop_open", {"target": "WeChat"}, sensitive_tag="wechat") == "ask"
    p_wx = gw.confirmations.latest_for_turn(sid, t2)
    assert p_wx is not None
    gw.confirmations.decide(p_wx["approval_id"], "approve_desktop_lease", session_id=sid)
    gw.confirmations.begin_turn(sid, t2, "确认")

    gw.confirmations.suspend_general_lease(sid)
    assert gw.confirmations.has_desktop_lease(sid) is False
    assert gw.confirmations.has_suspended_steer_lease(sid) is True

    # Switching to another sensitive family (Alipay -> payment) still requires confirmation while suspended.
    with pytest.raises(SideEffectConfirmationRequired) as alipay_req:
        asyncio.run(gw.execute_conversational(
            reg, name="desktop_open", arguments={"target": "Alipay"}, session_id=sid, turn_id=uuid4(),
        ))
    assert "高敏应用护栏" in alipay_req.value.summary

    # 3. Undeclared steer turn: planner skips desktop_task_scope -> desktop_open MUST ask for confirmation.
    class _UndeclaredSteerPlanner:
        async def complete_stream(self, messages, tools=None):
            yield Completion(
                None, None, "tool_calls",
                tool_calls=[{"id": "u1", "type": "function", "function": {
                    "name": "desktop_open", "arguments": '{"target": "Calculator"}',
                }}],
            )

    ctx_undeclared = TurnTools(reg, None, [], sid, uuid4(), "voice", "算了，打开计算器", tool_gateway=gw)
    ctx_undeclared.enable_desktop_steer(goal="打开备忘录", steer_prompt="【原任务】打开备忘录\n【用户中途补充】算了，打开计算器")
    assert DESKTOP_TASK_SCOPE_NAME in {d["name"] for d in ctx_undeclared.definitions()}
    res_undeclared = asyncio.run(ToolConversation(_UndeclaredSteerPlanner(), ctx_undeclared).complete([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": ctx_undeclared.steer_prompt},
    ]))
    assert res_undeclared.reply == "需要你确认一下：要我帮你打开 Calculator 吗？"
    assert ctx_undeclared.pending_approval is not None
    assert gw.confirmations.has_desktop_lease(sid) is False
    assert open_calls == []

    # 4. Declared "new" steer turn: desktop_task_scope("new") + desktop_open("WeChat") in same batch
    #    must discard steer lease, clear sensitive_leases, and immediately short-circuit for WeChat confirmation.
    class _NewTaskSteerPlanner:
        async def complete_stream(self, messages, tools=None):
            yield Completion(
                None, None, "tool_calls",
                tool_calls=[
                    {"id": "n1", "type": "function", "function": {
                        "name": "desktop_task_scope", "arguments": '{"relation": "new"}',
                    }},
                    {"id": "n2", "type": "function", "function": {
                        "name": "desktop_open", "arguments": '{"target": "WeChat"}',
                    }},
                ],
            )

    ctx_new = TurnTools(reg, None, [], sid, uuid4(), "voice", "算了，重开微信", tool_gateway=gw)
    ctx_new.enable_desktop_steer(goal="打开备忘录", steer_prompt="【原任务】打开备忘录\n【用户中途补充】算了，重开微信")
    res_new = asyncio.run(ToolConversation(_NewTaskSteerPlanner(), ctx_new).complete([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": ctx_new.steer_prompt},
    ]))
    assert res_new.reply == "需要你确认一下：要我帮你打开 WeChat 吗？"
    assert ctx_new.steer_relation == "new"
    assert ctx_new.pending_approval is not None
    assert gw.confirmations.has_desktop_lease(sid) is False
    assert gw.confirmations.has_suspended_steer_lease(sid) is False
    assert gw.confirmations.authorize(sid, uuid4(), "desktop_open", {"target": "Calculator"}) == "ask"
    assert open_calls == []


def test_desktop_node_phase2b2_low_latency_paths(monkeypatch):
    from PIL import Image
    from desktop_node import platform_macos, platform_windows, ui_tree
    from desktop_node.client import _capture_som_screenshot

    # 1. macOS capture_screenshot uses Pillow in-memory resize with 0 sips calls,
    #    and _capture_som_screenshot consumes _pil_image cleanly without leaking it to JSON.
    mac = MacOSDesktopAdapter()
    monkeypatch.setattr(mac, "_has_screen_recording_access", lambda: True)
    monkeypatch.setattr(mac, "screen_size", lambda: {"width": 1440, "height": 900})
    monkeypatch.setattr(mac, "active_window", lambda: {"app": "Notes", "title": "Draft"})
    monkeypatch.setattr(mac, "ui_tree", lambda: {
        "focused": {"role": "AXTextArea", "name": "Body"},
        "elements": [{"index": 0, "role": "AXButton", "name": "Save", "x": 120, "y": 80, "width": 60, "height": 28}],
    })
    mac_cmds: list[list[str]] = []

    def _fake_mac_run(cmd, **kwargs):
        mac_cmds.append(list(cmd))
        if cmd[0] == "screencapture":
            Image.new("RGB", (2880, 1800), (240, 240, 240)).save(cmd[-1], format="JPEG", quality=85)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(f"Unexpected subprocess (sips must be avoided): {cmd}")

    monkeypatch.setattr(platform_macos.subprocess, "run", _fake_mac_run)
    som_shot = _capture_som_screenshot(mac, {"max_width": 1024, "max_height": 640, "quality": 65, "som": True})
    assert len(mac_cmds) == 1 and mac_cmds[0][0] == "screencapture"
    assert som_shot["image_width"] == 1024 and som_shot["image_height"] == 640
    assert som_shot["som_annotated"] is True
    assert "_pil_image" not in som_shot
    json.dumps(som_shot)  # must remain 100% JSON serializable

    # 2. execute_rpc("gui_action") skips redundant post_action_readback when capture_after=True,
    #    and falls back to post_action_readback if after_screenshot fails.
    readback_flags: list[bool] = []
    post_readbacks = 0

    class _ReadbackTrackingAdapter(DesktopAdapter):
        os_name = "macos"

        def __init__(self, fail_shot: bool = False):
            self.fail_shot = fail_shot

        def screen_size(self):
            return {"width": 1000, "height": 800}

        def active_window(self):
            return {"app": "Notes", "title": "Draft"}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            if self.fail_shot:
                raise DesktopRpcError("screen_capture_denied", "denied")
            return {"image_base64": "", "image_width": 1000, "image_height": 800}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def post_action_readback(self):
            nonlocal post_readbacks
            post_readbacks += 1
            return {"active_window": {"app": "Notes", "title": "Fallback"}, "focused_element": None}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0, submit=False, wait_seconds=1.5, _readback=True):
            readback_flags.append(_readback)
            return {"ok": True, "action": action}

    monkeypatch.setattr("desktop_node.client.time.sleep", lambda _s: None)
    ok_out = execute_rpc(_ReadbackTrackingAdapter(fail_shot=False), "gui_action", {"action": "click", "x": 10, "y": 20, "capture_after": True})
    assert readback_flags == [False] and post_readbacks == 0 and "after_screenshot" in ok_out
    fb_out = execute_rpc(_ReadbackTrackingAdapter(fail_shot=True), "gui_action", {"action": "click", "x": 10, "y": 20, "capture_after": True})
    assert readback_flags == [False, False] and post_readbacks == 1 and fb_out["active_window"]["title"] == "Fallback"

    # 3. Windows clipboard & screenshot prefer in-process Win32 ctypes / ImageGrab (0 powershell spawns).
    win = WindowsDesktopAdapter.__new__(WindowsDesktopAdapter)
    monkeypatch.setattr(win, "screen_size", lambda: {"width": 1920, "height": 1080})
    monkeypatch.setattr(win, "active_window", lambda: {"app": "WeChat", "title": "Chat"})
    monkeypatch.setattr(win, "ui_tree", lambda: {"focused": None, "elements": []})
    monkeypatch.setattr(platform_windows, "_win32_clipboard_get", lambda: "hello-win32")
    monkeypatch.setattr(platform_windows, "_win32_clipboard_set", lambda text: text == "new-text")
    monkeypatch.setattr(
        platform_windows,
        "_capture_pil_imagegrab",
        lambda max_w, max_h, q: (b"\xff\xd8FAKE", 1024, 576, Image.new("RGB", (1024, 576), (255, 255, 255))),
    )
    monkeypatch.setattr(
        platform_windows.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("PowerShell must not run on fast path")),
    )
    assert win.clipboard_get() == {"text": "hello-win32", "truncated": "false"}
    assert win.clipboard_set("new-text") == {"ok": True, "length": 8}
    win_shot = _capture_som_screenshot(win, {"max_width": 1024, "max_height": 640, "quality": 65, "som": False})
    assert win_shot["image_width"] == 1024 and win_shot["image_height"] == 576 and "_pil_image" not in win_shot

    # 4. Persistent _WindowsUIWorker reuses one process across multiple queries and cleans up cleanly.
    spawned = 0

    class _FakePipeIn:
        def __init__(self, out_q):
            self.out_q = out_q
            self.closed = False

        def write(self, data):
            req = json.loads(data)
            if req.get("cmd") == "quit":
                self.out_q.put(None)
            else:
                self.out_q.put(json.dumps({
                    "app": "Notepad",
                    "focused": {"role": "ControlType.Edit", "name": "Editor"},
                    "elements": [] if req.get("focus_only") else [{"index": 0, "role": "ControlType.Button", "name": "OK", "x": 50, "y": 50}],
                }) + "\n")

        def flush(self):
            pass

        def close(self):
            self.closed = True

    class _FakeStdoutIter:
        def __init__(self, out_q):
            self.out_q = out_q

        def __iter__(self):
            while True:
                item = self.out_q.get()
                if item is None:
                    break
                yield item

    class _FakeProc:
        def __init__(self):
            import queue as _q
            self._q: _q.Queue[str | None] = _q.Queue()
            self.stdin = _FakePipeIn(self._q)
            self.stdout = _FakeStdoutIter(self._q)
            self._dead = False

        def poll(self):
            return 0 if self._dead else None

        def wait(self, timeout=None):
            self._dead = True
            return 0

        def kill(self):
            self._dead = True
            self._q.put(None)

    def _fake_popen(*args, **kwargs):
        nonlocal spawned
        spawned += 1
        return _FakeProc()

    monkeypatch.setattr(ui_tree.subprocess, "Popen", _fake_popen)
    worker = ui_tree._WindowsUIWorker()
    try:
        r1 = worker.query(focus_only=True, max_elements=50, timeout=2.0)
        r2 = worker.query(focus_only=False, max_elements=50, timeout=2.0)
        assert spawned == 1
        assert r1 is not None and r1["app"] == "Notepad" and r1["elements"] == []
        assert r2 is not None and len(r2["elements"]) == 1 and r2["elements"][0]["name"] == "OK"
    finally:
        worker.close()


def test_freefall_v030_adopted_safety_redaction_and_coord_improvements(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image

    from backend.app.desktop import DesktopHub, DesktopNodeConnection, default_coord_space_for_model
    from backend.app.desktop_decider import has_floor_risk, has_hard_deny
    from desktop_node.som import redact_password_fields

    # 1. Password field local blackout
    img = Image.new("RGB", (200, 100), color=(240, 240, 240))
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    redacted_bytes, count, redacted_img = redact_password_fields(
        buf.getvalue(),
        [{"x": 100, "y": 50, "width": 80, "height": 24}],
        image_width=200,
        image_height=100,
        screen_width=200,
        screen_height=100,
        pil_image=img,
    )
    assert count == 1 and redacted_bytes and redacted_img is not None
    with Image.open(BytesIO(redacted_bytes)) as check_img:
        r, g, b = check_img.getpixel((100, 50))
        assert r < 15 and g < 15 and b < 15
        or_, og, ob = check_img.getpixel((10, 10))
        assert or_ > 200 and og > 200 and ob > 200

    # 2. Hard deny & expanded floor rules
    assert has_hard_deny("desktop_gui_action", {"action": "hotkey", "keys": ["ctrl", "cmd", "q"]})
    assert has_hard_deny("desktop_gui_action", {"action": "hotkey", "keys": ["win", "l"]})
    assert has_hard_deny("desktop_gui_action", {"action": "type_text", "text": "a" * 1001})
    assert has_floor_risk("desktop_gui_action", {"action": "hotkey", "keys": ["cmd", "w"]})
    assert has_floor_risk("desktop_gui_action", {"action": "hotkey", "keys": ["ctrl", "w"]})
    assert has_floor_risk(
        "desktop_gui_action",
        {"action": "hotkey", "keys": ["return"]},
        focused_element={"role": "AXTextField", "name": "输入消息"},
    )
    assert has_floor_risk(
        "desktop_gui_action",
        {"action": "hotkey", "keys": ["enter"]},
        active_window={"app": "WeChat", "title": "微信"},
    )
    assert has_floor_risk(
        "desktop_gui_action",
        {"action": "type_text", "text": "secret"},
        focused_element={"role": "AXSecureTextField", "is_password": True},
    )

    # 3. Default norm1000 coordinate space for Qwen3.5 / Qwen3-VL / Holo3
    assert default_coord_space_for_model("qwen3.5-plus") == "norm1000"
    assert default_coord_space_for_model("qwen3-vl-plus") == "norm1000"
    assert default_coord_space_for_model("qwen3.8-max-0902") == "norm1000"
    assert default_coord_space_for_model("holo3-7b") == "norm1000"
    assert default_coord_space_for_model("gpt-4o") == "image"

    # 4. No-change detection, repeat streak warning, and automatic norm1000 mapping
    cfg = _base_settings(tmp_path).model_copy(update={"desktop_vision_model": "qwen3.5-plus"})
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", settings_getter=lambda: cfg)
    same_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    rpc_payloads: list[dict] = []

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-nc", name="Mac",  # type: ignore[arg-type]
        os_name="macos", screen={"width": 1000, "height": 500},
    )

    async def _fake_rpc(action, params=None, timeout=15.0):
        rpc_payloads.append(dict(params or {}))
        return {
            "ok": True,
            "action": "click",
            "after_screenshot": {
                "image_base64": same_b64,
                "mime_type": "image/jpeg",
                "image_width": 200,
                "image_height": 100,
                "screen_width": 1000,
                "screen_height": 500,
                "active_window": {"app": "Safari", "title": "Home"},
                "focused_element": {"role": "AXButton", "name": "Go"},
                "ui_elements": [],
                "password_fields_redacted": 1,
            },
        }

    monkeypatch.setattr(conn, "rpc", _fake_rpc)
    hub.active["mac-nc"] = conn
    hub.default_node_id = "mac-nc"

    async def _run_clicks():
        from backend.app.desktop import _ingest_screenshot_payload
        tool = DesktopGuiActionTool(hub)
        seed_obs = _ingest_screenshot_payload(conn, {
            "observation_id": "obs_nc_seed",
            "image_base64": same_b64,
            "mime_type": "image/jpeg",
            "image_width": 200,
            "image_height": 100,
            "screen_width": 1000,
            "screen_height": 500,
            "active_window": {"app": "Safari", "title": "Home"},
            "focused_element": {"role": "AXButton", "name": "Go"},
            "ui_elements": [],
        })
        r1 = await tool.run({"action": "click", "x": 500, "y": 500, "observation_id": seed_obs["observation_id"]})
        assert rpc_payloads[-1]["x"] == 500 and rpc_payloads[-1]["y"] == 250
        assert r1["password_fields_redacted"] == 1
        assert r1["screen_changed"] is False

        r2 = await tool.run({"action": "click", "x": 500, "y": 500, "observation_id": r1["observation_id"]})
        assert r2["screen_changed"] is False
        assert r2.get("repeat_no_change_warning") is True
        assert "连续 2 次" in r2["next_step_note"]

        r3 = await tool.run({"action": "click", "x": 500, "y": 500, "observation_id": r2["observation_id"]})
        assert r3["screen_changed"] is False
        assert r3.get("repeat_no_change_warning") is True
        assert "连续 3 次" in r3["next_step_note"]

    asyncio.run(_run_clicks())


def test_observation_bound_window_drift_and_mutating_timeout_uncertain_outcome(tmp_path):
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.llm import ProviderError
    from desktop_node.client import DesktopRpcError, execute_rpc
    from desktop_node.platform_base import DesktopAdapter

    # 1. Local pre-action window drift check rejects stale clicks when foreground app changes.
    class _DriftAdapter(DesktopAdapter):
        os_name = "macos"

        def __init__(self, current_win: dict):
            self.current_win = current_win
            self.clicked = False

        def screen_size(self):
            return {"width": 1000, "height": 800}

        def active_window(self):
            return dict(self.current_win)

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1000, "image_height": 800}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            self.clicked = True
            return {"ok": True, "action": action}

    drifted = _DriftAdapter({"app": "WeChat", "title": "Alice"})
    with pytest.raises(DesktopRpcError) as exc_info:
        execute_rpc(
            drifted,
            "gui_action",
            {
                "action": "click",
                "x": 100,
                "y": 100,
                "capture_after": False,
                "expected_window": {"app": "Notes", "title": "Draft"},
            },
        )
    assert exc_info.value.code == "screen_changed"
    assert drifted.clicked is False

    # Same window with unread counter noise is allowed.
    same_app = _DriftAdapter({"app": "Notes", "title": "Draft (2)"})
    ok_res = execute_rpc(
        same_app,
        "gui_action",
        {
            "action": "click",
            "x": 100,
            "y": 100,
            "capture_after": False,
            "expected_window": {"app": "Notes", "title": "Draft"},
        },
    )
    assert ok_res["ok"] is True and same_app.clicked is True

    # 2. Mutating RPC timeout surfaces uncertain_outcome instead of generic timeout.
    hub = DesktopHub(tmp_path / "desktop_nodes.json")

    class _SlowWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(ws=_SlowWS(), hub=hub, node_id="n1", name="Mac", os_name="macos")  # type: ignore[arg-type]

    async def _check_timeout():
        with pytest.raises(ProviderError) as err_mut:
            await conn.rpc("gui_action", {"action": "click"}, timeout=0.01)
        assert err_mut.value.code == "uncertain_outcome"
        assert "禁止直接重发" in err_mut.value.message

        with pytest.raises(ProviderError) as err_ro:
            await conn.rpc("screenshot", {}, timeout=0.01)
        assert err_ro.value.code == "desktop_rpc_timeout"

    asyncio.run(_check_timeout())


def test_privacy_window_mask_and_som_exclusion():
    import base64
    from io import BytesIO
    from PIL import Image
    from desktop_node.client import _capture_som_screenshot
    from desktop_node.platform_base import DesktopAdapter
    from desktop_node.som import filter_elements_outside_rects, is_privacy_window

    assert is_privacy_window("1Password", "Vault") is True
    assert is_privacy_window("Chrome", "招商银行 网上银行") is True
    assert is_privacy_window("WeChat", "文件传输助手") is False
    assert is_privacy_window("Feishu", "项目群") is False

    kept = filter_elements_outside_rects(
        [
            {"index": 0, "name": "InsideMask", "x": 100, "y": 100},
            {"index": 1, "name": "OutsideMask", "x": 400, "y": 400},
        ],
        [{"x": 100, "y": 100, "width": 120, "height": 120}],
    )
    assert [e["index"] for e in kept] == [1]

    buf = BytesIO()
    Image.new("RGB", (500, 500), (240, 240, 240)).save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    class _PrivacyAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 500, "height": 500}

        def active_window(self):
            return {"app": "Notes", "title": "Work"}

        def visible_windows(self):
            return [
                {"app": "1Password", "title": "Passwords", "x": 100, "y": 100, "width": 160, "height": 160},
                {"app": "WeChat", "title": "Chat", "x": 400, "y": 400, "width": 160, "height": 160},
            ]

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {
                "image_base64": b64,
                "image_width": 500,
                "image_height": 500,
                "screen_width": 500,
                "screen_height": 500,
                "ui_elements": [
                    {"index": 0, "name": "Secret", "x": 100, "y": 100, "width": 60, "height": 24},
                    {"index": 1, "name": "Send", "x": 400, "y": 400, "width": 60, "height": 24},
                ],
            }

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            return {"ok": True}

    shot = _capture_som_screenshot(_PrivacyAdapter(), {"som": False})
    assert shot["privacy_windows_redacted"] == 1
    assert [e["index"] for e in shot["ui_elements"]] == [0]
    assert [e["name"] for e in shot["ui_elements"]] == ["Send"]
    img = Image.open(BytesIO(base64.b64decode(shot["image_base64"])))
    assert img.getpixel((100, 100))[0] < 20  # blacked out
    assert img.getpixel((400, 400))[0] > 200  # WeChat untouched


def test_desktop_bubble_protocol_and_approval_callback(tmp_path):
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from desktop_node.overlay import ScreenOverlayHUD

    hub = DesktopHub(tmp_path / "desktop_nodes.json")
    sent: list[dict] = []
    decisions: list[tuple[str, str]] = []
    hub.on_approval_decision = lambda aid, dec: decisions.append((aid, dec))

    class _RecWS:
        async def send_json(self, data):
            sent.append(data)

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(ws=_RecWS(), hub=hub, node_id="n-bub", name="Mac", os_name="macos")  # type: ignore[arg-type]
    hub.active["n-bub"] = conn

    async def _run():
        n1 = await hub.send_bubble(kind="confirm", text="确认执行 rm -rf?", approval_id="ap-1", ttl_ms=30000)
        assert n1 == 1 and sent[-1]["type"] == "bubble" and sent[-1]["approval_id"] == "ap-1"
        conn.handle_message({"type": "approval_decision", "approval_id": "ap-1", "decision": "approve"})
        assert decisions == [("ap-1", "approve")]
        n2 = await hub.clear_bubble(approval_id="ap-1")
        assert n2 == 1 and sent[-1] == {"type": "bubble_clear", "approval_id": "ap-1"}

    asyncio.run(_run())

    hud_events: list[dict] = []
    hud = ScreenOverlayHUD(enabled=True, emit=hud_events.append)
    hud.show_bubble(kind="confirm", text="需要确认", approval_id="ap-1", ttl_ms=10000)
    hud.clear_bubble("ap-1")
    assert hud_events[0]["op"] == "bubble" and hud_events[0]["kind"] == "confirm"
    assert hud_events[1] == {"event": "hud", "op": "bubble_clear", "approval_id": "ap-1"}


def test_v020_auth_gateway_and_one_shot_approval_closed_loop(tmp_path):
    """Section 4.1 (3): manual confirmed=True cannot bypass hard-deny; sequential tool_calls halt on
    confirmation_required (not_run); self-approval click blocked; concurrent double-click executes once;
    bubble approval executes cleanly while voice active without 409 session_busy; offline node never broadcasts."""
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.desktop_tools import build_desktop_tools
    from backend.app.tool_dialogue import ToolConversation, TurnTools
    from backend.app.tool_gateway import ToolGateway
    from desktop_node.client import DesktopRpcError, execute_rpc
    from desktop_node.platform_base import DesktopAdapter

    rpc_calls: list[tuple[str, dict]] = []
    sent_ws_other: list[dict] = []

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json", port=8003)

    class _DummyWS:
        def __init__(self, sink: list[dict] | None = None):
            self.sink = sink if sink is not None else []

        async def send_json(self, data):
            self.sink.append(data)

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-auth", name="My Mac",  # type: ignore[arg-type]
        os_name="macos", capabilities=["screenshot", "open", "gui", "shell"],
        screen={"width": 1440, "height": 900}, control_mode="confirm",
    )

    async def _fake_rpc(action, params=None, timeout=15.0):
        rpc_calls.append((action, dict(params or {})))
        await asyncio.sleep(0.02)
        return {"ok": True, "action": action, "opened": (params or {}).get("target")}

    conn.rpc = _fake_rpc  # type: ignore[method-assign]
    hub.active["mac-auth"] = conn
    hub.default_node_id = "mac-auth"

    # (3a) Manual /api/tools/{name}/call with confirmed=True CANNOT bypass hard-deny rules.
    app = create_app(
        _base_settings(tmp_path),
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda _c: _ScriptedLLM([]),
        desktop_hub=hub,
    )
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        sel = client.put("/api/assistant/selection", json={"selected_tool_ids": ["desktop_control"], "selected_kb_ids": []}, headers=HEADERS)
        assert sel.status_code == 200

        hard_hotkey = client.post(
            "/api/tools/desktop_gui_action/call",
            json={"arguments": {"action": "hotkey", "keys": ["ctrl", "alt", "delete"]}, "confirmed": True},
            headers=HEADERS,
        )
        assert hard_hotkey.status_code in (400, 403), hard_hotkey.text
        assert rpc_calls == []

        hard_secret_path = client.post(
            "/api/tools/desktop_read_file/call",
            json={"arguments": {"path": "~/.xiaoyuan/desktop_client.json"}, "confirmed": True},
            headers=HEADERS,
        )
        assert hard_secret_path.status_code in (400, 403), hard_secret_path.text
        assert rpc_calls == []

        # (3d & 3e) Concurrent double-click approval executes ONCE, and succeeds even while voice session is active!
        service = app.state.service
        sid = service.new_session()
        tid = uuid4()
        assert service.tool_gateway.confirmations.authorize(
            sid,
            tid,
            "desktop_open",
            {"target": "https://example.org", "node_id": "mac-auth"},
            canonical_node_id="mac-auth",
        ) == "ask"
        pending = service.tool_gateway.confirmations.latest_for_turn(sid, tid)
        assert pending is not None

        # Simulate active voice task holding the session busy lock.
        async def _check_concurrent_and_voice_busy():
            busy_gate = asyncio.Event()
            busy_task = asyncio.create_task(busy_gate.wait())
            sess_obj = service.sessions[sid]
            sess_obj.active_task = busy_task
            try:
                r1, r2 = await asyncio.gather(
                    service.execute_approved_action(pending["approval_id"], "approve", session_id=sid, source_node_id="mac-auth"),
                    service.execute_approved_action(pending["approval_id"], "approve", session_id=sid, source_node_id="mac-auth"),
                    return_exceptions=True,
                )
            finally:
                busy_gate.set()
                await busy_task
                sess_obj.active_task = None
            successes = [r for r in (r1, r2) if isinstance(r, dict) and r.get("execution_status") == "completed"]
            conflicts = [r for r in (r1, r2) if isinstance(r, ProviderError) and r.status == 409]
            assert len(successes) == 1, (r1, r2)
            assert len(conflicts) == 1, (r1, r2)
            assert len(rpc_calls) == 1
            assert rpc_calls[0][0] == "open"

        asyncio.run(_check_concurrent_and_voice_busy())

    # (3b) Sequential tool_calls in one turn: hitting confirmation_required immediately halts remaining write tools (not_run).
    gw = ToolGateway(desktop_mode_getter=hub.get_control_mode, sensitive_guardrail_checker=hub.check_sensitive_guardrail)
    registry = ToolRegistry(build_desktop_tools(hub))
    sid2, tid2 = uuid4(), uuid4()
    tt = TurnTools(registry, None, (), sid2, tid2, "text", tool_gateway=gw, question="帮我在电脑上打开Safari并复制")
    multi_llm = _ScriptedLLM([
        [Completion(
            reply="",
            usage=None,
            finish_reason="tool_calls",
            tool_calls=[
                {"id": "seq-1", "type": "function", "function": {"name": "desktop_open", "arguments": '{"target": "Safari"}'}},
                {"id": "seq-2", "type": "function", "function": {"name": "desktop_set_clipboard", "arguments": '{"text": "should-not-run"}'}},
            ],
        )],
    ])
    rpc_calls.clear()
    asyncio.run(ToolConversation(multi_llm, tt).complete([{"role": "user", "content": "帮我在电脑上打开Safari并复制"}]))
    assert rpc_calls == []
    assert len(tt.outputs) == 2
    assert tt.outputs["seq-1"]["error"] == "confirmation_required"
    assert tt.outputs["seq-2"]["execution_status"] == "not_run"

    # (3c) Self-approval block: clicking inside own confirmation bubble rect (+ safety margin) rejected with self_approval_blocked.
    class _BubbleHud:
        def confirmation_bubble_rect(self):
            return (400, 400, 700, 520)

    class _ClickSpyAdapter(DesktopAdapter):
        os_name = "macos"
        clicked = False

        def screen_size(self):
            return {"width": 1440, "height": 900}

        def active_window(self):
            return {"app": "Notes", "title": "Draft"}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1440, "image_height": 900}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            self.clicked = True
            return {"ok": True}

    spy = _ClickSpyAdapter()
    with pytest.raises(DesktopRpcError) as self_err:
        execute_rpc(spy, "gui_action", {"action": "click", "x": 450, "y": 450, "capture_after": False}, hud=_BubbleHud())  # type: ignore[arg-type]
    assert self_err.value.code == "self_approval_blocked"
    assert spy.clicked is False

    # (3f) Offline target node NEVER broadcasts bubble to other online nodes.
    other_conn = DesktopNodeConnection(
        ws=_DummyWS(sent_ws_other), hub=hub, node_id="other-online", name="Other", os_name="macos",  # type: ignore[arg-type]
    )
    hub.active["other-online"] = other_conn
    delivered = asyncio.run(hub.send_bubble(kind="reply", text="私密结果", node_id="offline-node"))
    assert delivered == 0
    assert sent_ws_other == []


def test_v020_immutable_observation_som_indexing_and_privacy_two_tier_blocking(tmp_path, monkeypatch):
    """Section 4.1 (4): post-privacy-filter SoM indices match click coords 100%; pending approval from
    old obs A rejected after new obs B; Tier 1 mask failure raises privacy_mask_failed (never raw);
    Tier 2 unavailable privacy guard refuses unless explicitly allowed."""
    from io import BytesIO
    from PIL import Image
    from backend.app.desktop import DesktopHub, DesktopNodeConnection, _ingest_screenshot_payload
    from desktop_node.client import DesktopRpcError, _capture_som_screenshot
    from desktop_node.platform_base import DesktopAdapter

    buf = BytesIO()
    Image.new("RGB", (600, 400), (230, 230, 230)).save(buf, format="JPEG", quality=90)
    raw_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    class _SomPrivacyAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 600, "height": 400}

        def active_window(self):
            return {"app": "Notes", "title": "Main"}

        def visible_windows(self):
            return [
                {"app": "1Password", "title": "Vault", "x": 0, "y": 0, "width": 120, "height": 120},
                {"app": "Notes", "title": "Main", "x": 120, "y": 0, "width": 480, "height": 400},
            ]

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {
                "image_base64": raw_b64,
                "mime_type": "image/jpeg",
                "image_width": 600,
                "image_height": 400,
                "screen_width": 600,
                "screen_height": 400,
                "active_window": {"app": "Notes", "title": "Main"},
                "ui_elements": [
                    {"index": 0, "role": "AXTextField", "name": "VaultSecret", "x": 50, "y": 50, "width": 60, "height": 20},
                    {"index": 1, "role": "AXButton", "name": "Cancel", "x": 200, "y": 300, "width": 80, "height": 30},
                    {"index": 2, "role": "AXButton", "name": "Confirm", "x": 410, "y": 260, "width": 80, "height": 30},
                ],
            }

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            return {"ok": True}

    # (4a) som=True after privacy filtering re-indexes cleanly to 0, 1 and clicking index=1 hits exact (410, 260).
    shot = _capture_som_screenshot(_SomPrivacyAdapter(), {"som": True})
    assert shot["privacy_guard_status"] == "redacted"
    assert shot["observation_id"].startswith("obs_")
    assert [(e["index"], e["name"]) for e in shot["ui_elements"]] == [(0, "Cancel"), (1, "Confirm")]

    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    clicked_coords: list[tuple[int, int]] = []

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-obs", name="Mac", os_name="macos",  # type: ignore[arg-type]
        screen={"width": 600, "height": 400}, control_mode="confirm",
    )

    async def _obs_rpc(action, params=None, timeout=15.0):
        if action == "gui_action":
            clicked_coords.append((int(params["x"]), int(params["y"])))
        return {"ok": True, "action": action}

    conn.rpc = _obs_rpc  # type: ignore[method-assign]
    hub.active["mac-obs"] = conn
    hub.default_node_id = "mac-obs"

    obs_a = _ingest_screenshot_payload(conn, shot)
    res_click = asyncio.run(DesktopGuiActionTool(hub).run({
        "action": "click",
        "element_index": 1,
        "observation_id": obs_a["observation_id"],
    }))
    assert res_click["screen_coords"] == {"x": 410, "y": 260}
    assert clicked_coords == [(410, 260)]

    # (4b) Pending approval frozen on observation A is rejected after newer observation B appears.
    app = create_app(
        _base_settings(tmp_path),
        settings_store=SettingsStore(tmp_path / ".env"),
        provider_factory=lambda _c: _ScriptedLLM([]),
        desktop_hub=hub,
    )
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)):
        service = app.state.service
        sid = service.new_session()
        tid_obs = uuid4()
        obs_a2 = _ingest_screenshot_payload(conn, {**shot, "observation_id": "obs_old_A"})
        assert service.tool_gateway.confirmations.authorize(
            sid,
            tid_obs,
            "desktop_gui_action",
            {"action": "click", "element_index": 1, "observation_id": obs_a2["observation_id"]},
            canonical_node_id="mac-obs",
            observation_id=obs_a2["observation_id"],
        ) == "ask"
        pending = service.tool_gateway.confirmations.latest_for_turn(sid, tid_obs)
        assert pending is not None
        # Newer observation B arrives with different layout at index 1.
        _ingest_screenshot_payload(conn, {
            **shot,
            "observation_id": "obs_new_B",
            "ui_elements": [
                {"index": 0, "role": "AXButton", "name": "Other", "x": 100, "y": 100, "width": 50, "height": 20},
                {"index": 1, "role": "AXButton", "name": "DeleteAll", "x": 550, "y": 350, "width": 80, "height": 30},
            ],
        })
        clicked_coords.clear()
        stale_out = asyncio.run(service.execute_approved_action(pending["approval_id"], "approve", session_id=sid, source_node_id="mac-obs"))
        assert stale_out["execution_status"] in ("failed", "not_run")
        assert clicked_coords == []

    # (4c) Tier 1 hard block: privacy mask exception raises privacy_mask_failed and never returns raw image.
    monkeypatch.setattr(
        "desktop_node.client.redact_password_fields",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("pillow failure")),
    )
    with pytest.raises(DesktopRpcError) as mask_err:
        _capture_som_screenshot(_SomPrivacyAdapter(), {"som": True})
    assert mask_err.value.code == "privacy_mask_failed"

    # (4d) Tier 2 capability block: missing window enumeration / AX refuses by default, allows only if explicitly opted in.
    class _NoPermAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 600, "height": 400}

        def active_window(self):
            return {"app": "Notes", "title": "Main"}

        def check_permissions(self):
            return {"accessibility": False, "screen_recording": True}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": raw_b64, "image_width": 600, "image_height": 400, "screen_width": 600, "screen_height": 400, "ui_elements": []}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            return {"ok": True}

    with pytest.raises(DesktopRpcError) as unavail_err:
        _capture_som_screenshot(_NoPermAdapter(), {"som": False}, allow_unverified_privacy_capture=False)
    assert unavail_err.value.code == "privacy_guard_unavailable"

    degraded = _capture_som_screenshot(_NoPermAdapter(), {"som": False}, allow_unverified_privacy_capture=True)
    assert degraded["privacy_guard_status"] == "unavailable"


def test_v020_emergency_stop_lock_persistence_and_uncertain_outcome(tmp_path):
    """Section 4.1 (5): queued RPC blocked after abort/pause/double-Esc; exec lock held until old thread
    exits; reconnect preserves paused=True; WS conn.close() on in-flight write via tool_dialogue emits
    execution_status='uncertain_outcome' and NEVER 'executed': False."""
    import threading
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.desktop_tools import build_desktop_tools
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tool_gateway import ToolGateway
    from desktop_node.client import DesktopRpcError, ExecutionGuard
    from desktop_node.escape_watcher import DoubleEscDetector

    # (5a) Queued RPC blocked after abort / pause / double-Esc.
    guard = ExecutionGuard(allow_shell=False)
    stale_epoch = guard.exec_epoch
    guard.trigger_stop()
    with pytest.raises(DesktopRpcError) as stale_err:
        guard.execute_exclusive(stale_epoch, action="gui_action", fn=lambda: {"ok": True})
    assert stale_err.value.code == "desktop_aborted"

    # Double-Esc detector: ignores auto-repeat & synthetic events; fires on 2 real presses within 600ms.
    det = DoubleEscDetector(window_seconds=0.6)
    det.set_active(True)
    assert det.on_key_event(is_esc=True, is_key_down=True, is_repeat=True, is_synthetic=False, now=1.0) is False
    assert det.on_key_event(is_esc=True, is_key_down=True, is_repeat=False, is_synthetic=True, now=1.05) is False
    assert det.on_key_event(is_esc=True, is_key_down=True, is_repeat=False, is_synthetic=False, now=1.10) is False
    assert det.on_key_event(is_esc=True, is_key_down=True, is_repeat=False, is_synthetic=False, now=1.40) is True

    # (5b) Exec lock is NOT released until old execution thread truly exits.
    guard2 = ExecutionGuard(allow_shell=False)
    t1_entered = threading.Event()
    t1_allow_exit = threading.Event()
    order: list[str] = []

    def _run_t1():
        def _work():
            order.append("t1_start")
            t1_entered.set()
            assert t1_allow_exit.wait(timeout=5.0)
            order.append("t1_end")
            return {"ok": True}

        guard2.execute_exclusive(guard2.exec_epoch, action="gui_action", fn=_work)

    th1 = threading.Thread(target=_run_t1)
    th1.start()
    assert t1_entered.wait(timeout=2.0)

    # Trigger abort -> bumps epoch, sets stop_flag; start t2 on fresh epoch after unpause/clear -> MUST wait for t1 exit.
    new_epoch = guard2.trigger_stop()
    guard2.stop_flag.clear()
    t2_entered = threading.Event()

    def _run_t2():
        def _work2():
            order.append("t2_start")
            t2_entered.set()
            return {"ok": True}

        guard2.execute_exclusive(new_epoch, action="gui_action", fn=_work2)

    th2 = threading.Thread(target=_run_t2)
    th2.start()
    assert not t2_entered.wait(timeout=0.08), "exec_thread_lock was released before t1 exited!"
    t1_allow_exit.set()
    th1.join(timeout=3.0)
    th2.join(timeout=3.0)
    assert order == ["t1_start", "t1_end", "t2_start"]

    # (5c) Reconnect preserves paused=True across hello handshake.
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(ws=_DummyWS(), hub=hub, node_id="mac-pause", name="Mac", os_name="macos")  # type: ignore[arg-type]
    conn.handle_message({"type": "hello", "paused": True, "exec_epoch": 7})
    assert conn.paused is True
    assert conn.exec_epoch == 7

    # (5d) WS conn.close() on in-flight write RPC via tool_dialogue -> execution_status="uncertain_outcome", NEVER executed=False.
    hub2 = DesktopHub(path=tmp_path / "desktop_nodes_2.json")
    conn2 = DesktopNodeConnection(ws=_DummyWS(), hub=hub2, node_id="mac-drop", name="Mac", os_name="macos", control_mode="auto")  # type: ignore[arg-type]
    hub2.active["mac-drop"] = conn2
    hub2.default_node_id = "mac-drop"

    async def _drop_mid_flight():
        gw = ToolGateway(desktop_mode_getter=hub2.get_control_mode, sensitive_guardrail_checker=hub2.check_sensitive_guardrail)
        registry = ToolRegistry(build_desktop_tools(hub2))
        tt = TurnTools(registry, None, (), uuid4(), uuid4(), "text", tool_gateway=gw)

        async def _close_soon():
            await asyncio.sleep(0.03)
            conn2.close()

        closer = asyncio.create_task(_close_soon())
        out = await tt.execute("desktop_open", '{"target": "https://example.com"}', "call-drop-1")
        await closer
        return out

    drop_out = asyncio.run(_drop_mid_flight())
    assert drop_out["execution_status"] == "uncertain_outcome"
    assert drop_out.get("executed") is not False
    assert "executed" not in drop_out


def test_v020_desktop_config_key_isolation_sensitive_paths_tray_confirm_and_read_file_pagination(tmp_path):
    """Section 4.1 (6d-6g): custom desktop vision URL change does not inherit main text API key;
    ~/.xiaoyuan/ & desktop_client.json blocked from read; tray.py preserves confirm & allow_shell=False;
    read_file >256KB pagination reads exact chunks beyond 256KB."""
    from backend.app.desktop import build_desktop_planner_config
    from desktop_node.platform_base import DesktopAdapter, DesktopRpcError, resolve_safe_path
    from desktop_node.tray import load_tray_config

    # (6d) Custom desktop planner base URL on a DIFFERENT origin must NOT inherit main text api_key.
    cfg = _base_settings(tmp_path).model_copy(update={
        "base_url": "https://api.main-provider.example/v1",
        "api_key": SecretStr("sk-main-secret-key"),
        "desktop_planner_model": "custom/vision-model",
        "desktop_planner_base_url": "https://evil-or-other.example/v1",
    })
    planner_cfg = build_desktop_planner_config(cfg)
    assert planner_cfg is not None
    assert planner_cfg.api_key.get_secret_value() != "sk-main-secret-key"

    # (6e) ~/.xiaoyuan/ and desktop_client.json blocked from read on desktop_node.
    fake_home_cfg = tmp_path / ".xiaoyuan" / "desktop_client.json"
    fake_home_cfg.parent.mkdir(parents=True, exist_ok=True)
    fake_home_cfg.write_text('{"token": "secret"}', encoding="utf-8")
    with pytest.raises(DesktopRpcError) as err_cfg:
        resolve_safe_path(str(fake_home_cfg))
    assert err_cfg.value.code == "access_denied"

    with pytest.raises(DesktopRpcError) as err_home:
        resolve_safe_path("~/.xiaoyuan/anything.json")
    assert err_home.value.code == "access_denied"

    # (6f) tray.py preserves historical `confirm` mode without upgrading to `auto`, defaults allow_shell=False.
    tray_cfg_file = tmp_path / "tray_config.json"
    tray_cfg_file.write_text(json.dumps({"control_mode": "confirm", "token": "tok-1"}), encoding="utf-8")
    loaded = load_tray_config(tray_cfg_file)
    assert loaded["control_mode"] == "confirm"
    assert loaded["allow_shell"] is False

    # (6g) read_file >256KB pagination reads cleanly past 256KB boundary.
    big_file = tmp_path / "large_log.txt"
    prefix = "A" * 262_144
    tail_marker = "BEYOND_256KB_MARKER_XYZ_9876543210"
    big_file.write_text(prefix + tail_marker + ("B" * 50_000), encoding="utf-8")

    class _ReadOnlyAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 1000, "height": 800}

        def active_window(self):
            return {"app": "", "title": ""}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            return {"ok": True}

    page2 = _ReadOnlyAdapter().read_file(str(big_file), offset=262_144, limit=4096)
    assert page2["content"].startswith(tail_marker)
    assert page2["offset"] == 262_144
    assert page2["truncated"] is True


def test_mixed_batch_approval_freezes_per_step_without_overwriting_coord_step(tmp_path):
    """P0-1 regression: step 0 coord click A + step 1 element_index B must click A then B, never B twice."""
    from backend.app.desktop import ObservationSnapshot
    from backend.app.desktop_tools import DesktopGuiActionTool
    from backend.app.tool_gateway import SideEffectConfirmationRequired, ToolGateway
    from backend.app.tools import ToolRegistry

    hub = DesktopHub(path=tmp_path / "nodes_mixed_batch.json")
    fired: list[dict] = []

    class _FakeWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_FakeWS(),
        hub=hub,
        node_id="mac-mixed",
        name="MacMixed",
        os_name="macos",
        screen={"width": 1440, "height": 900},
        control_mode="confirm",
    )
    conn.record_observation(ObservationSnapshot(
        observation_id="obs_mixed_1",
        node_id="mac-mixed",
        connection_generation=1,
        captured_at="2026-12-23T00:00:00+00:00",
        active_window={"app": "Notes", "process": "Notes", "title": "周报"},
        focused_element=None,
        screen_width=1440,
        screen_height=900,
        image_width=1440,
        image_height=900,
        som_annotated=True,
        privacy_guard_status="ok",
        ui_elements=(
            {"index": 0, "role": "AXButton", "name": "取消", "x": 100, "y": 100, "width": 60, "height": 30},
            {"index": 1, "role": "AXButton", "name": "发送", "x": 800, "y": 500, "width": 80, "height": 32},
        ),
    ))

    async def _fake_rpc(action, params=None, timeout=15.0):
        fired.append(dict(params or {}))
        return {"ok": True}

    conn.rpc = _fake_rpc  # type: ignore[method-assign]
    hub.active["mac-mixed"] = conn
    hub.default_node_id = "mac-mixed"

    gui_tool = DesktopGuiActionTool(hub)
    registry = ToolRegistry([gui_tool])
    gw = ToolGateway(
        desktop_mode_getter=hub.get_control_mode,
        sensitive_guardrail_checker=hub.check_sensitive_guardrail,
        desktop_context_getter=hub.action_context,
    )

    async def _run():
        sid = uuid4()
        tid = uuid4()
        batch_args = {
            "observation_id": "obs_mixed_1",
            "actions": [
                {"action": "click", "x": 222, "y": 333, "coord_space": "screen"},
                {"action": "click", "element_index": 1},
            ],
        }
        with pytest.raises(SideEffectConfirmationRequired) as exc_req:
            await gw.execute_conversational(
                registry,
                name="desktop_gui_action",
                arguments=batch_args,
                session_id=sid,
                turn_id=tid,
            )
        aid = exc_req.value.approval_id
        pending = gw.confirmations.get_action(aid)
        assert pending is not None
        assert "0" not in (pending.frozen_target.get("by_step") or {})
        assert (pending.frozen_target.get("by_step") or {})["1"]["x"] == 800

        # Execute with frozen_target passed via trace (same path as execute_approved_action)
        await gui_tool.run(batch_args, trace={"frozen_target": pending.frozen_target})
        assert len(fired) == 2
        assert (fired[0]["x"], fired[0]["y"]) == (222, 333)
        assert (fired[1]["x"], fired[1]["y"]) == (800, 500)

    asyncio.run(_run())


def test_quick_pause_then_resume_does_not_revive_old_execution_thread():
    """P0-2 regression: set_paused(False) must NOT clear stop_flag before old thread releases exec_thread_lock."""
    import threading
    from desktop_node.client import ExecutionGuard
    from desktop_node.platform_base import check_stop_flag

    guard = ExecutionGuard(paused=False)
    old_entered = threading.Event()
    resume_done = threading.Event()
    old_side_effect_after_pause = False
    old_aborted = False

    def _old_worker():
        nonlocal old_side_effect_after_pause, old_aborted
        try:
            guard.execute_exclusive(
                guard.exec_epoch,
                action="gui_action",
                fn=lambda: _old_body(),
            )
        except DesktopRpcError as err:
            if err.code == "desktop_aborted":
                old_aborted = True

    def _old_body():
        nonlocal old_side_effect_after_pause
        old_entered.set()
        assert resume_done.wait(timeout=3.0)
        # Even though user already paused and resumed, stop_flag MUST remain set until old thread exits!
        check_stop_flag(guard.stop_flag)
        old_side_effect_after_pause = True
        return {"ok": True}

    t_old = threading.Thread(target=_old_worker, daemon=True)
    t_old.start()
    assert old_entered.wait(timeout=3.0)

    # Rapid pause + resume while old thread is still running inside exec_thread_lock.
    guard.set_paused(True)
    new_epoch = guard.set_paused(False)
    assert guard.stop_flag.is_set() is True
    resume_done.set()
    t_old.join(timeout=3.0)

    assert old_aborted is True
    assert old_side_effect_after_pause is False

    # Now that old thread exited, a fresh task at new_epoch acquires lock, clears stop_flag, and succeeds.
    res = guard.execute_exclusive(new_epoch, action="gui_action", fn=lambda: {"ok": True})
    assert res == {"ok": True}
    assert guard.stop_flag.is_set() is False


def test_partial_screen_changed_reports_failed_not_unexecuted(tmp_path):
    """P0-5 regression: partial side effects before screen_changed must report failed, never not_run / executed=False."""
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tools import ToolRegistry, ToolSpec

    class _PartialFailTool:
        spec = ToolSpec(
            "desktop_gui_action",
            "fake partial fail",
            {"type": "object", "properties": {"action": {"type": "string"}}},
            permission="write",
        )

        async def run(self, arguments, *, trace=None):
            raise ProviderError(
                409,
                "screen_changed",
                "回车前焦点漂移，已中止提交。",
                partial_side_effect=True,
                completed_steps=2,
            )

    async def _run():
        from backend.app.tool_gateway import ToolGateway
        gw = ToolGateway(desktop_mode_getter=lambda _nid=None: "auto")
        ctx = TurnTools(
            ToolRegistry([_PartialFailTool()]),
            audit=None,
            secrets=(),
            session_id=uuid4(),
            turn_id=uuid4(),
            source="text",
            question="发送周报",
            tool_gateway=gw,
        )
        ctx.allowed = {"desktop_gui_action"}
        out = await ctx.execute("desktop_gui_action", '{"action": "click_and_type"}', "call-partial-1")
        assert out["error"] == "screen_changed"
        assert out["execution_status"] == "failed"
        assert out.get("partial_side_effect") is True
        assert out.get("completed_steps") == 2
        assert "executed" not in out

    asyncio.run(_run())


def test_voice_approval_completed_before_history_persist_does_not_resurrect_pending(tmp_path):
    """P1-2 & P1-3 regression: approvals finalized before history persist sync BOTH status and
    execution_status across all terminal outcomes (rejected, completed, unknown/uncertain_outcome, failed)
    in SQLite, and revoke_all_desktop_leases only expires desktop approvals (preserving HTTP/MCP)."""
    from backend.app.history_store import HistoryStore
    from backend.app.service import ChatService
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tools import ToolRegistry

    cfg = _base_settings(tmp_path)
    store = HistoryStore(tmp_path / "voice_race.sqlite3")
    svc = ChatService(cfg, provider=None, history_store=store)
    sid = svc.new_session()

    # Verify revoke_all_desktop_leases expires desktop pending approval while preserving non-desktop (HTTP/MCP).
    sid_http = svc.new_session()
    tid_desk = uuid4()
    assert svc.tool_gateway.confirmations.authorize(
        sid, tid_desk, "desktop_open", {"target": "Notes"}, permission="write", force_confirm=True,
    ) == "ask"
    pending_desk = svc.tool_gateway.confirmations.latest_for_turn(sid, tid_desk)
    assert pending_desk is not None

    tid_http = uuid4()
    assert svc.tool_gateway.confirmations.authorize(
        sid_http, tid_http, "http_request", {"url": "https://api.example.test/items"}, permission="write", force_confirm=True,
    ) == "ask"
    pending_http = svc.tool_gateway.confirmations.latest_for_turn(sid_http, tid_http)
    assert pending_http is not None

    svc.tool_gateway.confirmations.revoke_all_desktop_leases()
    assert svc.tool_gateway.confirmations.approval_status(pending_desk["approval_id"]) == "expired"
    assert svc.tool_gateway.confirmations.approval_status(pending_http["approval_id"]) == "pending"

    async def _run():
        cases = [
            ("deny", None, "rejected", "not_run"),
            ("approve", ("completed", "completed"), "completed", "completed"),
            ("approve", ("unknown", "uncertain_outcome"), "unknown", "uncertain_outcome"),
            ("approve", ("failed", "failed"), "failed", "failed"),
        ]
        for idx, (claim_decision, finish_args, _expected_status, _expected_exec_status) in enumerate(cases):
            tid = uuid4()
            assert svc.tool_gateway.confirmations.authorize(
                sid, tid, "desktop_open", {"target": f"WeChat-{idx}"}, permission="write", force_confirm=True,
            ) == "ask"
            stale_pending = svc.tool_gateway.confirmations.latest_for_turn(sid, tid)
            assert stale_pending is not None
            aid = stale_pending["approval_id"]

            # Approval reaches terminal state BEFORE commit_external_turn persists original turn history.
            svc.tool_gateway.confirmations.claim_for_execution(aid, claim_decision, session_id=sid)
            if finish_args is not None:
                svc.tool_gateway.confirmations.mark_dispatched(aid)
                svc.tool_gateway.confirmations.mark_finished(
                    aid, finish_args[0], execution_status=finish_args[1],
                )

            ctx = TurnTools(ToolRegistry([]), None, (), sid, tid, "web_voice", f"打开微信-{idx}", tool_gateway=svc.tool_gateway)
            ctx.pending_approval = dict(stale_pending)  # stale snapshot saying status='pending', execution_status='not_run'
            await svc.commit_external_turn(
                session_id=sid,
                turn_id=tid,
                source="web_voice",
                user_text=f"打开微信-{idx}",
                reply_text=f"需要确认后打开微信-{idx}。",
                provider="bailian",
                model="qwen-audio-3.1-realtime-flash",
                tool_context=ctx,
            )

        await store.flush()
        reloaded = store.get(sid)
        assert reloaded is not None
        assistant_msgs = [m for m in reloaded.messages if m.role == "assistant"]
        assert len(assistant_msgs) == len(cases)
        for msg, (_, _, expected_status, expected_exec_status) in zip(assistant_msgs, cases, strict=True):
            assert msg.pending_approval is not None
            assert msg.pending_approval["status"] == expected_status
            assert msg.pending_approval["execution_status"] == expected_exec_status

    asyncio.run(_run())


def test_cancelled_delete_session_still_cleans_memory_and_commits_db(tmp_path):
    """P1 regression: cancelling outer delete_session must still commit DB delete and clean in-memory session."""
    import threading
    from backend.app.history_store import HistoryStore
    from backend.app.service import ChatService

    cfg = _base_settings(tmp_path)
    store = HistoryStore(tmp_path / "cancel_del.sqlite3")
    svc = ChatService(cfg, provider=None, history_store=store)
    sid = svc.new_session()

    async def _run():
        await svc.commit_external_turn(
            session_id=sid,
            turn_id=uuid4(),
            source="text",
            user_text="hello",
            reply_text="world",
            provider="bailian",
            model="qwen-plus",
        )
        assert store.get(sid) is not None

        entered = threading.Event()
        release = threading.Event()
        orig_delete = store.delete

        def _slow_delete(session_id):
            entered.set()
            release.wait(timeout=3.0)
            orig_delete(session_id)

        store.delete = _slow_delete  # type: ignore[method-assign]
        del_task = asyncio.create_task(svc.delete_session(sid))
        while not entered.is_set():
            await asyncio.sleep(0.01)
        del_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await del_task
        release.set()
        await store.flush()

        assert sid not in svc.sessions
        assert store.get(sid) is None

    asyncio.run(_run())


def test_v020_closure_cold_load_delete_and_approval_stop_race(tmp_path):
    """P1-1 & P0-2 regressions:
    - Deleting a cold-cached session with a persisted pending approval must NOT resurrect it in SQLite.
    - Bumping conn.exec_epoch while execute_approved_action awaits _persist_async must abort before RPC dispatch."""
    from backend.app.desktop import DesktopHub, DesktopNodeConnection
    from backend.app.desktop_tools import build_desktop_tools
    from backend.app.history_store import HistoryStore
    from backend.app.service import ChatService
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tools import ToolRegistry

    cfg = _base_settings(tmp_path)
    store = HistoryStore(tmp_path / "cold_delete.sqlite3")
    svc1 = ChatService(cfg, provider=None, history_store=store)
    sid = svc1.new_session()
    tid = uuid4()

    assert svc1.tool_gateway.confirmations.authorize(
        sid, tid, "desktop_open", {"target": "Notes"}, permission="write", force_confirm=True,
    ) == "ask"
    pending = svc1.tool_gateway.confirmations.latest_for_turn(sid, tid)
    assert pending is not None

    async def _run_p1_1():
        ctx = TurnTools(ToolRegistry([]), None, (), sid, tid, "text", "打开备忘录", tool_gateway=svc1.tool_gateway)
        ctx.pending_approval = dict(pending)
        await svc1.commit_external_turn(
            session_id=sid,
            turn_id=tid,
            source="text",
            user_text="打开备忘录",
            reply_text="需要确认打开备忘录。",
            provider="bailian",
            model="qwen-plus",
            tool_context=ctx,
        )
        await store.flush()
        saved = store.get(sid)
        assert saved is not None
        assert any(m.pending_approval and m.pending_approval["status"] == "pending" for m in saved.messages)

        # Fresh ChatService (cold cache: sid is NOT in svc2.sessions) deletes sid directly.
        svc2 = ChatService(cfg, provider=None, history_store=store)
        assert sid not in svc2.sessions
        await svc2.delete_session(sid)
        await asyncio.sleep(0.05)
        await store.flush()
        assert sid not in svc2.sessions
        assert store.get(sid) is None

    asyncio.run(_run_p1_1())

    # P0-2: Stop race during dispatched _persist_async must abort BEFORE RPC dispatch.
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    rpc_calls: list[tuple[str, dict]] = []

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-race", name="Mac", os_name="macos",  # type: ignore[arg-type]
        screen={"width": 1440, "height": 900}, control_mode="confirm",
    )

    async def _tracked_rpc(action, params=None, timeout=15.0, **kwargs):
        rpc_calls.append((action, dict(params or {})))
        return {"ok": True}

    conn.rpc = _tracked_rpc  # type: ignore[method-assign]
    hub.active["mac-race"] = conn
    hub.default_node_id = "mac-race"

    svc3 = ChatService(cfg, provider=None, history_store=store)
    svc3.desktop = hub
    svc3.tools = ToolRegistry(build_desktop_tools(hub))
    sid3 = svc3.new_session()
    tid3 = uuid4()
    assert svc3.tool_gateway.confirmations.authorize(
        sid3, tid3, "desktop_open", {"target": "https://example.com", "node_id": "mac-race"},
        canonical_node_id="mac-race", permission="write", force_confirm=True,
    ) == "ask"
    pending3 = svc3.tool_gateway.confirmations.latest_for_turn(sid3, tid3)
    assert pending3 is not None

    orig_persist_async = svc3._persist_async
    race_injected = [False]

    async def _run_p0_2():
        # Commit initial assistant message holding pending3 so pre-dispatch persist runs and triggers the race window.
        ctx3 = TurnTools(ToolRegistry([]), None, (), sid3, tid3, "text", "打开网址", tool_gateway=svc3.tool_gateway)
        ctx3.pending_approval = dict(pending3)
        await svc3.commit_external_turn(
            session_id=sid3,
            turn_id=tid3,
            source="text",
            user_text="打开网址",
            reply_text="需要确认打开网址。",
            provider="bailian",
            model="qwen-plus",
            tool_context=ctx3,
        )

        async def _racy_persist_async(target_sid):
            await orig_persist_async(target_sid)
            if not race_injected[0]:
                race_injected[0] = True
                # Simulate user pressing stop while execute_approved_action awaits dispatched persist.
                conn.exec_epoch += 1

        svc3._persist_async = _racy_persist_async  # type: ignore[method-assign]
        out = await svc3.execute_approved_action(
            pending3["approval_id"], "approve", session_id=sid3, source_node_id="mac-race",
        )
        assert race_injected[0] is True
        assert rpc_calls == []
        assert out["execution_status"] == "not_run"

    asyncio.run(_run_p0_2())


def test_v020_closure_disconnect_stop_before_backoff(tmp_path, monkeypatch):
    """P0-1 regression: WS disconnect must trigger stop_flag and cancel in-flight RPC BEFORE backoff sleep."""
    import threading
    import time
    from desktop_node.client import DesktopNodeController, run_node
    from desktop_node.platform_base import DesktopAdapter

    rpc_started = threading.Event()
    stop_observed_at: list[float] = []
    disconnect_at: list[float] = []

    class _BlockingAdapter(DesktopAdapter):
        os_name = "macos"

        def screen_size(self):
            return {"width": 1200, "height": 800}

        def active_window(self):
            return {"app": "Notes", "title": "Draft"}

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1200, "image_height": 800}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, *, x=None, y=None, text=None, keys=None, scroll_y=0, submit=False,
                       wait_seconds=1.5, stop_flag=None, verify_target=None):
            rpc_started.set()
            if stop_flag is not None:
                if stop_flag.wait(timeout=4.0):
                    stop_observed_at.append(time.monotonic())
            return {"ok": True, "action": action}

    controller = DesktopNodeController()

    class _DropWS:
        def __init__(self):
            self._step = 0

        async def send(self, _data):
            return None

        async def recv(self):
            self._step += 1
            if self._step == 1:
                return json.dumps({"type": "welcome", "exec_epoch": 0})
            if self._step == 2:
                return json.dumps({
                    "type": "rpc_request",
                    "request_id": "req-drop-1",
                    "action": "gui_action",
                    "params": {"action": "click", "x": 10, "y": 10, "capture_after": False},
                    "exec_epoch": 0,
                })
            # Wait for worker thread to enter gui_action, then drop connection.
            for _ in range(100):
                if rpc_started.is_set():
                    break
                await asyncio.sleep(0.01)
            disconnect_at.append(time.monotonic())
            raise ConnectionError("simulated ws disconnect")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr("desktop_node.client.build_adapter", lambda: _BlockingAdapter())
    monkeypatch.setattr("desktop_node.client.acquire_acting_lock", lambda *_a, **_kw: None)
    monkeypatch.setattr("desktop_node.client.release_acting_lock", lambda *_a, **_kw: None)
    monkeypatch.setattr("websockets.connect", lambda *_a, **_kw: _DropWS())

    async def _run():
        node_task = asyncio.create_task(run_node(
            server="ws://127.0.0.1:8003/desktop/v1/",
            token="test-token",
            node_id="mac-disc",
            show_hud=False,
            controller=controller,
            config_path=tmp_path / "client.json",
        ))
        # Wait for stop_flag to fire immediately after disconnect (must happen WAY before 2.0s backoff!).
        for _ in range(100):
            if stop_observed_at:
                break
            await asyncio.sleep(0.02)
        controller.stop()
        await asyncio.wait_for(node_task, timeout=3.0)

    asyncio.run(_run())
    assert disconnect_at and stop_observed_at, "stop_flag was not triggered on disconnect"
    elapsed = stop_observed_at[0] - disconnect_at[0]
    assert elapsed < 0.8, f"stop_flag waited {elapsed:.2f}s (likely delayed until after backoff sleep!)"


def test_v020_closure_micro_combo_batch_fast_path_summaries_and_hud_timeout(tmp_path):
    """P0-3, P1-3 & P1-4 regressions:
    - Multi-step batch starting with wait still anchors expected_window from original observation.
    - Standalone paste_text(submit=True) with missing focus rejects BEFORE typing (partial_side_effect=False).
    - Multi-step type_text -> hotkey(['return']) with empty focused_element sets require_target_verify=True
      and aborts Return with screen_changed.
    - Standalone type_text(submit=False) and global hotkey remain unblocked (Contract 3.0.1).
    - TurnTools.summaries() preserves node_id on desktop responses.
    - ScreenOverlayHUD.suspend_for_capture() re-raises RuntimeError('hud_hide_timeout')."""
    from backend.app.desktop import DesktopHub, DesktopNodeConnection, _ingest_screenshot_payload
    from backend.app.desktop_tools import DesktopGuiActionTool
    from backend.app.tool_dialogue import TurnTools
    from backend.app.tools import ToolRegistry
    from desktop_node.client import DesktopRpcError, execute_rpc
    from desktop_node.overlay import ScreenOverlayHUD
    from desktop_node.platform_base import DesktopAdapter

    # 1. Batch starting with `wait` still propagates observation `expected_window`, AND `type_text -> hotkey(return)`
    #    sets `require_target_verify=True` even when `focused_element` is empty.
    hub = DesktopHub(path=tmp_path / "nodes.json")

    class _DummyWS:
        async def send_json(self, _data):
            return None

        async def close(self, code=1000):
            return None

    conn = DesktopNodeConnection(
        ws=_DummyWS(), hub=hub, node_id="mac-batch-p03", name="Mac", os_name="macos",  # type: ignore[arg-type]
        screen={"width": 1440, "height": 900},
    )
    hub.active[conn.node_id] = conn
    hub.default_node_id = conn.node_id

    recorded_steps: list[dict] = []

    async def _fake_rpc(action, params=None, timeout=15.0, **kwargs):
        recorded_steps.append(dict(params or {}))
        return {"ok": True, "action": (params or {}).get("action")}  # note: no focused_element

    conn.rpc = _fake_rpc  # type: ignore[method-assign]
    obs = _ingest_screenshot_payload(conn, {
        "observation_id": "obs_wait_anchor",
        "image_base64": "",
        "mime_type": "image/jpeg",
        "image_width": 1440,
        "image_height": 900,
        "screen_width": 1440,
        "screen_height": 900,
        "active_window": {"app": "Notes", "title": "Project Plan"},
        "ui_elements": [],
    })

    async def _run_batch():
        tool = DesktopGuiActionTool(hub)
        await tool.run({
            "observation_id": obs["observation_id"],
            "actions": [
                {"action": "wait", "wait_seconds": 0.2},
                {"action": "type_text", "text": "hello"},
                {"action": "hotkey", "keys": ["return"]},
            ],
        })

    asyncio.run(_run_batch())
    assert len(recorded_steps) == 3
    w1 = recorded_steps[1].get("expected_window") or {}
    w2 = recorded_steps[2].get("expected_window") or {}
    assert (w1.get("app"), w1.get("title")) == ("Notes", "Project Plan")
    assert (w2.get("app"), w2.get("title")) == ("Notes", "Project Plan")
    assert recorded_steps[2].get("require_target_verify") is True

    # 2. Node-side P0-3 checks:
    class _EmptyFocusAdapter(DesktopAdapter):
        os_name = "macos"

        def __init__(self):
            self.gui_calls: list[tuple[str, dict]] = []

        def screen_size(self):
            return {"width": 1440, "height": 900}

        def active_window(self):
            return {"app": "Notes", "title": "Project Plan"}

        def focused_element_fast(self):
            return None

        def capture_screenshot(self, max_width=1280, max_height=800, quality=80):
            return {"image_base64": "", "image_width": 1440, "image_height": 900}

        def clipboard_get(self):
            return {"text": ""}

        def clipboard_set(self, text):
            return {"ok": True}

        def open_target(self, target, kind="auto"):
            return {"ok": True}

        def gui_action(self, action, **kwargs):
            self.gui_calls.append((action, dict(kwargs)))
            return {"ok": True, "action": action}

    # (a) Standalone paste_text(submit=True) with unreadable focus aborts BEFORE typing (0 calls to adapter.gui_action).
    ad_submit = _EmptyFocusAdapter()
    with pytest.raises(DesktopRpcError) as err_sub:
        execute_rpc(ad_submit, "gui_action", {"action": "paste_text", "text": "secret", "submit": True, "capture_after": False})
    assert err_sub.value.code == "screen_changed"
    assert getattr(err_sub.value, "partial_side_effect", None) is False
    assert ad_submit.gui_calls == []

    # (b) Multi-step Return with require_target_verify=True and empty focus aborts with screen_changed (0 Return pressed).
    ad_ret = _EmptyFocusAdapter()
    with pytest.raises(DesktopRpcError) as err_ret:
        execute_rpc(ad_ret, "gui_action", recorded_steps[2])
    assert err_ret.value.code == "screen_changed"
    assert ad_ret.gui_calls == []

    # (c) Contract 3.0.1 fast path preserved: standalone type_text(submit=False) and global hotkey still succeed!
    ad_fast = _EmptyFocusAdapter()
    r_type = execute_rpc(ad_fast, "gui_action", {"action": "type_text", "text": "quick", "capture_after": False})
    r_hot = execute_rpc(ad_fast, "gui_action", {"action": "hotkey", "keys": ["cmd", "k"], "capture_after": False})
    assert r_type["ok"] is True and r_hot["ok"] is True
    assert [c[0] for c in ad_fast.gui_calls] == ["type_text", "hotkey"]

    # 3. P1-3: TurnTools.summaries() preserves node_id on desktop tool responses.
    tt = TurnTools(ToolRegistry([]), None, (), uuid4(), uuid4(), "text", "打开飞书")
    tt.calls.append({
        "call_id": "c-node",
        "tool_name": "desktop_open",
        "request": {"target": "Feishu"},
        "response": {"ok": True, "node_id": "mac-batch-p03", "opened": "Feishu"},
        "status": "ok",
        "execution_status": "completed",
        "error_code": None,
        "duration_ms": 12,
    })
    summaries = tt.summaries()
    assert summaries[0]["response"]["node_id"] == "mac-batch-p03"

    # 4. P1-4: ScreenOverlayHUD.suspend_for_capture() re-raises RuntimeError("hud_hide_timeout").
    class _TimeoutNativeHud:
        def suspend_for_capture(self, timeout: float = 0.8):
            raise RuntimeError("hud_hide_timeout")

    hud = ScreenOverlayHUD(enabled=True, native_hud=_TimeoutNativeHud())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="hud_hide_timeout"):
        hud.suspend_for_capture()


def test_tray_voice_app_window_launch_and_fallback(monkeypatch):
    """Tray voice URL builds clean mini/capsule params and falls back cleanly when browser unavailable."""
    from desktop_node import tray

    assert tray.build_voice_launch_url("https://ryan406.online/xiaoyuan/") == (
        "https://ryan406.online/xiaoyuan/?mode=voice&mini=1&autostart=1"
    )
    assert tray.build_voice_launch_url("https://ryan406.online/xiaoyuan/", capsule=True) == (
        "https://ryan406.online/xiaoyuan/?mode=voice&mini=1&capsule=1&autostart=1"
    )
    assert tray.build_voice_launch_url("https://ryan406.online/xiaoyuan/?foo=1&mode=text&mini=0&capsule=0") == (
        "https://ryan406.online/xiaoyuan/?foo=1&mode=voice&mini=1&autostart=1"
    )

    launched: list[list[str]] = []
    fallback_urls: list[str] = []

    monkeypatch.setattr(tray, "_find_app_mode_browser", lambda: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    monkeypatch.setattr(tray, "_primary_screen_width", lambda: 1600)
    monkeypatch.setattr(tray.subprocess, "Popen", lambda cmd, **_kw: launched.append(list(cmd)))
    monkeypatch.setattr(tray.webbrowser, "open", lambda url: fallback_urls.append(url))

    assert tray.open_voice_app_window("https://ryan406.online/xiaoyuan/") is True
    assert len(launched) == 1
    assert launched[0][0].endswith("Google Chrome")
    assert launched[0][1] == "--app=https://ryan406.online/xiaoyuan/?mode=voice&mini=1&autostart=1"
    assert launched[0][2] == "--window-size=420,230"
    assert launched[0][3] == "--window-position=590,34"
    assert fallback_urls == []

    # Fallback to default browser when no Chromium app-mode browser is installed.
    monkeypatch.setattr(tray, "_find_app_mode_browser", lambda: None)
    assert tray.open_voice_app_window("https://ryan406.online/xiaoyuan/") is False
    assert fallback_urls == ["https://ryan406.online/xiaoyuan/?mode=voice&mini=1&autostart=1"]

    # Windows native voice capsule lookup & controller dispatch mirrors macOS.
    from desktop_node import voice_capsule

    assert "DwmExtendFrameIntoClientArea" in voice_capsule.WINDOWS_CSHARP_VOICE_CAPSULE_SOURCE
    assert "xiaoyuanCapsule" in voice_capsule.WINDOWS_CSHARP_VOICE_CAPSULE_SOURCE
    assert "ms-settings:privacy-microphone" in voice_capsule.WINDOWS_CSHARP_VOICE_CAPSULE_SOURCE


def test_voice_spoken_allow_executes_preconfirmed_desktop_step_without_digest_mismatch():
    """Spoken '允许'/'允许本次' must match confirmed_digest and execute on the original bound node."""
    from backend.app.tool_dialogue import TurnTools, run_preconfirmed_desktop_step
    from backend.app.tool_gateway import ToolGateway
    from backend.app.tools import ToolRegistry, ToolSpec

    executed_calls: list[dict] = []

    class _FakeOpenTool:
        def __init__(self):
            self.spec = ToolSpec(
                name="desktop_open",
                description="open app",
                permission="write",
                parameters={
                    "type": "object",
                    "properties": {"target": {"type": "string"}, "node_id": {"type": "string"}},
                },
            )

        async def run(self, arguments: dict, trace: dict | None = None):
            executed_calls.append(dict(arguments))
            return {"ok": True, "opened": arguments.get("target"), "node_id": arguments.get("node_id")}

    gateway = ToolGateway(
        desktop_mode_getter=lambda _nid=None: "confirm",
        desktop_context_getter=lambda **_kw: {"node_id": "mac-bound-1", "connection_generation": 7},
    )
    registry = ToolRegistry([_FakeOpenTool()])

    async def _run():
        for spoken in ("允许", "允许本次", "确认"):
            executed_calls.clear()
            sid = uuid4()
            tid1 = uuid4()
            # Turn 1: model asks to open Feishu WITHOUT explicit node_id -> requires confirmation.
            ctx1 = TurnTools(registry, None, (), sid, tid1, "web_voice", "帮我打开飞书", tool_gateway=gateway)
            out1 = await ctx1.execute("desktop_open", json.dumps({"target": "Feishu"}), "c1")
            assert out1.get("error") == "confirmation_required"
            assert ctx1.pending_approval is not None
            assert ctx1.pending_approval["canonical_node_id"] == "mac-bound-1"

            # Turn 2: user speaks '允许' / '允许本次' / '确认'.
            tid2 = uuid4()
            ctx2 = TurnTools(registry, None, (), sid, tid2, "web_voice", spoken, tool_gateway=gateway)
            ctx2.begin_order_turn(spoken, [])
            messages: list[dict] = []
            ran = await run_preconfirmed_desktop_step(ctx2, messages)
            assert ran is True, f"spoken={spoken!r} should run preconfirmed desktop step"
            assert executed_calls == [{"target": "Feishu", "node_id": "mac-bound-1"}]
            assert ctx2.pending_approval is None

    asyncio.run(_run())


def test_desktop_mode_off_scoped_to_node_and_preserves_realtime_ws(tmp_path):
    """Idle Mac node timing out to 'off' must NOT cancel Windows desktop tasks, pure voice WS, or Windows leases."""
    cfg = _base_settings(tmp_path)
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    app = create_app(
        cfg,
        provider=_ScriptedLLM([]),
        desktop_hub=hub,
        settings_store=SettingsStore(tmp_path / ".env"),
    )

    async def _run():
        with TestClient(app):
            svc = app.state.service
            confirmations = svc.tool_gateway.confirmations

            # Grant leases & pending approvals bound to Mac vs Windows.
            sid_win = svc.new_session()
            sid_mac = svc.new_session()
            sid_voice = svc.new_session()
            sid_http = svc.new_session()

            tid_win = uuid4()
            assert confirmations.authorize(
                sid_win, tid_win, "desktop_open", {"target": "Notepad"},
                permission="write", force_confirm=True, canonical_node_id="win-1",
            ) == "ask"
            win_approval = confirmations.latest_for_turn(sid_win, tid_win)
            assert win_approval is not None

            tid_mac = uuid4()
            assert confirmations.authorize(
                sid_mac, tid_mac, "desktop_open", {"target": "Notes"},
                permission="write", force_confirm=True, canonical_node_id="mac-1",
            ) == "ask"
            mac_approval = confirmations.latest_for_turn(sid_mac, tid_mac)
            assert mac_approval is not None

            # Simulate an active Windows 10-min lease (via approval completion) vs Mac lease in separate sessions
            # so the pending approvals created above stay pending until mode_off runs.
            sid_win_lease = svc.new_session()
            tid_win_lease = uuid4()
            assert confirmations.authorize(
                sid_win_lease, tid_win_lease, "desktop_open", {"target": "Calc"},
                permission="write", force_confirm=False, canonical_node_id="win-1",
            ) == "ask"
            wl_app = confirmations.latest_for_turn(sid_win_lease, tid_win_lease)
            assert wl_app is not None
            confirmations.claim_for_execution(wl_app["approval_id"], "approve_desktop_lease")
            confirmations.mark_finished(
                wl_app["approval_id"], "completed", execution_status="completed", grant_lease=True,
            )
            assert confirmations.has_desktop_lease(sid_win_lease)

            sid_mac_lease = svc.new_session()
            tid_mac_lease = uuid4()
            assert confirmations.authorize(
                sid_mac_lease, tid_mac_lease, "desktop_open", {"target": "Finder"},
                permission="write", force_confirm=False, canonical_node_id="mac-1",
            ) == "ask"
            ml_app = confirmations.latest_for_turn(sid_mac_lease, tid_mac_lease)
            assert ml_app is not None
            confirmations.claim_for_execution(ml_app["approval_id"], "approve_desktop_lease")
            confirmations.mark_finished(
                ml_app["approval_id"], "completed", execution_status="completed", grant_lease=True,
            )
            assert confirmations.has_desktop_lease(sid_mac_lease)

            win_ws_task = asyncio.create_task(asyncio.sleep(10))
            win_desktop_task = asyncio.create_task(asyncio.sleep(10))
            mac_ws_task = asyncio.create_task(asyncio.sleep(10))
            mac_desktop_task = asyncio.create_task(asyncio.sleep(10))
            voice_ws_task = asyncio.create_task(asyncio.sleep(10))
            mac_http_task = asyncio.create_task(asyncio.sleep(10))

            s_win = svc.get_session(sid_win)
            s_win.desktop_active = True
            s_win.desktop_node_id = "win-1"
            s_win.active_task = win_ws_task
            s_win.desktop_task = win_desktop_task

            s_mac = svc.get_session(sid_mac)
            s_mac.desktop_active = True
            s_mac.desktop_node_id = "mac-1"
            s_mac.active_task = mac_ws_task
            s_mac.desktop_task = mac_desktop_task

            s_voice = svc.get_session(sid_voice)
            s_voice.desktop_active = False
            s_voice.active_task = voice_ws_task

            s_http = svc.get_session(sid_http)
            s_http.desktop_active = True
            s_http.desktop_node_id = "mac-1"
            s_http.active_task = mac_http_task
            s_http.desktop_task = None

            # Trigger idle mode_off specifically on mac-1.
            try:
                app.state.desktop.on_mode_off("mac-1")
                await asyncio.sleep(0)

                # Mac desktop subtask & Mac HTTP desktop turn cancelled; Mac WS reader stays alive!
                assert mac_desktop_task.cancelled()
                assert mac_http_task.cancelled()
                assert not mac_ws_task.cancelled()

                # Windows desktop task, Windows WS reader, and pure voice WS reader ALL stay alive!
                assert not win_ws_task.cancelled()
                assert not win_desktop_task.cancelled()
                assert not voice_ws_task.cancelled()

                # Only Mac lease/approval revoked; Windows lease/approval preserved!
                assert not confirmations.has_desktop_lease(sid_mac_lease)
                assert confirmations.approval_status(mac_approval["approval_id"]) == "expired"
                assert confirmations.has_desktop_lease(sid_win_lease)
                assert confirmations.approval_status(win_approval["approval_id"]) == "pending"
            finally:
                for s in (s_win, s_mac, s_voice, s_http):
                    s.active_task = None
                    s.desktop_task = None
                for t in (win_ws_task, win_desktop_task, voice_ws_task, mac_ws_task):
                    t.cancel()
                await asyncio.gather(
                    win_ws_task, win_desktop_task, mac_ws_task, mac_desktop_task, voice_ws_task, mac_http_task,
                    return_exceptions=True,
                )

    asyncio.run(_run())
