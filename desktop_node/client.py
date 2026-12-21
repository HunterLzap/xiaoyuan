"""WebSocket client connecting a personal Windows or macOS computer to Xiaoyuan Agent."""
from __future__ import annotations

import argparse
import asyncio
import base64
import inspect
import json
import logging
import os
from pathlib import Path
import platform
import re
import socket
import ssl
import sys
from typing import Any
import time

from .overlay import ScreenOverlayHUD
from .platform_base import DesktopAdapter, DesktopRpcError
from .som import (
    annotate_screenshot_som,
    filter_elements_outside_rects,
    is_privacy_window,
    redact_password_fields,
)

logger = logging.getLogger("desktop_node")

_ACTING_LOCK_FILENAME = "desktop_node.lock"


def _default_acting_lock_path() -> Path:
    return Path.home() / ".xiaoyuan" / _ACTING_LOCK_FILENAME


def acquire_acting_lock(lock_path: Path | None = None):
    """Ensure only one desktop_node instance controls this machine at a time."""
    path = lock_path or _default_acting_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fp = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        fp.close()
        raise RuntimeError(
            "本机已有另一个桌面操控节点正在运行，已拒绝重复启动以防止键鼠冲突。"
        ) from exc
    return fp


def release_acting_lock(fp) -> None:
    if fp is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            fp.close()
        except OSError:
            pass


def build_adapter() -> DesktopAdapter:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        from .platform_macos import MacOSDesktopAdapter
        return MacOSDesktopAdapter()
    if sys_name == "windows":
        from .platform_windows import WindowsDesktopAdapter
        return WindowsDesktopAdapter()
    raise RuntimeError(f"当前系统 {platform.system()} 暂不受支持；请使用 Windows 或 macOS。")


