"""Minimal NDJSON HUD channel for desktop_node (rendered natively by Tauri shell).

When running under the Tauri desktop shell, `hud_emit` forwards `{"event":"hud",...}`
lines over stdout NDJSON to `hud.rs`. When running standalone via CLI without an
emitter, HUD calls degrade quietly to debug logs with zero local compiler or GUI
dependencies.
"""
from __future__ import annotations

from collections.abc import Callable
import logging
import threading
from typing import Any

logger = logging.getLogger("desktop_node.overlay")


class ScreenOverlayHUD:
    """Thin HUD dispatcher keeping the legacy show/schedule_hide/hide/close contract."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        emit: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.enabled = bool(enabled)
        self._emit = emit
        self._lock = threading.Lock()
        self._hide_timer: threading.Timer | None = None

    def _cancel_timer_locked(self) -> None:
        if self._hide_timer is not None:
            self._hide_timer.cancel()
            self._hide_timer = None

    def _send(self, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        if callable(self._emit):
            try:
                self._emit(payload)
            except Exception as err:
                logger.debug("hud_emit_failed err=%s", type(err).__name__)
        else:
            logger.debug("hud_cli_event %s", payload)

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

    def hide(self) -> None:
        with self._lock:
            self._cancel_timer_locked()
        self._send({"event": "hud", "op": "hide", "label": "", "tone": "idle"})

    def close(self) -> None:
        self.hide()
