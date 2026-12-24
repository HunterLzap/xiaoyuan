"""Lightweight HUD event dispatcher for desktop_node.

When running without an external HUD emitter (standalone CLI or minimal tray companion),
HUD calls degrade quietly to debug logs with zero local compiler or GUI dependencies.
"""
from __future__ import annotations

from collections.abc import Callable
import logging
import threading
from typing import Any

from .platform_base import DesktopRpcError

logger = logging.getLogger("desktop_node.overlay")


class ScreenOverlayHUD:
    """Thin HUD dispatcher keeping the legacy show/schedule_hide/hide/close contract."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        emit: Callable[[dict[str, Any]], None] | None = None,
        native_hud: Any | None = None,
    ):
        self.enabled = bool(enabled)
        self._suppressed = False
        self._emit = emit
        self._native_hud = native_hud
        self._lock = threading.Lock()
        self._hide_timer: threading.Timer | None = None

    def set_suppressed(self, suppressed: bool) -> None:
        """Temporarily suppress top-center HUD visuals while the native voice capsule owns top-center."""
        self._suppressed = bool(suppressed)
        if self._suppressed:
            self.hide()

    def _cancel_timer_locked(self) -> None:
        if self._hide_timer is not None:
            self._hide_timer.cancel()
            self._hide_timer = None

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.enabled or self._suppressed:
            return
        if callable(self._emit):
            try:
                self._emit(payload)
            except Exception as err:
                logger.debug("hud_emit_failed err=%s", type(err).__name__)
        else:
            logger.debug("hud_cli_event %s", payload)

    def confirmation_bubble_rect(self) -> tuple[int, int, int, int] | None:
        """Return active confirmation bubble `(x0, y0, x1, y1)` if visible, else None."""
        native = self._native_hud
        getter = getattr(native, "confirmation_bubble_rect", None) if native is not None else None
        if callable(getter):
            try:
                rect = getter()
                if isinstance(rect, tuple) and len(rect) == 4:
                    return (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
            except Exception:
                return None
        return None

    def mark_approval_terminal(self, approval_id: str) -> None:
        native = self._native_hud
        marker = getattr(native, "mark_approval_terminal", None) if native is not None else None
        if callable(marker):
            try:
                marker(approval_id)
            except Exception:
                pass

    def suspend_for_capture(self, timeout: float = 0.8) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        native = self._native_hud
        suspender = getattr(native, "suspend_for_capture", None) if native is not None else None
        if callable(suspender):
            try:
                saved = suspender(timeout=timeout)
                return saved if isinstance(saved, dict) else None
            except DesktopRpcError:
                raise
            except RuntimeError as err:
                if str(err) == "hud_hide_timeout":
                    raise
                return None
            except Exception:
                return None
        return None

    def restore_after_capture(self, saved_state: dict[str, Any] | None) -> None:
        if not self.enabled or not saved_state:
            return
        native = self._native_hud
        restorer = getattr(native, "restore_after_capture", None) if native is not None else None
        if callable(restorer):
            try:
                restorer(saved_state)
            except Exception:
                pass

    def show(
        self,
        title: str,
        detail: str = "",
        *,
        tone: str = "active",
        rect: list[float] | None = None,
    ) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._cancel_timer_locked()
        label = (title or "").strip() or ("已暂停" if tone == "paused" else "正在操作")
        payload: dict[str, Any] = {
            "event": "hud",
            "op": "point" if rect else "status",
            "label": label,
            "tone": tone,
        }
        if rect and len(rect) == 4:
            payload["rect"] = [float(v) for v in rect]
        self._send(payload)

    def schedule_hide(self, delay_seconds: float = 4.5) -> None:
        if not self.enabled:
            return
        delay = max(0.2, float(delay_seconds))
        with self._lock:
            self._cancel_timer_locked()
            timer = threading.Timer(delay, self.hide)
            timer.daemon = True
            self._hide_timer = timer
            timer.start()

    def show_bubble(
        self,
        *,
        kind: str = "reply",
        text: str = "",
        approval_id: str = "",
        ttl_ms: int = 5500,
    ) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._cancel_timer_locked()
        self._send({
            "event": "hud",
            "op": "bubble",
            "kind": "confirm" if kind == "confirm" else "reply",
            "text": (text or "").strip()[:280],
            "approval_id": str(approval_id or "").strip(),
            "ttl_ms": max(1500, min(int(ttl_ms), 30000)),
        })

    def clear_bubble(self, approval_id: str = "") -> None:
        if approval_id:
            self.mark_approval_terminal(approval_id)
        if not self.enabled:
            return
        self._send({
            "event": "hud",
            "op": "bubble_clear",
            "approval_id": str(approval_id or "").strip(),
        })

    def hide(self) -> None:
        with self._lock:
            self._cancel_timer_locked()
        self._send({"event": "hud", "op": "hide", "label": "", "tone": "idle"})

    def close(self) -> None:
        self.hide()