def default_node_id(os_name: str, host: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", host or "desktop").strip("-").lower() or "desktop"
    return f"{os_name}-{slug}"[:64]


def _capture_som_screenshot(adapter: DesktopAdapter, params: dict | None = None) -> dict:
    opts = params or {}
    shot = adapter.capture_screenshot(
        max_width=int(opts.get("max_width") or 1024),
        max_height=int(opts.get("max_height") or 640),
        quality=int(opts.get("quality") or 65),
    )
    pil_image = shot.pop("_pil_image", None) if isinstance(shot, dict) else None
    password_rects = shot.pop("password_rects", None) if isinstance(shot, dict) else None
    privacy_rects: list[dict] = []
    list_wins = getattr(adapter, "visible_windows", None)
    if callable(list_wins):
        try:
            for win in list_wins() or ():
                if isinstance(win, dict) and is_privacy_window(str(win.get("app") or ""), str(win.get("title") or "")):
                    privacy_rects.append(win)
        except Exception:
            privacy_rects = []
    img_w = int(shot.get("image_width") or shot.get("width") or 0)
    img_h = int(shot.get("image_height") or shot.get("height") or 0)
    scr_w = int(shot.get("screen_width") or 0)
    scr_h = int(shot.get("screen_height") or 0)
    all_masked_rects = [*(password_rects or ()), *privacy_rects]
    if all_masked_rects and (shot.get("image_base64") or pil_image is not None):
        try:
            raw_bytes = b"" if pil_image is not None else base64.b64decode(shot["image_base64"])
            redacted_bytes, redacted_count, pil_image = redact_password_fields(
                raw_bytes,
                all_masked_rects,
                image_width=img_w,
                image_height=img_h,
                screen_width=scr_w,
                screen_height=scr_h,
                pil_image=pil_image,
                quality=int(opts.get("quality") or 65),
            )
            if redacted_count > 0:
                shot["image_base64"] = base64.b64encode(redacted_bytes).decode("ascii")
                if password_rects:
                    shot["password_fields_redacted"] = len(password_rects)
                if privacy_rects:
                    shot["privacy_windows_redacted"] = len(privacy_rects)
        except Exception as err:
            logger.debug("privacy_redact_skipped err=%s", type(err).__name__)
    if privacy_rects and shot.get("ui_elements"):
        shot["ui_elements"] = filter_elements_outside_rects(shot["ui_elements"], privacy_rects)
    if opts.get("som", True) and (shot.get("image_base64") or pil_image is not None) and shot.get("ui_elements"):
        try:
            raw_bytes = b"" if pil_image is not None else base64.b64decode(shot["image_base64"])
            som_bytes, annotated = annotate_screenshot_som(
                raw_bytes,
                shot["ui_elements"],
                image_width=img_w,
                image_height=img_h,
                screen_width=scr_w,
                screen_height=scr_h,
                pil_image=pil_image,
            )
            if annotated:
                shot["som_image_base64"] = base64.b64encode(som_bytes).decode("ascii")
                shot["som_mime_type"] = "image/jpeg"
                shot["som_annotated"] = True
        except Exception as err:
            logger.debug("som_annotate_skipped err=%s", type(err).__name__)
    return shot


def _attach_after_screenshot(
    adapter: DesktopAdapter, result: dict, params: dict, settle_seconds: float,
) -> dict:
    if not params.get("capture_after", True):
        return result
    if settle_seconds > 0:
        time.sleep(settle_seconds)
    try:
        shot = _capture_som_screenshot(
            adapter,
            {
                "max_width": int(params.get("max_width") or 1024),
                "max_height": int(params.get("max_height") or 640),
                "quality": int(params.get("quality") or 65),
                "som": params.get("som", True),
            },
        )
    except Exception as err:
        logger.debug("capture_after_skipped err=%s", type(err).__name__)
        return result
    if isinstance(shot, dict) and shot:
        out = dict(result)
        out["after_screenshot"] = shot
        return out
    return result


_TITLE_NOISE_RE = re.compile(r"(?:^\s*[\(\[【]\s*\d+\+?\s*[\)\]】]\s*|\s*[\(\[【]\s*\d+\+?\s*[\)\]】]\s*$|\s*[•·*●]\s*$)")


def _norm_win_app(win: dict | None) -> str:
    if not isinstance(win, dict):
        return ""
    raw = str(win.get("app") or win.get("process") or "").strip().lower()
    if raw.endswith(".exe"):
        raw = raw[:-4]
    return raw


def _norm_win_title(win: dict | None) -> str:
    if not isinstance(win, dict):
        return ""
    title = str(win.get("title") or "").strip()
    return _TITLE_NOISE_RE.sub("", title).strip().lower()


def _window_drifted(expected: dict | None, current: dict | None) -> tuple[bool, str, str]:
    """Return (drifted, expected_desc, current_desc) when foreground window switched since observation."""
    if not isinstance(expected, dict) or not isinstance(current, dict):
        return (False, "", "")
    exp_app = _norm_win_app(expected)
    cur_app = _norm_win_app(current)
    exp_title = _norm_win_title(expected)
    cur_title = _norm_win_title(current)
    exp_desc = str(expected.get("app") or expected.get("process") or expected.get("title") or "原窗口")
    cur_desc = str(current.get("app") or current.get("process") or current.get("title") or "未知窗口")
    if exp_app and cur_app and exp_app != cur_app:
        return (True, exp_desc, cur_desc)
    if exp_title and cur_title and exp_title != cur_title:
        # Allow minor suffix/prefix shifts within the same document/page; flag completely different titles.
        if exp_title not in cur_title and cur_title not in exp_title:
            return (True, f"{exp_desc} - {expected.get('title', '')[:40]}", f"{cur_desc} - {current.get('title', '')[:40]}")
    return (False, exp_desc, cur_desc)


def execute_rpc(
    adapter: DesktopAdapter,
    action: str,
    params: dict,
    *,
    allow_shell: bool = True,
    allow_gui: bool = True,
) -> dict:
    if action == "screenshot":
        return _capture_som_screenshot(adapter, params)
    if action == "clipboard_get":
        return adapter.clipboard_get()
    if action == "clipboard_set":
        return adapter.clipboard_set(str(params.get("text") or ""))
    if action == "list_dir":
        return adapter.list_dir(str(params.get("path") or "~"), max_entries=int(params.get("max_entries") or 60))
    if action == "read_file":
        return adapter.read_file(
            str(params.get("path") or ""),
            offset=int(params.get("offset") or 0),
            limit=int(params.get("limit") or 6000),
        )
    if action == "open":
        res = adapter.open_target(str(params.get("target") or ""), kind=str(params.get("kind") or "auto"))
        return _attach_after_screenshot(adapter, res, params, 1.0)
    if action == "gui_action":
        if not allow_gui:
            raise DesktopRpcError("gui_disabled", "该桌面节点已启动 --no-gui，禁止鼠标与键盘自动化。")
        gui_action = str(params.get("action") or "")
        expected_window = params.get("expected_window")
        if isinstance(expected_window, dict) and gui_action not in {"focus_window", "wait"}:
            try:
                current_window = adapter.active_window()
            except Exception:
                current_window = None
            drifted, exp_desc, cur_desc = _window_drifted(expected_window, current_window)
            if drifted:
                raise DesktopRpcError(
                    "screen_changed",
                    f"执行前检测到前景窗口已变化（原：{exp_desc} → 现：{cur_desc}），已取消本次操作防止误点。"
                    "请先调用 desktop_inspect_screen 重新观察当前画面。",
                )
        capture_after = bool(params.get("capture_after", True))
        gui_kwargs: dict = {
            "x": params.get("x"),
            "y": params.get("y"),
            "text": params.get("text"),
            "keys": params.get("keys"),
            "scroll_y": int(params.get("scroll_y") or 0),
            "submit": bool(params.get("submit")),
        }
        if gui_action == "wait":
            gui_kwargs["wait_seconds"] = params.get("wait_seconds", 1.5)
        skipped_readback = False
        if capture_after and gui_action not in {"focus_window", "wait"}:
            try:
                if "_readback" in inspect.signature(adapter.gui_action).parameters:
                    gui_kwargs["_readback"] = False
                    skipped_readback = True
            except (TypeError, ValueError):
                pass
        res = adapter.gui_action(gui_action, **gui_kwargs)
        settle = 0.0 if gui_action == "wait" else 0.45
        out = _attach_after_screenshot(adapter, res, params, settle)
        if skipped_readback and "after_screenshot" not in out:
            try:
                out = {**out, **adapter.post_action_readback()}
            except Exception:
                pass
        return out
    if action == "run_command":
        if not allow_shell:
            raise DesktopRpcError("shell_disabled", "该桌面节点已启动 --no-shell，禁止执行终端命令。")
        return adapter.run_command(
            str(params.get("command") or ""),
            cwd=params.get("cwd"),
            timeout_seconds=int(params.get("timeout_seconds") or 10),
        )
    raise DesktopRpcError("unsupported_action", f"未知操作：{action}")


def _describe_rpc_for_hud(action: str, params: dict) -> tuple[str, str]:
    if action == "screenshot":
        return ("正在查看屏幕", "")
    if action == "open":
        return ("正在打开", "")
    if action == "gui_action":
        sub = str(params.get("action") or "").strip()
        if sub in {"click", "double_click", "right_click", "move"}:
            return ("正在点击", "")
        if sub in {"type_text", "paste_text", "click_and_type"}:
            return ("正在输入", "")
        if sub == "hotkey":
            return ("正在操作", "")
        if sub == "scroll":
            return ("正在滚动", "")
        return ("正在操作", "")
    if action in {"clipboard_get", "clipboard_set"}:
        return ("正在操作", "")
    if action in {"list_dir", "read_file"}:
        return ("正在查看文件", "")
    if action == "run_command":
        return ("正在执行", "")
    return ("正在操作", "")


async def _handle_request(
    ws,
    adapter: DesktopAdapter,
    msg: dict,
    *,
    allow_shell: bool,
    allow_gui: bool,
    hud: ScreenOverlayHUD | None = None,
    rpc_lock: asyncio.Lock | None = None,
) -> None:
    req_id = msg.get("request_id")
    action = str(msg.get("action") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    label, detail = _describe_rpc_for_hud(action, params)
    logger.info("[RPC] %s %s", action, detail or "-")
    async def _run() -> None:
        if hud is not None:
            hud.show(label, detail)
        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(
                execute_rpc, adapter, action, params,
                allow_shell=allow_shell, allow_gui=allow_gui,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.info("[RPC] %s -> ok (%dms)", action, elapsed_ms)
            await ws.send(json.dumps({"type": "rpc_response", "request_id": req_id, "ok": True, "result": result}, ensure_ascii=False))
        except DesktopRpcError as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[RPC] %s -> error:%s (%dms): %s", action, error.code, elapsed_ms, error.message)
            await ws.send(json.dumps({
                "type": "rpc_response",
                "request_id": req_id,
                "ok": False,
                "error": {"code": error.code, "message": error.message},
            }, ensure_ascii=False))
        except Exception as error:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning("[RPC] %s -> exception:%s (%dms)", action, type(error).__name__, elapsed_ms)
            await ws.send(json.dumps({
                "type": "rpc_response",
                "request_id": req_id,
                "ok": False,
                "error": {"code": "desktop_internal_error", "message": f"本地执行异常：{type(error).__name__}"},
            }, ensure_ascii=False))
        finally:
            if hud is not None:
                hud.schedule_hide(4.5)

    if rpc_lock is not None:
        async with rpc_lock:
            await _run()
    else:
        await _run()


async def _heartbeat_loop(ws) -> None:
    while True:
        await asyncio.sleep(30.0)
        await ws.send(json.dumps({"type": "ping"}))


class DesktopNodeController:
    """Thread-safe lifecycle and mode controller for embedding run_node inside the tray companion."""

    def __init__(self, initial_mode: str = "auto", on_state_change=None):
        self.mode: str = initial_mode if initial_mode in {"off", "confirm", "auto"} else "auto"
        self.connected: bool = False
        self.paused: bool = False
        self.last_error: str = ""
        self.on_state_change = on_state_change
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._cmd_queue: asyncio.Queue[dict] | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._stop_event = asyncio.Event()
        self._cmd_queue = asyncio.Queue()

    def snapshot(self) -> dict:
        return {
            "connected": self.connected,
            "mode": self.mode,
            "paused": self.paused,
            "last_error": self.last_error,
        }

    def notify(
        self,
        *,
        connected: bool | None = None,
        mode: str | None = None,
        paused: bool | None = None,
        last_error: str | None = None,
    ) -> None:
        if connected is not None:
            self.connected = connected
        if mode is not None and mode in {"off", "confirm", "auto"}:
            self.mode = mode
        if paused is not None:
            self.paused = bool(paused)
        if last_error is not None:
            self.last_error = last_error
        if callable(self.on_state_change):
            try:
                self.on_state_change(self.snapshot())
            except Exception:
                pass

    def request_pause(self, paused: bool) -> None:
        self.paused = bool(paused)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "set_pause", "paused": self.paused})
        else:
            self.notify(paused=self.paused)

    def request_mode(self, mode: str) -> None:
        if mode not in {"off", "confirm", "auto"}:
            return
        self.mode = mode
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "set_mode", "mode": mode})
        else:
            self.notify(mode=mode)

    def request_abort(self) -> None:
        self.paused = False
        self.request_mode("off")

    def request_approval(self, approval_id: str, decision: str) -> None:
        clean_id = (approval_id or "").strip()
        clean_dec = (decision or "").strip().lower()
        if not clean_id or clean_dec not in {"approve", "deny"}:
            return
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                self._cmd_queue.put_nowait,
                {"type": "approval_decision", "approval_id": clean_id, "decision": clean_dec},
            )

    def stop(self) -> None:
        if self._loop is not None and self._stop_event is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._loop is not None and self._cmd_queue is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._cmd_queue.put_nowait, {"type": "stop"})


