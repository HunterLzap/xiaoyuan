"""Cross-platform Desktop Node hub and Computer Use bridge (Windows & macOS)."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import tempfile
from time import monotonic
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
import httpx

from .api_requests import validate_outbound_url_async
from .config import ROOT, Settings
from .llm import ProviderError

logger = logging.getLogger(__name__)
DESKTOP_WS_MAX_BYTES = 6 * 1024 * 1024
DESKTOP_RPC_TIMEOUT = 25.0
DESKTOP_CONTROL_MODES = frozenset({"off", "confirm", "auto"})
DESKTOP_CONFIRM_IDLE_SECONDS = 600.0
DEFAULT_SENSITIVE_APPS = (
    "wechat", "微信", "dingtalk", "钉钉", "feishu", "lark", "飞书",
    "alipay", "支付宝", "1password", "keychain", "钥匙串",
    "mail", "邮件", "outlook", "bank", "银行", "付款", "支付",
    "system settings", "系统设置",
)
_ERROR_LOGGED = "_error_logged"


def match_sensitive_app(app_name: str = "", window_title: str = "", target: str = "") -> str:
    combined = f"{app_name} {window_title} {target}".lower()
    if not combined.strip():
        return ""
    for kw in DEFAULT_SENSITIVE_APPS:
        if kw in combined:
            return kw
    return ""


_NORM1000_MODEL_RE = re.compile(r"(?:qwen(?:\d+(?:\.\d+)?)?-?vl|qwen3\.5|qwen3\.8|holo3)", re.I)


def default_coord_space_for_model(model_name: str | None) -> str:
    """Return 'norm1000' for vision models whose native pointing grid is 0..1000."""
    name = (model_name or "").strip()
    if name and _NORM1000_MODEL_RE.search(name):
        return "norm1000"
    return "image"


def _compute_frame_signature(
    raw_bytes: bytes | None,
    active_window: dict | None,
    focused_element: dict | None,
) -> str:
    """Compute a lightweight perceptual signature to detect whether a GUI action changed the screen."""
    win = active_window if isinstance(active_window, dict) else {}
    foc = focused_element if isinstance(focused_element, dict) else {}
    meta = "|".join((
        str(win.get("app") or win.get("process") or ""),
        str(win.get("title") or ""),
        str(foc.get("role") or ""),
        str(foc.get("name") or ""),
        str(foc.get("value") or "")[:40],
        str(foc.get("x") or ""),
        str(foc.get("y") or ""),
    ))
    img_sig = ""
    if raw_bytes:
        try:
            from io import BytesIO
            from PIL import Image

            with Image.open(BytesIO(raw_bytes)) as img:
                tiny = img.convert("L").resize((24, 16))
                # Quantize luminance into 16 buckets so tiny sub-pixel / JPEG jitter won't fake a change.
                quantized = bytes(b >> 4 for b in tiny.tobytes())
            img_sig = hashlib.sha256(quantized).hexdigest()[:16]
        except Exception:
            img_sig = hashlib.sha256(raw_bytes).hexdigest()[:16]
    return f"{meta}#{img_sig}"


def _decode_and_sign_image(b64: str, active_window: dict | None, focused_element: dict | None) -> tuple[bytes | None, str]:
    raw_bytes: bytes | None = None
    if b64:
        with suppress(ValueError, TypeError):
            raw_bytes = base64.b64decode(b64)
    sig = _compute_frame_signature(raw_bytes, active_window, focused_element) if (raw_bytes or active_window or focused_element) else ""
    return raw_bytes, sig


_MUTATING_RPC_ACTIONS = frozenset({"gui_action", "open", "clipboard_set", "run_command"})
MAX_OBSERVATIONS_PER_NODE = 3


def normalize_control_mode(raw: str | None, default: str = "auto") -> str:
    mode = (raw or "").strip().lower()
    return mode if mode in DESKTOP_CONTROL_MODES else default


SENSITIVE_PATH_PARTS = frozenset({".ssh", ".gnupg", ".aws", ".kube", "keychains", ".xiaoyuan"})
SENSITIVE_FILENAMES = frozenset({
    ".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "desktop_nodes.json",
    "desktop_client.json", "assistant_state.sqlite3", "devices.json", "cookies", "login data",
})
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")


@dataclass(frozen=True)
class ObservationSnapshot:
    """Immutable screen observation cached on DesktopNodeConnection (max 3 per node)."""

    observation_id: str
    node_id: str
    connection_generation: int
    captured_at: str
    active_window: dict[str, Any]
    focused_element: dict[str, Any] | None
    screen_width: int
    screen_height: int
    image_width: int
    image_height: int
    som_annotated: bool
    privacy_guard_status: str
    ui_elements: tuple[dict[str, Any], ...]

    def find_element(self, element_index: int) -> dict[str, Any] | None:
        for item in self.ui_elements:
            if item.get("index") == element_index:
                return dict(item)
        return None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_sensitive_path(path_str: str) -> bool:
    raw = (path_str or "").strip()
    if not raw:
        return False
    normalized = raw.replace("\\", "/")
    parts = [p.lower() for p in normalized.split("/") if p and p != "."]
    if any(part in SENSITIVE_PATH_PARTS for part in parts):
        return True
    name = parts[-1] if parts else ""
    if name in SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    return any(name.endswith(ext) for ext in SENSITIVE_SUFFIXES)


def _detect_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


@dataclass
class DesktopNodeConnection:
    ws: WebSocket
    hub: DesktopHub
    node_id: str
    name: str
    os_name: str
    hostname: str = ""
    arch: str = ""
    capabilities: list[str] = field(default_factory=list)
    screen: dict = field(default_factory=dict)
    connected_at: str = field(default_factory=_utc_now)
    last_seen_at: str = field(default_factory=_utc_now)
    control_mode: str = "auto"
    idle_timeout_seconds: float = DESKTOP_CONFIRM_IDLE_SECONDS
    confirm_active_since: float = field(default_factory=monotonic)
    last_rpc_at: float = 0.0
    paused: bool = False
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    connection_generation: int = 0
    exec_epoch: int = 0
    _abort_seq: int = 0
    pending: dict[str, asyncio.Future] = field(default_factory=dict)
    pending_actions: dict[str, str] = field(default_factory=dict)
    observations: dict[str, ObservationSnapshot] = field(default_factory=dict)
    last_screenshot: dict | None = None
    last_som_screenshot: dict | None = None
    last_ui_elements: list[dict] = field(default_factory=list)
    last_focused_element: dict | None = None
    last_frame_sig: str = ""
    last_observation_id: str = ""
    last_observation_window: dict = field(default_factory=dict)
    last_privacy_guard_status: str = "ok"
    last_gui_action_sig: str = ""
    repeat_no_change_count: int = 0

    def __post_init__(self) -> None:
        if not self.paused:
            self.pause_event.set()

    def record_observation(self, snapshot: ObservationSnapshot) -> None:
        if snapshot.observation_id in self.observations:
            # Never silently overwrite an existing immutable observation snapshot.
            unique_id = f"{snapshot.observation_id}_{uuid4().hex[:6]}"
            snapshot = ObservationSnapshot(
                observation_id=unique_id,
                node_id=snapshot.node_id,
                connection_generation=snapshot.connection_generation,
                captured_at=snapshot.captured_at,
                active_window=snapshot.active_window,
                focused_element=snapshot.focused_element,
                screen_width=snapshot.screen_width,
                screen_height=snapshot.screen_height,
                image_width=snapshot.image_width,
                image_height=snapshot.image_height,
                som_annotated=snapshot.som_annotated,
                privacy_guard_status=snapshot.privacy_guard_status,
                ui_elements=snapshot.ui_elements,
            )
        self.observations[snapshot.observation_id] = snapshot
        while len(self.observations) > MAX_OBSERVATIONS_PER_NODE:
            oldest_key = next(iter(self.observations))
            self.observations.pop(oldest_key, None)
        self.last_observation_id = snapshot.observation_id
        self.last_privacy_guard_status = snapshot.privacy_guard_status

    def get_observation(self, observation_id: str) -> ObservationSnapshot | None:
        if not observation_id:
            return None
        return self.observations.get(observation_id)

    def invalidate_observations(self) -> None:
        self.observations.clear()
        self.last_observation_id = ""
        self.last_observation_window = {}
        self.last_ui_elements.clear()

    def bump_exec_epoch(self, minimum: int | None = None) -> int:
        next_epoch = self.exec_epoch + 1
        if minimum is not None:
            next_epoch = max(next_epoch, int(minimum))
        self.exec_epoch = next_epoch
        return self.exec_epoch

    def set_paused(self, paused: bool) -> bool:
        self.paused = bool(paused)
        if self.paused:
            self.pause_event.clear()
        else:
            self.pause_event.set()
        return self.paused

    async def wait_if_paused(self) -> None:
        if self.paused:
            abort_seq_before = self._abort_seq
            await self.pause_event.wait()
            if self._abort_seq != abort_seq_before:
                raise ProviderError(409, "desktop_aborted", "用户已中止当前电脑操作。")
            if self.control_mode == "off":
                raise ProviderError(409, "desktop_control_off", "电脑操控已关闭。")

    def active_window_info(self) -> dict:
        shot = self.last_screenshot
        if isinstance(shot, dict) and isinstance(shot.get("active_window"), dict):
            return shot["active_window"]
        return {}

    def check_idle_timeout(self, now: float | None = None) -> bool:
        if self.control_mode != "confirm" or self.idle_timeout_seconds <= 0:
            return False
        current = monotonic() if now is None else float(now)
        ref = max(self.last_rpc_at, self.confirm_active_since)
        if ref > 0 and (current - ref) >= self.idle_timeout_seconds:
            self.set_control_mode("off")
            self.hub._notify_mode_off(self, push_to_node=True)
            return True
        return False

    def set_control_mode(self, mode: str) -> str:
        normalized = normalize_control_mode(mode, default="")
        if not normalized:
            raise ProviderError(422, "invalid_control_mode", "操控模式仅支持 off、confirm 或 auto。")
        self.control_mode = normalized
        if normalized == "confirm":
            self.confirm_active_since = monotonic()
        elif normalized == "off":
            self.bump_exec_epoch()
            for req_id, future in list(self.pending.items()):
                if not future.done():
                    if self.pending_actions.get(req_id) in _MUTATING_RPC_ACTIONS:
                        future.set_exception(ProviderError(
                            502,
                            "uncertain_outcome",
                            "电脑操控在写操作执行期间被关闭，结果未知；请先观察屏幕确认状态，不要自动重试。",
                        ))
                    else:
                        future.set_exception(ProviderError(409, "desktop_control_off", "电脑操控已关闭。"))
            self.pending.clear()
            self.pending_actions.clear()
            # Unblock any RPC waiting inside wait_if_paused() so it sees control_mode == "off" instead of deadlocking.
            self.set_paused(False)
        return self.control_mode

    def public(self) -> dict:
        self.check_idle_timeout()
        shot = self.last_screenshot
        return {
            "node_id": self.node_id,
            "name": self.name,
            "os": self.os_name,
            "hostname": self.hostname,
            "arch": self.arch,
            "capabilities": list(self.capabilities),
            "screen": dict(self.screen),
            "online": True,
            "control_mode": self.control_mode,
            "paused": self.paused,
            "exec_epoch": self.exec_epoch,
            "connection_generation": self.connection_generation,
            "connected_at": self.connected_at,
            "last_seen_at": self.last_seen_at,
            "has_screenshot": shot is not None,
            "screenshot_captured_at": shot.get("captured_at") if shot else None,
        }

    async def rpc(
        self,
        action: str,
        params: dict | None = None,
        timeout: float = DESKTOP_RPC_TIMEOUT,
        *,
        expected_epoch: int | None = None,
        expected_generation: int | None = None,
    ) -> dict:
        if expected_epoch is not None and self.paused:
            raise ProviderError(409, "desktop_aborted", "电脑操控已暂停，操作未执行。")
        await self.wait_if_paused()
        self.check_idle_timeout()
        if self.control_mode == "off":
            raise ProviderError(409, "desktop_control_off", "电脑操控未开启，请先点击操控权限开关。")
        if expected_generation is not None and self.connection_generation != expected_generation:
            raise ProviderError(409, "screen_changed", "电脑节点连接已重建，原操作已作废，未执行。")
        if expected_epoch is not None and (self.exec_epoch != expected_epoch or self.paused):
            raise ProviderError(409, "desktop_aborted", "操控已中止或暂停，原操作未执行。")
        req_id = uuid4().hex
        epoch = self.exec_epoch
        gen = self.connection_generation
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self.pending[req_id] = future
        self.pending_actions[req_id] = action
        try:
            await self.ws.send_json({
                "type": "rpc_request",
                "request_id": req_id,
                "action": action,
                "params": params or {},
                "exec_epoch": epoch,
                "connection_generation": gen,
            })
            result = await asyncio.wait_for(future, timeout=max(2.0, min(float(timeout), 45.0)))
        except TimeoutError:
            if action in _MUTATING_RPC_ACTIONS:
                self.invalidate_observations()
                msg = (
                    f"电脑节点 {self.name} 执行 {action} 超时，结果未知（可能已在目标电脑生效）。"
                    "禁止直接重发同一操作，请先调用 desktop_inspect_screen 核实当前画面后再决定是否补做。"
                )
                code = "uncertain_outcome"
            else:
                msg = f"电脑节点 {self.name} 执行 {action} 超时。"
                code = "desktop_rpc_timeout"
            err = ProviderError(504, code, msg)
            self.hub.record_error(code, msg, detail={"node_id": self.node_id, "action": action})
            setattr(err, _ERROR_LOGGED, True)
            raise err from None
        except (WebSocketDisconnect, ConnectionError, RuntimeError):
            if action in _MUTATING_RPC_ACTIONS:
                self.invalidate_observations()
                msg = (
                    f"电脑节点 {self.name} 执行 {action} 期间连接中断，结果未知（可能已在目标电脑生效）。"
                    "禁止直接重发同一操作，请先调用 desktop_inspect_screen 核实当前画面后再决定是否补做。"
                )
                code = "uncertain_outcome"
            else:
                msg = f"电脑节点 {self.name} 连接已断开。"
                code = "desktop_disconnected"
            err = ProviderError(502, code, msg)
            self.hub.record_error(code, msg, detail={"node_id": self.node_id, "action": action})
            setattr(err, _ERROR_LOGGED, True)
            raise err from None
        except ProviderError as error:
            if action in _MUTATING_RPC_ACTIONS and error.code in {"uncertain_outcome", "screen_changed"}:
                self.invalidate_observations()
            self.hub.record_error(error.code, error.message, detail={"node_id": self.node_id, "action": action})
            setattr(error, _ERROR_LOGGED, True)
            raise
        finally:
            self.pending.pop(req_id, None)
            self.pending_actions.pop(req_id, None)
        self.last_seen_at = _utc_now()
        self.last_rpc_at = monotonic()
        if action in _MUTATING_RPC_ACTIONS:
            self.invalidate_observations()
        return result if isinstance(result, dict) else {"value": result}

    def handle_message(self, message: dict) -> str | None:
        self.last_seen_at = _utc_now()
        kind = message.get("type")
        if kind == "ping":
            return "pong"
        if kind == "pong":
            return None
        if kind in {"mode_state", "status"}:
            reported = normalize_control_mode(message.get("control_mode"), default="")
            if reported:
                self.set_control_mode(reported)
                if reported == "off":
                    self.hub._notify_mode_off(self, push_to_node=False)
            if isinstance(message.get("exec_epoch"), int):
                self.exec_epoch = max(self.exec_epoch, int(message["exec_epoch"]))
            if "paused" in message and self.control_mode != "off":
                self.set_paused(bool(message.get("paused")))
            return None
        if kind == "hello":
            if isinstance(message.get("screen"), dict):
                self.screen = message["screen"]
            if isinstance(message.get("capabilities"), list):
                self.capabilities = [str(item) for item in message["capabilities"][:24]]
            if isinstance(message.get("exec_epoch"), int):
                self.exec_epoch = max(self.exec_epoch, int(message["exec_epoch"]))
            if "paused" in message:
                self.set_paused(bool(message.get("paused")))
            return None
        if kind == "approval_decision":
            approval_id = str(message.get("approval_id") or "").strip()
            decision = str(message.get("decision") or "").strip().lower()
            if approval_id and decision in {"approve", "deny", "approve_desktop_lease"}:
                self.hub._dispatch_approval_decision(approval_id, decision, source_node_id=self.node_id)
            return None
        if kind == "rpc_response":
            req_id = message.get("request_id")
            if not isinstance(req_id, str):
                return None
            future = self.pending.get(req_id)
            if future is None or future.done():
                return None
            if message.get("ok", True):
                future.set_result(message.get("result"))
            else:
                raw_err = message.get("error")
                err: dict = raw_err if isinstance(raw_err, dict) else {}
                code = str(err.get("code") or "desktop_rpc_failed")
                msg = str(err.get("message") or "桌面节点执行失败。")
                status = 409 if code in {"screen_changed", "desktop_aborted", "self_approval_blocked"} else 502
                exc = ProviderError(
                    status,
                    code,
                    msg,
                    partial_side_effect=bool(err.get("partial_side_effect")),
                    completed_steps=int(err.get("completed_steps") or 0) if err.get("partial_side_effect") else 0,
                    detail=dict(err["detail"]) if isinstance(err.get("detail"), dict) else None,
                )
                future.set_exception(exc)
        return None

    def close(self) -> None:
        self._abort_seq += 1
        self.bump_exec_epoch()
        for req_id, future in list(self.pending.items()):
            if not future.done():
                action = self.pending_actions.get(req_id, "")
                if action in _MUTATING_RPC_ACTIONS:
                    future.set_exception(ProviderError(
                        502,
                        "uncertain_outcome",
                        f"电脑节点 {self.name} 执行 {action} 期间连接中断，结果未知（可能已在目标电脑生效）。"
                        "禁止直接重发同一操作，请先调用 desktop_inspect_screen 核实当前画面后再决定是否补做。",
                    ))
                else:
                    future.set_exception(ProviderError(409, "desktop_disconnected", "电脑节点已断开，操作未确认完成。"))
        self.pending.clear()
        self.pending_actions.clear()
        # Wake any waiter in wait_if_paused so it sees _abort_seq changed; do NOT clear self.paused.
        self.pause_event.set()
        self.last_screenshot = None
        self.last_som_screenshot = None
        self.invalidate_observations()


_VISION_BRACKET_RE = re.compile(
    r"\[\s*(\d{1,4})\s*,\s*(\d{1,4})(?:\s*,\s*(\d{1,4})\s*,\s*(\d{1,4}))?\s*\]"
)


def _extract_vision_screen_coords(
    text: str, *, norm_1000: bool, img_w: int, img_h: int, scr_w: int, scr_h: int,
) -> list[dict]:
    if not text or scr_w <= 0 or scr_h <= 0:
        return []
    out: list[dict] = []
    for match in _VISION_BRACKET_RE.finditer(text):
        nums = [int(g) for g in match.groups() if g is not None]
        if len(nums) == 4:
            cx = (nums[0] + nums[2]) / 2.0
            cy = (nums[1] + nums[3]) / 2.0
        elif len(nums) == 2:
            cx, cy = float(nums[0]), float(nums[1])
        else:
            continue
        if norm_1000 and max(nums) <= 1000:
            sx = round(cx * scr_w / 1000.0)
            sy = round(cy * scr_h / 1000.0)
        elif img_w > 0 and img_h > 0:
            sx = round(cx * scr_w / img_w)
            sy = round(cy * scr_h / img_h)
        else:
            continue
        if 0 <= sx <= scr_w and 0 <= sy <= scr_h:
            out.append({"screen_x": sx, "screen_y": sy, "source": match.group(0)})
            if len(out) >= 6:
                break
    return out


def _ingest_screenshot_payload(
    conn: DesktopNodeConnection,
    raw_shot: dict,
    *,
    decoded_bytes: bytes | None = None,
    frame_sig: str | None = None,
) -> dict:
    """Normalize a node screenshot payload and cache an immutable ObservationSnapshot on conn.

    Preserves the desktop_node's single SoM element index table (never re-truncates or re-indexes).
    """
    shot = raw_shot if isinstance(raw_shot, dict) else {}
    b64 = shot.get("image_base64") or ""
    mime = str(shot.get("mime_type") or "image/jpeg")
    som_b64 = shot.get("som_image_base64") or ""
    som_mime = str(shot.get("som_mime_type") or mime)
    som_annotated = bool(shot.get("som_annotated") and som_b64)
    img_w = int(shot.get("image_width") or shot.get("width") or 0)
    img_h = int(shot.get("image_height") or shot.get("height") or 0)
    scr_w = int(shot.get("screen_width") or conn.screen.get("width") or img_w or 0)
    scr_h = int(shot.get("screen_height") or conn.screen.get("height") or img_h or 0)
    active_window = dict(shot.get("active_window") or {}) if isinstance(shot.get("active_window"), dict) else {}
    raw_focused = shot.get("focused_element")
    focused_element = dict(raw_focused) if isinstance(raw_focused, dict) else None
    raw_ui = shot.get("ui_elements") if isinstance(shot.get("ui_elements"), list) else shot.get("elements")
    raw_elements: list = raw_ui if isinstance(raw_ui, list) else []
    clean_elements: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    has_explicit_indices = any(
        isinstance(e, dict) and isinstance(e.get("index"), int) and not isinstance(e.get("index"), bool)
        for e in raw_elements
    )
    for fallback_idx, elem in enumerate(raw_elements):
        if not isinstance(elem, dict):
            continue
        try:
            cx = int(elem["x"])
            cy = int(elem["y"])
        except (KeyError, TypeError, ValueError):
            continue
        raw_idx = elem.get("index")
        if isinstance(raw_idx, int) and not isinstance(raw_idx, bool):
            elem_index = raw_idx
        elif has_explicit_indices:
            # Reject/skip malformed unindexed element when payload uses authoritative desktop indices.
            continue
        else:
            elem_index = fallback_idx
        if elem_index in seen_indices:
            # Drop duplicate index so by_idx and find_element() always resolve the exact same element.
            continue
        seen_indices.add(elem_index)
        item: dict[str, Any] = {
            "index": elem_index,
            "role": str(elem.get("role") or "")[:32],
            "name": str(elem.get("name") or "")[:64],
            "value": str(elem.get("value") or "")[:60],
            "x": cx,
            "y": cy,
            "focused": bool(elem.get("focused")),
        }
        if elem.get("is_password"):
            item["is_password"] = True
        if elem.get("width") is not None and elem.get("height") is not None:
            with suppress(TypeError, ValueError):
                item["width"] = int(elem["width"])
                item["height"] = int(elem["height"])
        clean_elements.append(item)
    conn.last_ui_elements = [dict(item) for item in clean_elements]
    conn.last_focused_element = dict(focused_element) if isinstance(focused_element, dict) else None
    model_elements = [
        {
            "index": item["index"],
            "role": item["role"],
            "name": item["name"],
            **({"value": item["value"]} if item.get("value") else {}),
            **({"focused": True} if item.get("focused") else {}),
        }
        for item in clean_elements
    ]
    captured_at = _utc_now()
    if decoded_bytes is None and frame_sig is None:
        raw_bytes, next_sig = _decode_and_sign_image(b64, active_window, focused_element)
    else:
        raw_bytes, next_sig = decoded_bytes, (frame_sig or "")
    if raw_bytes is not None:
        conn.last_screenshot = {
            "bytes": raw_bytes,
            "mime_type": mime,
            "image_width": img_w,
            "image_height": img_h,
            "screen_width": scr_w,
            "screen_height": scr_h,
            "active_window": active_window,
            "captured_at": captured_at,
        }
    prev_sig = getattr(conn, "last_frame_sig", "") or ""
    screen_changed: bool | None = (next_sig != prev_sig) if (prev_sig and next_sig) else None
    if next_sig:
        conn.last_frame_sig = next_sig
    password_fields_redacted = int(shot.get("password_fields_redacted") or 0)
    privacy_windows_redacted = int(shot.get("privacy_windows_redacted") or 0)
    raw_pgs = str(shot.get("privacy_guard_status") or "").strip().lower()
    if raw_pgs in {"ok", "redacted", "unavailable"}:
        privacy_guard_status = raw_pgs
    elif password_fields_redacted > 0 or privacy_windows_redacted > 0:
        privacy_guard_status = "redacted"
    else:
        privacy_guard_status = "ok"
    observation_id = str(shot.get("observation_id") or "").strip() or f"obs_{uuid4().hex[:16]}"
    obs_window = {
        "app": str(active_window.get("app") or "").strip(),
        "process": str(active_window.get("process") or "").strip(),
        "title": str(active_window.get("title") or "").strip(),
    }
    conn.last_observation_window = obs_window
    snapshot = ObservationSnapshot(
        observation_id=observation_id,
        node_id=conn.node_id,
        connection_generation=int(getattr(conn, "connection_generation", 0) or 0),
        captured_at=captured_at,
        active_window=dict(obs_window),
        focused_element=dict(focused_element) if focused_element is not None else None,
        screen_width=scr_w,
        screen_height=scr_h,
        image_width=img_w,
        image_height=img_h,
        som_annotated=som_annotated,
        privacy_guard_status=privacy_guard_status,
        ui_elements=tuple(dict(item) for item in clean_elements),
    )
    if hasattr(conn, "record_observation"):
        conn.record_observation(snapshot)
    else:
        conn.last_observation_id = observation_id
    vision_b64 = som_b64 or b64
    vision_mime = som_mime if som_b64 else mime
    if vision_b64:
        conn.last_som_screenshot = {
            "data_url": f"data:{vision_mime};base64,{vision_b64}",
            "width": img_w,
            "height": img_h,
            "screen_width": scr_w,
            "screen_height": scr_h,
            "som_annotated": som_annotated,
            "captured_at": captured_at,
            "observation_id": observation_id,
        }
    else:
        conn.last_som_screenshot = None
    out_ingested = {
        "active_window": active_window,
        "focused_element": focused_element,
        "observation_id": observation_id,
        "privacy_guard_status": privacy_guard_status,
        "screen": {"width": scr_w, "height": scr_h},
        "image": {"width": img_w, "height": img_h, "mime_type": mime},
        "captured_at": captured_at,
        "som_annotated": som_annotated,
        **({"privacy_windows_redacted": privacy_windows_redacted} if privacy_windows_redacted > 0 else {}),
        "screenshot_url": f"/api/desktop/nodes/{conn.node_id}/screenshot",
        "ui_elements": model_elements,
        "_vision_b64": vision_b64,
        "_vision_mime": vision_mime,
    }
    if screen_changed is not None:
        out_ingested["screen_changed"] = screen_changed
    if password_fields_redacted > 0:
        out_ingested["password_fields_redacted"] = password_fields_redacted
    return out_ingested


async def _ingest_screenshot_payload_async(conn: DesktopNodeConnection, raw_shot: dict) -> dict:
    """Offload base64 decode & PIL thumbnail signature to a worker thread before updating conn."""
    shot = raw_shot if isinstance(raw_shot, dict) else {}
    b64 = shot.get("image_base64") or ""
    active_window = shot.get("active_window") if isinstance(shot.get("active_window"), dict) else {}
    raw_focused = shot.get("focused_element")
    focused_element = raw_focused if isinstance(raw_focused, dict) else None
    raw_bytes, frame_sig = await asyncio.to_thread(_decode_and_sign_image, b64, active_window, focused_element)
    return _ingest_screenshot_payload(conn, shot, decoded_bytes=raw_bytes, frame_sig=frame_sig)


class DesktopHub:
    """Manages cross-platform Windows/macOS Desktop Nodes connected over WebSocket."""

    def __init__(
        self,
        path: Path = ROOT / "data" / "desktop_nodes.json",
        port: int = 8003,
        public_origin: str = "",
        public_base_path: str = "",
        lan_host_getter=None,
        settings_getter=None,
    ):
        self.path = path
        self.port = port
        self.public_origin = public_origin.rstrip("/")
        self.public_base_path = public_base_path.rstrip("/")
        self.lan_host_getter = lan_host_getter
        self.settings_getter = settings_getter
        self.lock = asyncio.Lock()
        self.gateway_token: str = ""
        self.default_node_id: str = ""
        self.saved_nodes: dict[str, dict] = {}
        self.active: dict[str, DesktopNodeConnection] = {}
        self._next_generation: int = 0
        self.last_error: str | None = None
        self.error_logger: Callable[..., None] | None = None
        self.on_mode_off: Callable[[str], None] | None = None
        self.on_approval_decision: Callable[..., Any] | None = None
        self._vision_client: httpx.AsyncClient | None = None
        self._load()

    def _dispatch_approval_decision(self, approval_id: str, decision: str, *, source_node_id: str = "") -> None:
        cb = self.on_approval_decision
        if cb is None:
            return
        try:
            try:
                res = cb(approval_id, decision, source_node_id=source_node_id)
            except TypeError:
                res = cb(approval_id, decision)
            if asyncio.iscoroutine(res):
                with suppress(RuntimeError):
                    asyncio.get_running_loop().create_task(res)
        except Exception:
            logger.exception("desktop_bubble_approval_dispatch_failed approval_id=%s", approval_id)

    async def send_bubble(
        self,
        *,
        kind: str,
        text: str,
        approval_id: str = "",
        ttl_ms: int = 5500,
        node_id: str | None = None,
    ) -> int:
        """Push a lightweight on-demand bubble to the targeted node (never broadcasts if target offline)."""
        clean_text = (text or "").strip()[:280]
        if not clean_text and kind != "confirm":
            return 0
        payload = {
            "type": "bubble",
            "kind": "confirm" if kind == "confirm" else "reply",
            "text": clean_text,
            "approval_id": str(approval_id or "").strip(),
            "ttl_ms": max(1500, min(int(ttl_ms), 30000)),
        }
        if node_id:
            target = self.active.get(node_id)
            if target is None:
                return 0
            targets = [target]
        else:
            targets = list(self.active.values())
        sent = 0
        for conn in targets:
            with suppress(Exception):
                await conn.ws.send_json(payload)
                sent += 1
        return sent

    async def clear_bubble(self, *, approval_id: str = "", node_id: str | None = None) -> int:
        """Dismiss any active bubble on the targeted node (never broadcasts if target offline)."""
        payload = {"type": "bubble_clear", "approval_id": str(approval_id or "").strip()}
        if node_id:
            target = self.active.get(node_id)
            if target is None:
                return 0
            targets = [target]
        else:
            targets = list(self.active.values())
        sent = 0
        for conn in targets:
            with suppress(Exception):
                await conn.ws.send_json(payload)
                sent += 1
        return sent

    def _notify_mode_off(self, conn: DesktopNodeConnection, *, push_to_node: bool = False) -> None:
        cb = self.on_mode_off
        if cb is not None:
            with suppress(Exception):
                cb(conn.node_id)
        if push_to_node:
            async def _push() -> None:
                with suppress(Exception):
                    await conn.ws.send_json({"type": "set_mode", "mode": "off"})
            with suppress(RuntimeError):
                asyncio.get_running_loop().create_task(_push())

    def record_error(self, code: str, message: str, *, detail: dict | None = None) -> None:
        cb = self.error_logger
        if cb is not None:
            with suppress(Exception):
                cb("desktop", code, message, detail=detail)

    def _load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.gateway_token = str(data.get("gateway_token") or "").strip()
                self.default_node_id = str(data.get("default_node_id") or "").strip()
                raw_nodes = data.get("nodes") or {}
                if isinstance(raw_nodes, dict):
                    self.saved_nodes = {
                        str(k): v for k, v in raw_nodes.items() if isinstance(v, dict)
                    }
            except (OSError, ValueError, TypeError):
                logger.warning("desktop_nodes.json 无法读取，将在新配置写入后重建。")
        if not self.gateway_token:
            self.gateway_token = secrets.token_urlsafe(24)
            self._persist()

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.path.parent,
                prefix="desktop-nodes-", suffix=".tmp", delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                json.dump(
                    {
                        "gateway_token": self.gateway_token,
                        "default_node_id": self.default_node_id,
                        "nodes": self.saved_nodes,
                    },
                    handle,
                    ensure_ascii=False,
                    indent=2,
                )
                handle.flush()
                os.fsync(handle.fileno())
            with suppress(OSError):
                os.chmod(temp_path, 0o600)
            os.replace(temp_path, self.path)
        except OSError:
            logger.warning("desktop_nodes.json 持久化失败。")
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    @property
    def websocket_url(self) -> str:
        if self.public_origin:
            parts = urlsplit(self.public_origin)
            return f"wss://{parts.netloc}{self.public_base_path}/desktop/v1/"
        host = ""
        if self.lan_host_getter is not None:
            with suppress(Exception):
                host = str(self.lan_host_getter() or "").strip()
        if not host:
            host = _detect_lan_ip()
        return f"ws://{host}:{self.port}/desktop/v1/"

    def authorized(self, token: str) -> bool:
        expected = self.gateway_token
        return bool(expected and token and secrets.compare_digest(token.encode("utf-8"), expected.encode("utf-8")))

    async def rotate_token(self) -> dict:
        async with self.lock:
            self.gateway_token = secrets.token_urlsafe(24)
            self._persist()
            for conn in list(self.active.values()):
                with suppress(Exception):
                    await conn.ws.close(code=4002)
            return self.public()

    async def set_default_node(self, node_id: str) -> dict:
        async with self.lock:
            clean = (node_id or "").strip()
            if clean and clean not in self.saved_nodes and clean not in self.active:
                raise ProviderError(404, "desktop_node_not_found", "指定的电脑节点不存在。")
            self.default_node_id = clean
            self._persist()
            return self.public()

    async def delete_node(self, node_id: str) -> dict:
        async with self.lock:
            clean = (node_id or "").strip()
            if clean in self.active:
                conn = self.active.pop(clean)
                with suppress(Exception):
                    await conn.ws.close(code=4003)
            self.saved_nodes.pop(clean, None)
            if self.default_node_id == clean:
                self.default_node_id = next(iter(self.active), "") or next(iter(self.saved_nodes), "")
            self._persist()
            return self.public()

    def list_nodes(self) -> list[dict]:
        seen = set()
        items = []
        for node_id, conn in self.active.items():
            seen.add(node_id)
            item = conn.public()
            item["is_default"] = node_id == self.default_node_id
            items.append(item)
        for node_id, meta in self.saved_nodes.items():
            if node_id in seen:
                continue
            items.append({
                "node_id": node_id,
                "name": meta.get("name") or node_id,
                "os": meta.get("os") or "unknown",
                "hostname": meta.get("hostname") or "",
                "arch": meta.get("arch") or "",
                "capabilities": list(meta.get("capabilities") or []),
                "screen": dict(meta.get("screen") or {}),
                "online": False,
                "control_mode": "off",
                "paused": False,
                "connected_at": meta.get("connected_at"),
                "last_seen_at": meta.get("last_seen_at"),
                "has_screenshot": False,
                "screenshot_captured_at": None,
                "is_default": node_id == self.default_node_id,
            })
        items.sort(key=lambda item: (not item["online"], not item["is_default"], item["name"]))
        return items

    def public(self) -> dict:
        ws_url = self.websocket_url
        return {
            "websocket_url": ws_url,
            "gateway_token": self.gateway_token,
            "default_node_id": self.default_node_id,
            "online_count": len(self.active),
            "nodes": self.list_nodes(),
            "last_error": self.last_error,
            "commands": {
                "macos": f'python3 -m desktop_node --server "{ws_url}" --token "{self.gateway_token}"',
                "windows": f'python -m desktop_node --server "{ws_url}" --token "{self.gateway_token}"',
            },
        }

    def resolve_node(self, node_id: str | None = None) -> DesktopNodeConnection:
        target = (node_id or "").strip()
        if target:
            if target in self.active:
                return self.active[target]
            lowered = target.lower()
            matches = [
                conn for conn in self.active.values()
                if lowered in conn.node_id.lower()
                or lowered in conn.name.lower()
                or lowered == conn.os_name.lower()
                or (lowered in {"mac", "macos", "osx", "苹果", "苹果电脑"} and conn.os_name.lower() == "macos")
                or (lowered in {"win", "windows", "pc", "台式机"} and conn.os_name.lower() == "windows")
                or (conn.hostname and lowered in conn.hostname.lower())
            ]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                names = ", ".join(f"{m.name}({m.node_id})" for m in matches)
                raise ProviderError(409, "desktop_node_ambiguous", f"匹配到多个在线电脑节点：{names}，请指定具体 node_id。")
            online = ", ".join(f"{c.name}({c.node_id})" for c in self.active.values()) or "无"
            raise ProviderError(409, "desktop_offline", f"未找到在线节点 {target}；当前在线电脑：{online}。")
        def _is_controllable(conn: DesktopNodeConnection) -> bool:
            check = getattr(conn, "check_idle_timeout", None)
            if callable(check):
                check()
            mode = normalize_control_mode(getattr(conn, "control_mode", "auto"), default="auto")
            return mode != "off" and not bool(getattr(conn, "paused", False))

        if self.default_node_id and self.default_node_id in self.active:
            default_conn = self.active[self.default_node_id]
            if len(self.active) == 1 or _is_controllable(default_conn):
                return default_conn
            controllable = [c for c in self.active.values() if _is_controllable(c)]
            if len(controllable) == 1:
                return controllable[0]
            return default_conn
        if len(self.active) == 1:
            return next(iter(self.active.values()))
        if len(self.active) > 1:
            controllable = [c for c in self.active.values() if _is_controllable(c)]
            if len(controllable) == 1:
                return controllable[0]
            names = ", ".join(f"{c.name}({c.node_id})" for c in self.active.values())
            raise ProviderError(409, "desktop_node_ambiguous", f"当前同时在线多台电脑（{names}），请指明要操作哪一台或在终端节点中设为默认。")
        raise ProviderError(409, "desktop_offline", "目前没有在线的个人电脑节点；请先在 Windows 或 Mac 上启动 desktop_node 连接。")

    def get_control_mode(self, node_id: str | None = None) -> str | None:
        if not self.active:
            return None
        try:
            conn = self.resolve_node(node_id)
        except ProviderError:
            candidates = list(self.active.values())
            conn = candidates[0]
            for item in candidates:
                check_item = getattr(item, "check_idle_timeout", None)
                if callable(check_item):
                    check_item()
                if normalize_control_mode(getattr(item, "control_mode", "auto"), default="auto") != "off":
                    conn = item
                    break
        check = getattr(conn, "check_idle_timeout", None)
        if callable(check):
            check()
        return normalize_control_mode(getattr(conn, "control_mode", "auto"), default="auto")

    async def set_control_mode(self, mode: str, node_id: str | None = None) -> dict:
        normalized = normalize_control_mode(mode, default="")
        if not normalized:
            raise ProviderError(422, "invalid_control_mode", "操控模式仅支持 off、confirm 或 auto。")
        conn = self.resolve_node(node_id)
        conn.set_control_mode(normalized)
        if normalized == "off":
            self._notify_mode_off(conn, push_to_node=False)
        with suppress(Exception):
            await conn.ws.send_json({"type": "set_mode", "mode": normalized})
            if normalized == "off":
                await conn.ws.send_json({"type": "abort"})
        return {
            "ok": True,
            "node_id": conn.node_id,
            "control_mode": conn.control_mode,
            "desktop_control_mode": self.get_control_mode(),
        }

    def is_paused(self, node_id: str | None = None) -> bool:
        if not self.active:
            return False
        try:
            conn = self.resolve_node(node_id)
        except ProviderError:
            conn = next(iter(self.active.values()))
        return bool(getattr(conn, "paused", False))

    async def set_paused(self, paused: bool, node_id: str | None = None) -> dict:
        conn = self.resolve_node(node_id)
        desired = bool(paused)
        if desired:
            conn.bump_exec_epoch()
            conn.set_paused(True)
        try:
            await conn.ws.send_json({
                "type": "pause_state",
                "paused": desired,
                "exec_epoch": conn.exec_epoch,
                "connection_generation": conn.connection_generation,
            })
        except Exception as exc:
            msg = f"无法将{'暂停' if desired else '恢复'}指令送达电脑节点 {conn.name}，请在本机双击 Esc 或点击托盘暂停。"
            self.record_error("desktop_pause_failed", msg, detail={"node_id": conn.node_id, "err": type(exc).__name__})
            raise ProviderError(502, "desktop_pause_failed", msg) from None
        state = conn.set_paused(desired)
        return {
            "ok": True,
            "node_id": conn.node_id,
            "paused": state,
            "exec_epoch": conn.exec_epoch,
            "connection_generation": conn.connection_generation,
        }

    def check_sensitive_guardrail(self, *, target: str = "", node_id: str | None = None) -> str:
        app_name = ""
        title = ""
        if self.active:
            conn = self.resolve_node(node_id)
            win_getter = getattr(conn, "active_window_info", None)
            win = win_getter() if callable(win_getter) else {}
            if isinstance(win, dict):
                app_name = str(win.get("app") or win.get("process") or "")
                title = str(win.get("title") or "")
        return match_sensitive_app(app_name=app_name, window_title=title, target=target)

    def action_context(
        self,
        *,
        node_id: str | None = None,
        element_index: int | None = None,
        step_indices: list[int] | None = None,
        observation_id: str | None = None,
    ) -> dict:
        """Return node metadata, active window, focused element, and matched UI elements for risk checks."""
        ctx: dict[str, Any] = {
            "node_id": "",
            "connection_generation": 0,
            "observation_id": "",
            "active_window": {},
            "focused_element": None,
            "os_name": "",
            "element_label": "",
            "element_role": "",
            "element_rect": None,
            "step_elements": {},
        }
        if not self.active:
            return ctx
        conn = self.resolve_node(node_id)
        ctx["node_id"] = str(getattr(conn, "node_id", "") or "")
        ctx["connection_generation"] = int(getattr(conn, "connection_generation", 0) or 0)
        ctx["os_name"] = str(getattr(conn, "os_name", "") or "")
        obs: ObservationSnapshot | None = None
        req_obs_id = (observation_id or "").strip()
        if req_obs_id and hasattr(conn, "get_observation"):
            obs = conn.get_observation(req_obs_id)
        elif getattr(conn, "last_observation_id", "") and hasattr(conn, "get_observation"):
            obs = conn.get_observation(conn.last_observation_id)
        if obs is not None:
            ctx["observation_id"] = obs.observation_id
            ctx["active_window"] = dict(obs.active_window)
            ctx["focused_element"] = dict(obs.focused_element) if isinstance(obs.focused_element, dict) else None
        else:
            ctx["observation_id"] = str(getattr(conn, "last_observation_id", "") or "")
            win_getter = getattr(conn, "active_window_info", None)
            win = win_getter() if callable(win_getter) else {}
            if isinstance(win, dict):
                ctx["active_window"] = dict(win)
            foc = getattr(conn, "last_focused_element", None)
            if isinstance(foc, dict):
                ctx["focused_element"] = dict(foc)

        wanted_indices: list[int] = []
        if element_index is not None:
            wanted_indices.append(int(element_index))
        if step_indices:
            for idx in step_indices:
                if isinstance(idx, int) and idx not in wanted_indices:
                    wanted_indices.append(idx)

        if wanted_indices:
            elements: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None
            if obs is not None:
                elements = obs.ui_elements
            else:
                elements = getattr(conn, "last_ui_elements", None)
                if not isinstance(elements, list) or not elements:
                    shot = getattr(conn, "last_screenshot", None)
                    elements = shot.get("ui_elements") if isinstance(shot, dict) else None
            if isinstance(elements, (list, tuple)):
                by_idx = {
                    int(el["index"]): dict(el)
                    for el in elements
                    if isinstance(el, dict) and isinstance(el.get("index"), int)
                }
                for idx in wanted_indices:
                    matched = by_idx.get(idx)
                    if matched is not None:
                        ctx["step_elements"][idx] = matched
                if element_index is not None and int(element_index) in by_idx:
                    el = by_idx[int(element_index)]
                    ctx["element_label"] = str(
                        el.get("name") or el.get("title") or el.get("value") or el.get("description") or ""
                    ).strip()
                    ctx["element_role"] = str(el.get("role") or el.get("control_type") or "").strip()
                    if el.get("x") is not None and el.get("y") is not None:
                        rect: dict[str, int] = {"x": int(el["x"]), "y": int(el["y"])}
                        if el.get("width") is not None and el.get("height") is not None:
                            rect["width"] = int(el["width"])
                            rect["height"] = int(el["height"])
                        ctx["element_rect"] = rect
        return ctx

    async def stop_control(self, node_id: str | None = None) -> dict[str, Any]:
        """Explicitly abort active/queued desktop operations and report delivery truthfully."""
        if node_id:
            conn = self.active.get(node_id)
            if conn is None:
                return {
                    "ok": True,
                    "stopped": False,
                    "aborted_nodes": 0,
                    "failed_nodes": 1,
                    "message": f"未确认送达停止指令：节点 {node_id} 当前离线，请在本机双击 Esc 或点击托盘暂停。",
                }
            targets = [conn]
        else:
            targets = list(self.active.values())
        if not targets:
            return {
                "ok": True,
                "stopped": False,
                "aborted_nodes": 0,
                "failed_nodes": 0,
                "message": "当前没有在线的电脑节点，如本机仍在执行请双击 Esc 或点击托盘暂停。",
            }
        aborted_nodes = 0
        failed_nodes = 0
        for conn in targets:
            if hasattr(conn, "_abort_seq"):
                conn._abort_seq += 1
            if hasattr(conn, "bump_exec_epoch"):
                conn.bump_exec_epoch()
            pending_actions = getattr(conn, "pending_actions", {}) or {}
            mutated_in_flight = False
            for req_id, future in list(conn.pending.items()):
                if not future.done():
                    act = pending_actions.get(req_id, "")
                    if act in _MUTATING_RPC_ACTIONS:
                        mutated_in_flight = True
                        future.set_exception(ProviderError(
                            409,
                            "uncertain_outcome",
                            f"用户中止时写操作 {act} 已在途发送，结果未知（可能已在目标电脑生效）。"
                            "禁止直接重发同一操作，请先调用 desktop_inspect_screen 核实当前画面。",
                        ))
                    else:
                        future.set_exception(ProviderError(409, "desktop_aborted", "用户已中止当前电脑操作。"))
            conn.pending.clear()
            if hasattr(conn, "pending_actions"):
                conn.pending_actions.clear()
            if mutated_in_flight and hasattr(conn, "invalidate_observations"):
                conn.invalidate_observations()
            if hasattr(conn, "pause_event"):
                conn.pause_event.set()
            try:
                await conn.ws.send_json({
                    "type": "abort",
                    "exec_epoch": getattr(conn, "exec_epoch", 0),
                    "connection_generation": getattr(conn, "connection_generation", 0),
                })
                aborted_nodes += 1
            except Exception as exc:
                failed_nodes += 1
                self.record_error(
                    "desktop_abort_failed",
                    f"停止指令未送达节点 {conn.name}",
                    detail={"node_id": conn.node_id, "err": type(exc).__name__},
                )
        stopped = aborted_nodes > 0 and failed_nodes == 0
        return {
            "ok": True,
            "stopped": stopped,
            "aborted_nodes": aborted_nodes,
            "failed_nodes": failed_nodes,
            "message": (
                "已向桌面节点送达停止指令。"
                if stopped else
                "未能确认所有电脑节点已收到停止指令，请在本机双击 Esc 或点击托盘暂停。"
            ),
        }

    async def abort_all(self) -> int:
        aborted = 0
        for conn in list(self.active.values()):
            # Bump abort sequence and exec_epoch and fail pending futures BEFORE waking pause_event
            # so a paused RPC raises desktop_aborted instead of proceeding to send a stray click.
            if hasattr(conn, "_abort_seq"):
                conn._abort_seq += 1
            if hasattr(conn, "bump_exec_epoch"):
                conn.bump_exec_epoch()
            pending_actions = getattr(conn, "pending_actions", {}) or {}
            mutated_in_flight = False
            for req_id, future in list(conn.pending.items()):
                if not future.done():
                    act = pending_actions.get(req_id, "")
                    if act in _MUTATING_RPC_ACTIONS:
                        mutated_in_flight = True
                        future.set_exception(ProviderError(
                            409,
                            "uncertain_outcome",
                            f"用户中止时写操作 {act} 已在途发送，结果未知（可能已在目标电脑生效）。"
                            "禁止直接重发同一操作，请先调用 desktop_inspect_screen 核实当前画面。",
                        ))
                    else:
                        future.set_exception(ProviderError(409, "desktop_aborted", "用户已中止当前电脑操作。"))
                    aborted += 1
            conn.pending.clear()
            if hasattr(conn, "pending_actions"):
                conn.pending_actions.clear()
            if mutated_in_flight and hasattr(conn, "invalidate_observations"):
                conn.invalidate_observations()
            if hasattr(conn, "pause_event"):
                conn.pause_event.set()
            with suppress(Exception):
                await conn.ws.send_json({
                    "type": "abort",
                    "exec_epoch": getattr(conn, "exec_epoch", 0),
                    "connection_generation": getattr(conn, "connection_generation", 0),
                })
                aborted += 1
        return aborted

    async def disconnect(self) -> None:
        for conn in list(self.active.values()):
            conn.close()
            with suppress(Exception):
                await conn.ws.close(code=1001)
        self.active.clear()
        if self._vision_client is not None and not self._vision_client.is_closed:
            await self._vision_client.aclose()
        self._vision_client = None

    def ingest_after_screenshot(self, conn: DesktopNodeConnection, raw_shot: dict) -> dict:
        """Ingest a post-action screenshot payload and return metadata without raw base64."""
        ingested = _ingest_screenshot_payload(conn, raw_shot)
        ingested.pop("_vision_b64", None)
        ingested.pop("_vision_mime", None)
        return ingested

    async def ingest_after_screenshot_async(self, conn: DesktopNodeConnection, raw_shot: dict) -> dict:
        """Async version offloading image decode/resize to worker thread."""
        ingested = await _ingest_screenshot_payload_async(conn, raw_shot)
        ingested.pop("_vision_b64", None)
        ingested.pop("_vision_mime", None)
        return ingested

    async def inspect_screen(
        self,
        node_id: str | None = None,
        question: str = "",
        analyze_vision: bool = True,
        include_som: bool = True,
    ) -> dict:
        conn = self.resolve_node(node_id)
        shot = await conn.rpc(
            "screenshot",
            {"max_width": 1024, "max_height": 640, "quality": 65, "som": include_som},
            timeout=25.0,
        )
        ingested = await _ingest_screenshot_payload_async(conn, shot)
        vision_b64 = ingested.pop("_vision_b64", "")
        vision_mime = ingested.pop("_vision_mime", "image/jpeg")
        clean_elements = ingested.pop("ui_elements", [])
        img_w = ingested["image"]["width"]
        img_h = ingested["image"]["height"]
        scr_w = ingested["screen"]["width"]
        scr_h = ingested["screen"]["height"]
        out: dict = {
            "node_id": conn.node_id,
            "node_name": conn.name,
            "os": conn.os_name,
            **ingested,
        }
        if clean_elements:
            out["ui_elements"] = clean_elements
            out["targeting_hint"] = "优先传 element_index"
        clean_q = (question or "").strip()
        if analyze_vision and vision_b64 and clean_q:
            vision = await self._analyze_screenshot(
                b64=vision_b64, mime=vision_mime, question=clean_q,
                img_w=img_w, img_h=img_h, scr_w=scr_w, scr_h=scr_h, os_name=conn.os_name,
            )
            out.update(vision)
        return out

    def latest_vision_frame(self, node_id: str | None) -> dict | None:
        if not node_id:
            return None
        conn = self.active.get(node_id)
        if conn is None or not conn.last_som_screenshot:
            return None
        return dict(conn.last_som_screenshot)

    def _get_vision_client(self) -> httpx.AsyncClient:
        if self._vision_client is None or self._vision_client.is_closed:
            self._vision_client = httpx.AsyncClient(timeout=25.0, trust_env=False, follow_redirects=False)
        return self._vision_client

    async def _analyze_screenshot(
        self, *, b64: str, mime: str, question: str,
        img_w: int, img_h: int, scr_w: int, scr_h: int, os_name: str,
    ) -> dict:
        settings: Settings | None = self.settings_getter() if self.settings_getter is not None else None
        if settings is None:
            return {"vision_analysis": None, "vision_note": "未加载模型设置，已返回窗口信息与截图尺寸。"}
        configured_model = (getattr(settings, "desktop_vision_model", "") or "").strip()
        if _has_bailian_key(settings) and (
                settings.voice_mode == "realtime" or not settings.model.strip()
                or (_is_bailian_model_name(configured_model) and "aliyuncs.com" not in settings.base_url.lower())):
            base_url = _bailian_compatible_base_url(settings)
            api_key = settings.rt_api_key.get_secret_value().strip()
            model = configured_model or "qwen3-vl-plus"
        else:
            base_url = settings.base_url.rstrip("/")
            api_key = settings.api_key.get_secret_value().strip()
            model = configured_model or settings.model.strip()
        if not base_url or not api_key or not model:
            return {"vision_analysis": None, "vision_note": "未配置支持视觉的模型接口，已返回窗口信息与截图尺寸。"}
        is_qwen_vl = "qwen" in model.lower()
        coord_guide = (
            "如果需要给出按钮或输入框坐标，请严格使用你原生的 0..1000 归一化坐标系（左上角 [0, 0]，右下角 [1000, 1000]），"
            "以边界框 [x1, y1, x2, y2] 或中心点 [x, y] 格式标注，不要自行换算像素。"
            if is_qwen_vl
            else f"如果需要定位或点击某按钮/输入框，请给出它在图像坐标系（x: 0..{img_w}, y: 0..{img_h}）中的中心点坐标 [x, y]。"
        )
        prompt = (
            f"这是 {os_name} 电脑当前屏幕截图（图像尺寸 {img_w}x{img_h}，逻辑屏幕 {scr_w}x{scr_h}）。\n"
            f"用户/代理观察问题：{question}\n"
            f"请简明准确地描述画面中实际可见的窗口和元素（特别是前景窗口、搜索框、联系人或输入框文字），回答问题；{coord_guide}"
            "只报告截图里真实看到的文字与元素，看不到时明确说明。"
        )
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
            "max_tokens": min(settings.max_tokens or 600, 800),
            "temperature": 0.1,
        }
        try:
            await validate_outbound_url_async(
                f"{base_url}/chat/completions",
                public_mode=bool(getattr(settings, "public_origin", "")),
            )
            client = self._get_vision_client()
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=min(float(settings.timeout_seconds), 25.0),
            )
            if resp.status_code >= 400:
                err_msg = f"当前模型({model})视觉看图返回 HTTP {resp.status_code}，可能不支持图片输入。"
                self.record_error("desktop_vision_http_error", err_msg, detail={"model": model, "status": resp.status_code})
                return {
                    "vision_analysis": None,
                    "vision_error": err_msg,
                }
            data = resp.json()
            choice = (data.get("choices") or [{}])[0]
            content = str(((choice.get("message") or {}).get("content")) or "").strip()
            result: dict = {
                "vision_analysis": content,
                "vision_coord_space": "norm1000" if is_qwen_vl else "image",
            }
            suggested = _extract_vision_screen_coords(
                content, norm_1000=is_qwen_vl, img_w=img_w, img_h=img_h, scr_w=scr_w, scr_h=scr_h,
            )
            if suggested:
                result["suggested_screen_coords"] = suggested
            return result
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as error:
            err_msg = f"屏幕视觉解析请求失败：{type(error).__name__}"
            self.record_error("desktop_vision_error", err_msg, detail={"model": model})
            return {"vision_analysis": None, "vision_error": err_msg}

    def default_coord_space(self) -> str:
        """Infer default coordinate space ('norm1000' vs 'image') from the active vision model."""
        settings: Settings | None = self.settings_getter() if self.settings_getter is not None else None
        if settings is None:
            return "image"
        configured_model = (getattr(settings, "desktop_vision_model", "") or "").strip()
        if _has_bailian_key(settings) and (
                settings.voice_mode == "realtime" or not settings.model.strip()
                or (_is_bailian_model_name(configured_model) and "aliyuncs.com" not in settings.base_url.lower())):
            model = configured_model or "qwen3-vl-plus"
        else:
            model = configured_model or (getattr(settings, "model", "") or "").strip()
        return default_coord_space_for_model(model)

    def resolve_observation(
        self,
        conn: DesktopNodeConnection,
        observation_id: str | None,
        *,
        required: bool = False,
    ) -> ObservationSnapshot | None:
        clean_id = (observation_id or "").strip()
        current_id = str(getattr(conn, "last_observation_id", "") or "").strip()
        if not clean_id:
            if required:
                raise ProviderError(
                    409,
                    "screen_changed",
                    "缺少当前画面对应的 observation_id，请先调用 desktop_inspect_screen 获取最新画面再操作。",
                )
            return None
        if not current_id or clean_id != current_id:
            raise ProviderError(
                409,
                "screen_changed",
                "屏幕画面已变化，原 observation_id 已失效；请重新调用 desktop_inspect_screen 确认最新界面。",
            )
        snap = conn.get_observation(clean_id) if hasattr(conn, "get_observation") else None
        if snap is None:
            raise ProviderError(
                409,
                "screen_changed",
                "目标观察快照已失效，请重新调用 desktop_inspect_screen 确认最新界面。",
            )
        return snap

    def convert_coordinates(
        self,
        conn: DesktopNodeConnection,
        x: int | None,
        y: int | None,
        coord_space: str = "image",
        *,
        observation: ObservationSnapshot | None = None,
    ) -> tuple[int | None, int | None]:
        if x is None or y is None or coord_space == "screen":
            return x, y
        if observation is not None:
            img_w = observation.image_width
            img_h = observation.image_height
            scr_w = observation.screen_width or conn.screen.get("width") or 0
            scr_h = observation.screen_height or conn.screen.get("height") or 0
        else:
            shot = conn.last_screenshot or {}
            img_w = shot.get("image_width") or 0
            img_h = shot.get("image_height") or 0
            scr_w = shot.get("screen_width") or conn.screen.get("width") or 0
            scr_h = shot.get("screen_height") or conn.screen.get("height") or 0
        if coord_space == "norm1000" and scr_w > 0 and scr_h > 0:
            return round(x * scr_w / 1000.0), round(y * scr_h / 1000.0)
        if img_w > 0 and img_h > 0 and scr_w > 0 and scr_h > 0:
            return round(x * scr_w / img_w), round(y * scr_h / img_h)
        return x, y

    def resolve_ui_element(
        self,
        conn: DesktopNodeConnection,
        element_index: int,
        *,
        observation_id: str | None = None,
    ) -> tuple[int, int, dict]:
        if observation_id is not None:
            snap = self.resolve_observation(conn, observation_id, required=True)
            assert snap is not None
            if not snap.ui_elements:
                raise ProviderError(422, "ui_tree_empty", "当前观察未包含控件树，请改用坐标或重新调用 desktop_inspect_screen。")
            matched = snap.find_element(element_index)
            if matched is None:
                raise ProviderError(422, "invalid_element_index", f"控件索引 element_index={element_index} 在当前观察中不存在。")
            return int(matched["x"]), int(matched["y"]), matched
        elements = conn.last_ui_elements or []
        if not elements:
            raise ProviderError(422, "ui_tree_empty", "尚未获取当前窗口控件树或应用未导出控件，请改用坐标或重新调用 desktop_inspect_screen。")
        for elem in elements:
            if isinstance(elem, dict) and elem.get("index") == element_index:
                return int(elem["x"]), int(elem["y"]), dict(elem)
        raise ProviderError(422, "invalid_element_index", f"控件索引 element_index={element_index} 超出当前范围。")

    def mount_routes(self, gateway_app: FastAPI) -> None:
        @gateway_app.websocket("/desktop/v1/")
        @gateway_app.websocket("/desktop/v1")
        async def desktop_ws(ws: WebSocket):
            auth = ws.headers.get("authorization", "")
            token = auth[7:].strip() if auth.startswith("Bearer ") else ws.headers.get("x-desktop-token", "").strip()
            if not self.authorized(token):
                self.last_error = "桌面节点鉴权失败，请检查 Token。"
                self.record_error("desktop_auth_failed", self.last_error)
                await ws.close(code=1008)
                return
            await ws.accept()
            conn: DesktopNodeConnection | None = None
            try:
                raw_hello = await asyncio.wait_for(ws.receive_text(), 10.0)
                if len(raw_hello) > 32768:
                    await ws.close(code=1009)
                    return
                hello = json.loads(raw_hello)
                if not isinstance(hello, dict) or hello.get("type") != "hello":
                    await ws.close(code=1008)
                    return
                raw_id = str(hello.get("node_id") or hello.get("hostname") or "").strip()
                node_id = raw_id[:64] if raw_id else f"node-{uuid4().hex[:8]}"
                name = str(hello.get("name") or hello.get("hostname") or node_id).strip()[:80]
                os_name = str(hello.get("os") or "unknown").strip().lower()[:32]
                hostname = str(hello.get("hostname") or "").strip()[:80]
                arch = str(hello.get("arch") or "").strip()[:32]
                caps = [str(item)[:40] for item in (hello.get("capabilities") or []) if isinstance(item, str)][:24]
                raw_screen = hello.get("screen")
                screen: dict = raw_screen if isinstance(raw_screen, dict) else {}
                control_mode = normalize_control_mode(hello.get("control_mode"), default="auto")
                try:
                    raw_idle = float(hello.get("idle_timeout_seconds") or DESKTOP_CONFIRM_IDLE_SECONDS)
                    idle_timeout = max(30.0, min(raw_idle, 3600.0))
                except (TypeError, ValueError):
                    idle_timeout = DESKTOP_CONFIRM_IDLE_SECONDS
                paused = bool(hello.get("paused", False)) if control_mode != "off" else False
                reported_epoch = int(hello.get("exec_epoch") or 0) if isinstance(hello.get("exec_epoch"), int) else 0
                old_conn: DesktopNodeConnection | None = None
                async with self.lock:
                    self._next_generation += 1
                    gen = self._next_generation
                    old_conn = self.active.get(node_id)
                    base_epoch = max(reported_epoch, (old_conn.exec_epoch + 1) if old_conn is not None else 0)
                    conn = DesktopNodeConnection(
                        ws=ws, hub=self, node_id=node_id, name=name,
                        os_name=os_name, hostname=hostname, arch=arch,
                        capabilities=caps, screen=screen,
                        control_mode=control_mode, idle_timeout_seconds=idle_timeout,
                        paused=paused,
                        connection_generation=gen,
                        exec_epoch=base_epoch,
                    )
                    self.active[node_id] = conn
                    self.saved_nodes[node_id] = {
                        "node_id": node_id,
                        "name": name,
                        "os": os_name,
                        "hostname": hostname,
                        "arch": arch,
                        "capabilities": caps,
                        "screen": screen,
                        "connected_at": conn.connected_at,
                        "last_seen_at": conn.last_seen_at,
                    }
                    if not self.default_node_id:
                        self.default_node_id = node_id
                    self._persist()
                if old_conn is not None and old_conn is not conn:
                    old_conn.close()
                    with suppress(Exception):
                        await old_conn.ws.close(code=4001)
                self.last_error = None
                await ws.send_json({
                    "type": "welcome",
                    "node_id": node_id,
                    "default_node_id": self.default_node_id,
                    "connection_generation": conn.connection_generation,
                    "exec_epoch": conn.exec_epoch,
                    "server_time": _utc_now(),
                })
                logger.info("desktop_node_connected node_id=%s os=%s name=%s", node_id, os_name, name)
                while True:
                    packet = await asyncio.wait_for(ws.receive(), 90.0)
                    if packet["type"] == "websocket.disconnect":
                        break
                    text = packet.get("text")
                    if not text:
                        continue
                    if len(text.encode("utf-8")) > DESKTOP_WS_MAX_BYTES:
                        await ws.close(code=1009)
                        break
                    msg = json.loads(text)
                    if not isinstance(msg, dict):
                        continue
                    reply = conn.handle_message(msg)
                    if reply == "pong":
                        await ws.send_json({"type": "pong", "server_time": _utc_now()})
            except (WebSocketDisconnect, TimeoutError, json.JSONDecodeError, ValueError, RuntimeError) as error:
                logger.info("desktop_node_disconnected node_id=%s reason=%s",
                            conn.node_id if conn else "unknown", type(error).__name__)
            finally:
                if conn is not None:
                    conn.close()
                    async with self.lock:
                        if self.active.get(conn.node_id) is conn:
                            del self.active[conn.node_id]
                            if conn.node_id in self.saved_nodes:
                                self.saved_nodes[conn.node_id]["last_seen_at"] = conn.last_seen_at
                                self._persist()
                with suppress(Exception):
                    await ws.close()


def mount_desktop_admin_routes(app: FastAPI, get_hub, *, public: bool) -> None:
    async def require_local_desktop_admin(request: Request) -> None:
        loopback_client = request.client is not None and request.client.host in {"127.0.0.1", "::1"}
        loopback_host = request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        # The public proxy authenticates itself, not the visitor using it.
        if public or not loopback_client or not loopback_host:
            raise HTTPException(status_code=403, detail={
                "code": "desktop_admin_local_only", "message": "桌面节点管理仅允许本机回环访问。",
            })

    router = APIRouter(prefix="/api/desktop", dependencies=[Depends(require_local_desktop_admin)])

    @router.get("")
    async def desktop_status():
        return get_hub().public()

    @router.post("/token/rotate")
    async def desktop_rotate_token():
        return await get_hub().rotate_token()

    @router.put("/default")
    async def desktop_set_default(body: dict):
        node_id = str(body.get("node_id") or "") if isinstance(body, dict) else ""
        return await get_hub().set_default_node(node_id)

    @router.delete("/nodes/{node_id}")
    async def desktop_delete_node(node_id: str):
        return await get_hub().delete_node(node_id)

    @router.post("/nodes/{node_id}/screenshot")
    async def desktop_refresh_screenshot(node_id: str):
        return await get_hub().inspect_screen(node_id=node_id, question="", analyze_vision=False, include_som=False)

    @router.get("/nodes/{node_id}/screenshot")
    async def desktop_latest_screenshot(node_id: str):
        conn = get_hub().active.get(node_id)
        if conn is None or conn.last_screenshot is None:
            raise HTTPException(status_code=404, detail={"code": "screenshot_missing", "message": "尚无最新屏幕截图。"})
        shot = conn.last_screenshot
        return Response(
            content=shot["bytes"],
            media_type=shot.get("mime_type") or "image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    app.include_router(router)


def supports_native_vision(model_name: str) -> bool:
    """Models supporting multimodal image_url input alongside OpenAI tool calls."""
    lowered = (model_name or "").strip().lower()
    if not lowered:
        return False
    # Magpie routing groups (e.g. group/desktop-vision or custom group with vision/desktop hint)
    if lowered.startswith("group/"):
        return "text-only" not in lowered and "text_only" not in lowered
    base = lowered.rsplit("/", 1)[-1]
    if any(token in base for token in ("vision", "-vl", "_vl")):
        return True
    return base.startswith((
        "qwen3.5",
        "qwen3.8",
        "qwen4",
        "qwen3-vl",
        "qwen2.5-vl",
        "qwen-vl",
        "qvq",
        "deepseek-v4",
        "minimax-m4",
        "hy4-flash",
        "glm-5",
        "kimi-k3",
        "kimi-latest",
        "mimo-v2.6",
        "step-5",
        "doubao-seed-2",
        "gpt-4o",
        "gpt-4.1",
        "gpt-5",
        "o1",
        "o3",
        "o4",
        "gemini",
        "claude-3",
        "claude-4",
    ))


def _is_bailian_model_name(model_name: str) -> bool:
    lowered = (model_name or "").strip().lower()
    # Prefixed gateway IDs (e.g. workbuddy/deepseek-v4.1-flash, group/desktop-vision) stay on user's gateway.
    if "/" in lowered:
        return False
    return lowered.startswith(("qwen", "qvq", "deepseek-v4"))


def _is_loopback_base_url(base_url: str) -> bool:
    lowered = (base_url or "").strip().lower()
    return lowered.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))


def _has_bailian_key(settings: Settings) -> bool:
    return (
        getattr(settings, "rt_provider", "") == "bailian"
        and bool(settings.rt_api_key.get_secret_value().strip())
    )


def _bailian_compatible_base_url(settings: Settings) -> str:
    ws_id = (getattr(settings, "rt_workspace", "") or "").strip()
    return (
        f"https://{ws_id}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
        if ws_id else "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )


def _bailian_planner_copy(config: Settings, model_name: str) -> Settings:
    return config.model_copy(update={
        "voice_mode": "pipeline",
        "provider": "bailian",
        "base_url": _bailian_compatible_base_url(config),
        "api_key": config.rt_api_key,
        "model": model_name,
        "input_price_per_million": None,
        "output_price_per_million": None,
    })


def _same_url_origin(url_a: str, url_b: str) -> bool:
    pa = urlsplit((url_a or "").strip())
    pb = urlsplit((url_b or "").strip())
    if not pa.scheme or not pa.hostname or not pb.scheme or not pb.hostname:
        return False
    port_a = pa.port or (443 if pa.scheme.lower() == "https" else 80 if pa.scheme.lower() == "http" else None)
    port_b = pb.port or (443 if pb.scheme.lower() == "https" else 80 if pb.scheme.lower() == "http" else None)
    return (pa.scheme.lower(), pa.hostname.lower(), port_a) == (pb.scheme.lower(), pb.hostname.lower(), port_b)


def build_desktop_planner_config(config: Settings) -> Settings | None:
    """Returns OpenAI-compatible multimodal/text-model Settings for desktop control, or None to keep default."""
    planner = (getattr(config, "desktop_planner_model", "") or "").strip()
    custom_base_url = (getattr(config, "desktop_planner_base_url", "") or "").strip()
    if custom_base_url and planner:
        from pydantic import SecretStr
        is_local_custom = _is_loopback_base_url(custom_base_url)
        # Never inherit the main text API key across different URL origins!
        if _same_url_origin(custom_base_url, config.base_url) and config.api_key.get_secret_value().strip():
            key = config.api_key
        elif is_local_custom:
            key = SecretStr("local-gateway")
        else:
            key = SecretStr("")
        return config.model_copy(update={
            "voice_mode": "pipeline",
            "provider": "magpie" if is_local_custom else (config.provider or "custom"),
            "base_url": custom_base_url,
            "api_key": key,
            "model": planner,
            "input_price_per_million": None,
            "output_price_per_million": None,
        })
    is_local_gateway = _is_loopback_base_url(config.base_url)
    has_key_or_local = bool(config.api_key.get_secret_value().strip() or is_local_gateway)
    has_text = bool(config.model.strip() and has_key_or_local and config.base_url.strip())
    if _has_bailian_key(config):
        if planner and _is_bailian_model_name(planner) and not is_local_gateway and (
                "aliyuncs.com" not in config.base_url.lower()
                or not has_text
                or config.voice_mode == "realtime"):
            return _bailian_planner_copy(config, planner)
        if not planner and config.voice_mode == "realtime" and (not has_text or not supports_native_vision(config.model)):
            return _bailian_planner_copy(config, "qwen3.5-plus")
    if config.voice_mode != "realtime":
        if not planner or planner == config.model.strip():
            if not has_text and _has_bailian_key(config):
                return _bailian_planner_copy(config, planner or "qwen3.5-plus")
            return None
        if has_key_or_local and config.base_url.strip():
            return config.model_copy(update={"model": planner})
        return _bailian_planner_copy(config, planner) if _has_bailian_key(config) else None
    if has_text or (planner and has_key_or_local and config.base_url.strip()):
        from pydantic import SecretStr
        key = config.api_key if config.api_key.get_secret_value().strip() else (
            SecretStr("local-gateway") if is_local_gateway else config.api_key
        )
        return config.model_copy(update={
            "voice_mode": "pipeline",
            "api_key": key,
            "model": planner or config.model.strip(),
            "input_price_per_million": None,
            "output_price_per_million": None,
        })
    return None


def desktop_planner_uses_direct_vision(config: Settings | None) -> bool:
    """True when desktop turns run directly on a native multimodal vision+tool model."""
    if config is None:
        return False
    planner_cfg = build_desktop_planner_config(config)
    effective = planner_cfg if planner_cfg is not None else config
    if getattr(effective, "voice_mode", "pipeline") == "realtime":
        return False
    return supports_native_vision(getattr(effective, "model", ""))