async def _idle_watchdog(
    ws,
    state: dict,
    hud: ScreenOverlayHUD | None,
    idle_timeout: float,
    controller: DesktopNodeController | None = None,
) -> None:
    if idle_timeout <= 0:
        return
    while True:
        await asyncio.sleep(15.0)
        if state.get("mode") != "confirm":
            continue
        ref = max(float(state.get("last_rpc_at") or 0.0), float(state.get("confirm_since") or 0.0))
        if ref > 0 and (time.monotonic() - ref) >= idle_timeout:
            state["mode"] = "off"
            state["paused"] = False
            if hud is not None:
                hud.hide()
            if controller is not None:
                controller.notify(mode="off", paused=False)
            logger.info("Confirm mode idle for %.0fs; auto-switched to off", idle_timeout)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": "off",
                    "paused": False,
                    "reason": "idle_timeout",
                }))
            except Exception:
                return


async def _controller_loop(
    ws,
    state: dict,
    hud: ScreenOverlayHUD | None,
    controller: DesktopNodeController,
) -> None:
    if controller._cmd_queue is None:
        return
    while True:
        cmd = await controller._cmd_queue.get()
        kind = cmd.get("type")
        if kind == "stop":
            await ws.close()
            return
        if kind == "set_pause":
            is_paused = bool(cmd.get("paused"))
            state["paused"] = is_paused
            if hud is not None:
                if is_paused:
                    hud.show("已暂停操控", "可人工接管，完成后点击继续", tone="paused")
                else:
                    hud.hide()
            controller.notify(paused=is_paused)
            try:
                await ws.send(json.dumps({
                    "type": "mode_state",
                    "control_mode": state.get("mode") or "auto",
                    "paused": is_paused,
                }))
            except Exception:
                return
        if kind == "approval_decision":
            approval_id = str(cmd.get("approval_id") or "").strip()
            decision = str(cmd.get("decision") or "").strip().lower()
            if approval_id and decision in {"approve", "deny"}:
                try:
                    await ws.send(json.dumps({
                        "type": "approval_decision",
                        "approval_id": approval_id,
                        "decision": decision,
                    }, ensure_ascii=False))
                except Exception:
                    return
        if kind == "set_mode":
            new_mode = str(cmd.get("mode") or "").strip().lower()
            if new_mode in {"off", "confirm", "auto"}:
                state["mode"] = new_mode
                payload = {
                    "type": "mode_state",
                    "control_mode": new_mode,
                    "reason": "local_switch",
                }
                if new_mode == "confirm":
                    state["confirm_since"] = time.monotonic()
                elif new_mode == "off":
                    state["paused"] = False
                    payload["paused"] = False
                    if hud is not None:
                        hud.hide()
                controller.notify(mode=new_mode, paused=False if new_mode == "off" else None)
                try:
                    await ws.send(json.dumps(payload))
                except Exception:
                    return


def _build_wss_ssl_context(server: str) -> ssl.SSLContext | None:
    if not str(server or "").strip().lower().startswith("wss://"):
        return None
    try:
        import certifi

        cafile = certifi.where()
        if cafile and Path(cafile).is_file():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


async def run_node(
    *,
    server: str,
    token: str,
    node_id: str | None = None,
    name: str | None = None,
    allow_shell: bool = True,
    allow_gui: bool = True,
    use_system_proxy: bool = False,
    show_hud: bool = True,
    control_mode: str = "auto",
    idle_timeout_seconds: float = 600.0,
    controller: DesktopNodeController | None = None,
    lock_path: Path | None = None,
    hud_emit=None,
) -> None:
    try:
        import websockets
    except ImportError as error:
        raise RuntimeError("缺少依赖 websockets：请运行 pip install -r desktop_node/requirements-desktop.txt") from error

    acting_lock = acquire_acting_lock(lock_path)
    try:
        adapter = build_adapter()
    except Exception:
        release_acting_lock(acting_lock)
        raise
    check_perms = getattr(adapter, "check_permissions", None)
    if callable(check_perms):
        perms = check_perms()
        if isinstance(perms, dict):
            missing = []
            if perms.get("screen_recording") is False:
                missing.append("录屏与系统录音")
            if perms.get("accessibility") is False:
                missing.append("辅助功能")
            if missing:
                logger.warning(
                    "macOS 缺少权限 [%s]！请前往 系统设置 → 隐私与安全性 授权当前终端，否则无法看清应用窗口或点击输入。",
                    "、".join(missing),
                )
    native_hud = None
    effective_hud_emit = hud_emit
    if show_hud and effective_hud_emit is None:
        try:
            from .hud_native import NativeTopBarHUD

            def _toggle_pause_from_hud() -> None:
                if controller is not None:
                    controller.request_pause(not controller.paused)

            def _approval_from_hud(approval_id: str, decision: str) -> None:
                if controller is not None:
                    controller.request_approval(approval_id, decision)

            native_hud = NativeTopBarHUD(
                on_toggle_pause=_toggle_pause_from_hud,
                on_approval=_approval_from_hud,
            )
            effective_hud_emit = native_hud.emit
        except Exception as err:
            logger.debug("native_topbar_hud_init_skipped err=%s", type(err).__name__)
    hud = ScreenOverlayHUD(enabled=show_hud, emit=effective_hud_emit)
    hostname = socket.gethostname()
    resolved_id = (node_id or default_node_id(adapter.os_name, hostname)).strip()
    resolved_name = (name or f"{hostname} ({'Mac' if adapter.os_name == 'macos' else 'Windows'})").strip()
    headers = {"Authorization": f"Bearer {token}"}
    backoff = 2.0
    if controller is not None:
        controller.bind(asyncio.get_running_loop())
    initial_mode = controller.mode if controller is not None else control_mode
    mode_state = {
        "mode": initial_mode if initial_mode in {"off", "confirm", "auto"} else "auto",
        "paused": False,
        "confirm_since": time.monotonic(),
        "last_rpc_at": 0.0,
    }
    rpc_lock = asyncio.Lock()
    try:
        while True:
            if controller is not None and controller._stop_event is not None and controller._stop_event.is_set():
                return
            hb_task: asyncio.Task | None = None
            idle_task: asyncio.Task | None = None
            ctrl_task: asyncio.Task | None = None
            try:
                logger.info("Connecting desktop node [%s / %s] -> %s", resolved_id, adapter.os_name, server)
                ssl_ctx = _build_wss_ssl_context(server)
                connect_kwargs: dict[str, Any] = {
                    "additional_headers": headers,
                    "proxy": True if use_system_proxy else None,
                    "max_size": 8 * 1024 * 1024,
                    "ping_interval": 20,
                    "ping_timeout": 20,
                }
                if ssl_ctx is not None:
                    connect_kwargs["ssl"] = ssl_ctx
                async with websockets.connect(server, **connect_kwargs) as ws:
                    backoff = 2.0
                    mode_state["paused"] = False
                    screen = await asyncio.to_thread(adapter.screen_size)
                    await ws.send(json.dumps({
                        "type": "hello",
                        "node_id": resolved_id,
                        "name": resolved_name,
                        "os": adapter.os_name,
                        "hostname": hostname,
                        "arch": platform.machine(),
                        "screen": screen,
                        "control_mode": mode_state["mode"],
                        "paused": False,
                        "idle_timeout_seconds": idle_timeout_seconds,
                        "capabilities": adapter.capabilities(allow_shell=allow_shell, allow_gui=allow_gui),
                    }, ensure_ascii=False))
                    hb_task = asyncio.create_task(_heartbeat_loop(ws))
                    idle_task = asyncio.create_task(_idle_watchdog(ws, mode_state, hud, idle_timeout_seconds, controller))
                    if controller is not None:
                        ctrl_task = asyncio.create_task(_controller_loop(ws, mode_state, hud, controller))
                    while True:
                        raw = await ws.recv()
                        msg = json.loads(raw)
                        if not isinstance(msg, dict):
                            continue
                        kind = msg.get("type")
                        if kind == "welcome":
                            logger.info("Connected! Node ready: %s (%s, mode=%s)", resolved_name, screen, mode_state["mode"])
                            if controller is not None:
                                controller.notify(connected=True, mode=mode_state["mode"], paused=False, last_error="")
                        elif kind == "set_mode":
                            new_mode = str(msg.get("mode") or "").strip().lower()
                            if new_mode in {"off", "confirm", "auto"}:
                                mode_state["mode"] = new_mode
                                if new_mode == "confirm":
                                    mode_state["confirm_since"] = time.monotonic()
                                elif new_mode == "off":
                                    mode_state["paused"] = False
                                    hud.hide()
                                if controller is not None:
                                    controller.notify(mode=new_mode, paused=False if new_mode == "off" else None)
                                logger.info("Control mode switched to %s", new_mode)
                        elif kind == "pause_state":
                            is_paused = bool(msg.get("paused"))
                            mode_state["paused"] = is_paused
                            if is_paused:
                                hud.show("已暂停", tone="paused")
                            else:
                                hud.hide()
                            if controller is not None:
                                controller.notify(paused=is_paused)
                        elif kind == "bubble":
                            hud.show_bubble(
                                kind=str(msg.get("kind") or "reply"),
                                text=str(msg.get("text") or ""),
                                approval_id=str(msg.get("approval_id") or ""),
                                ttl_ms=int(msg.get("ttl_ms") or 5500),
                            )
                        elif kind == "bubble_clear":
                            hud.clear_bubble(str(msg.get("approval_id") or ""))
                        elif kind == "abort":
                            logger.info("Received abort signal from server; hiding HUD")
                            mode_state["paused"] = False
                            if controller is not None:
                                controller.notify(paused=False)
                            hud.hide()
                        elif kind == "rpc_request":
                            if mode_state["mode"] == "off":
                                await ws.send(json.dumps({
                                    "type": "rpc_response",
                                    "request_id": msg.get("request_id"),
                                    "ok": False,
                                    "error": {"code": "desktop_control_off", "message": "电脑操控未开启，请先打开操控开关。"},
                                }, ensure_ascii=False))
                                continue
                            if mode_state.get("paused"):
                                await ws.send(json.dumps({
                                    "type": "rpc_response",
                                    "request_id": msg.get("request_id"),
                                    "ok": False,
                                    "error": {"code": "desktop_paused", "message": "电脑操控已暂停，请点击继续后再试。"},
                                }, ensure_ascii=False))
                                continue
                            mode_state["last_rpc_at"] = time.monotonic()
                            asyncio.create_task(_handle_request(
                                ws, adapter, msg, allow_shell=allow_shell, allow_gui=allow_gui, hud=hud, rpc_lock=rpc_lock,
                            ))
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if controller is not None:
                    controller.notify(connected=False, last_error=f"{type(error).__name__}: {error}")
                    if controller._stop_event is not None and controller._stop_event.is_set():
                        return
                logger.warning("Desktop connection ended (%s: %s), reconnecting in %.0fs...",
                               type(error).__name__, error, backoff)
                if controller is not None and controller._stop_event is not None:
                    try:
                        await asyncio.wait_for(controller._stop_event.wait(), timeout=backoff)
                        return
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30.0)
            finally:
                hud.hide()
                if controller is not None:
                    controller.notify(connected=False)
                for bg_task in (hb_task, idle_task, ctrl_task):
                    if bg_task is not None:
                        bg_task.cancel()
                        try:
                            await bg_task
                        except (asyncio.CancelledError, Exception):
                            pass
    finally:
        hud.close()
        if native_hud is not None:
            native_hud.close()
        release_acting_lock(acting_lock)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Xiaoyuan Personal Computer Node (Windows & macOS)")
    parser.add_argument("--server", default=os.environ.get("DESKTOP_SERVER_URL", ""), help="WebSocket URL, e.g. wss://host/assistant/desktop/v1/")
    parser.add_argument("--token", default=os.environ.get("DESKTOP_GATEWAY_TOKEN", ""), help="Desktop gateway bearer token from 终端节点 page")
    parser.add_argument("--node-id", default=os.environ.get("DESKTOP_NODE_ID", ""), help="Optional custom node id")
    parser.add_argument("--name", default=os.environ.get("DESKTOP_NODE_NAME", ""), help="Optional display name")
    parser.add_argument("--no-shell", action="store_true", help="Disable run_command RPC on this machine")
    parser.add_argument("--no-gui", action="store_true", help="Disable mouse/keyboard gui_action RPC on this machine")
    parser.add_argument("--no-hud", action="store_true", help="Disable screen border and top status pill overlay during operations")
    parser.add_argument("--mode", choices=["off", "confirm", "auto"], default=os.environ.get("DESKTOP_CONTROL_MODE", "auto"), help="Initial desktop control mode (default: auto)")
    parser.add_argument("--idle-timeout", type=float, default=float(os.environ.get("DESKTOP_IDLE_TIMEOUT", "600")), help="Idle timeout seconds in confirm mode before auto-switching to off (default: 600)")
    parser.add_argument("--use-system-proxy", action="store_true", help="Follow OS/env SOCKS/HTTP proxy instead of direct connection")
    args = parser.parse_args(argv)
    if not args.server or not args.token:
        parser.error("必须通过 --server 和 --token（或环境变量 DESKTOP_SERVER_URL / DESKTOP_GATEWAY_TOKEN）提供服务地址与令牌。")
    try:
        asyncio.run(run_node(
            server=args.server,
            token=args.token,
            node_id=args.node_id or None,
            name=args.name or None,
            allow_shell=not args.no_shell,
            allow_gui=not args.no_gui,
            use_system_proxy=args.use_system_proxy,
            show_hud=not args.no_hud,
            control_mode=args.mode,
            idle_timeout_seconds=args.idle_timeout,
        ))
    except KeyboardInterrupt:
        return 0
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
