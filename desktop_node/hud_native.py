"""Minimal Skydive-style top-center ambient icon and on-demand bubble overlay.

Design:
- Invisible while idle.
- During desktop actions, floats a tiny cat-head icon centered at the top of the screen
  (non-activating, excluded from screen capture so the vision model never sees it).
- Clicking the icon toggles pause / resume immediately.
- Shows a compact bubble directly below the icon ONLY for:
  1. High-risk confirmation (two buttons: 允许 / 拒绝)
  2. Model clarification or final task reply (auto-hides with the icon after ttl_ms)
"""
from __future__ import annotations

from collections.abc import Callable
import ctypes
import logging
import queue
import sys
import threading
from typing import Any

logger = logging.getLogger("desktop_node.hud_native")

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011


def _apply_windows_overlay_flags(tk_win) -> None:
    if sys.platform != "win32":
        return
    try:
        tk_win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(tk_win.winfo_id()) or tk_win.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(
            hwnd, _GWL_EXSTYLE, style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW
        )
        # Exclude overlay from screenshots (Win10 2004+ / Win11); silently ignored on older builds.
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, _WDA_EXCLUDEFROMCAPTURE)
    except Exception as err:
        logger.debug("win32_overlay_flags_skipped err=%s", type(err).__name__)


class NativeTopBarHUD:
    """Thread-safe lightweight top-center icon + on-demand bubble driven by HUD events."""

    def __init__(
        self,
        *,
        on_toggle_pause: Callable[[], None] | None = None,
        on_approval: Callable[[str, str], None] | None = None,
    ):
        self._on_toggle_pause = on_toggle_pause
        self._on_approval = on_approval
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = False
        self._disabled = False
        self._lock = threading.Lock()

    def _ensure_started(self) -> bool:
        with self._lock:
            if self._disabled:
                return False
            if self._started and self._thread is not None and self._thread.is_alive():
                return True
            self._started = True
            self._thread = threading.Thread(target=self._run_tk_loop, name="xiaoyuan-topbar-hud", daemon=True)
            self._thread.start()
            return True

    def emit(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or self._disabled:
            return
        op = str(payload.get("op") or "")
        if op == "hide" and not self._started:
            return
        if not self._ensure_started():
            return
        try:
            self._queue.put_nowait(dict(payload))
        except queue.Full:
            pass

    def close(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._disabled = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def _run_tk_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception as err:
            logger.debug("topbar_hud_tk_unavailable err=%s", type(err).__name__)
            with self._lock:
                self._disabled = True
            return

        try:
            root = tk.Tk()
        except Exception as err:
            logger.debug("topbar_hud_display_unavailable err=%s", type(err).__name__)
            with self._lock:
                self._disabled = True
            return

        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        if sys.platform == "darwin":
            try:
                root.tk.call("::tk::unsupported::MacWindowStyle", "style", root._w, "help", "noActivates")
            except Exception:
                pass

        bg_pill = "#FFFFFF"
        border_col = "#E2E4E9"
        ink_col = "#18181B"
        muted_col = "#52525B"
        amber_col = "#D97706"
        paused_col = "#DC2626"

        root.configure(bg=bg_pill)
        icon_size = 40
        pill = tk.Canvas(
            root,
            width=icon_size,
            height=icon_size,
            bg=bg_pill,
            highlightthickness=1,
            highlightbackground=border_col,
            cursor="hand2",
        )
        pill.pack()

        # Minimal Xiaoyuan cat-head silhouette + status dot.
        pill.create_polygon(11, 16, 13, 9, 18, 13, fill=ink_col, outline=ink_col, smooth=False)
        pill.create_polygon(29, 16, 27, 9, 22, 13, fill=ink_col, outline=ink_col, smooth=False)
        pill.create_oval(10, 12, 30, 30, fill=ink_col, outline=ink_col)
        pill.create_oval(15, 19, 18, 24, fill=bg_pill, outline=bg_pill)
        pill.create_oval(22, 19, 25, 24, fill=bg_pill, outline=bg_pill)
        status_dot = pill.create_oval(29, 28, 36, 35, fill=amber_col, outline=bg_pill, width=1.5)

        def _on_icon_click(_event=None) -> None:
            cb = self._on_toggle_pause
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass

        pill.bind("<Button-1>", _on_icon_click)

        bubble_win = tk.Toplevel(root)
        bubble_win.withdraw()
        bubble_win.overrideredirect(True)
        bubble_win.attributes("-topmost", True)
        if sys.platform == "darwin":
            try:
                bubble_win.tk.call("::tk::unsupported::MacWindowStyle", "style", bubble_win._w, "help", "noActivates")
            except Exception:
                pass
        bubble_win.configure(bg=border_col)

        bubble_inner = tk.Frame(bubble_win, bg=bg_pill, padx=12, pady=10)
        bubble_inner.pack(padx=1, pady=1)

        bubble_label = tk.Label(
            bubble_inner,
            text="",
            bg=bg_pill,
            fg=ink_col,
            font=("Segoe UI" if sys.platform == "win32" else "PingFang SC", 10),
            wraplength=286,
            justify="left",
            anchor="w",
        )
        bubble_label.pack(fill="x")

        btn_row = tk.Frame(bubble_inner, bg=bg_pill, pady=0)
        active_approval_id = [""]
        bubble_hide_after_id: list[str | None] = [None]

        def _cancel_bubble_timer() -> None:
            if bubble_hide_after_id[0] is not None:
                try:
                    root.after_cancel(bubble_hide_after_id[0])
                except Exception:
                    pass
                bubble_hide_after_id[0] = None

        def _hide_bubble() -> None:
            _cancel_bubble_timer()
            active_approval_id[0] = ""
            btn_row.pack_forget()
            bubble_win.withdraw()

        def _hide_all() -> None:
            _hide_bubble()
            root.withdraw()

        def _submit_decision(decision: str) -> None:
            aid = active_approval_id[0]
            _hide_bubble()
            cb = self._on_approval
            if aid and callable(cb):
                try:
                    cb(aid, decision)
                except Exception:
                    pass

        approve_btn = tk.Button(
            btn_row,
            text="允许",
            command=lambda: _submit_decision("approve"),
            bg=ink_col,
            fg="#FFFFFF",
            activebackground="#27272A",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=12,
            pady=3,
            font=("Segoe UI" if sys.platform == "win32" else "PingFang SC", 9, "bold"),
            cursor="hand2",
        )
        deny_btn = tk.Button(
            btn_row,
            text="拒绝",
            command=lambda: _submit_decision("deny"),
            bg="#F4F4F5",
            fg=muted_col,
            activebackground="#E4E4E7",
            activeforeground=ink_col,
            relief="flat",
            padx=12,
            pady=3,
            font=("Segoe UI" if sys.platform == "win32" else "PingFang SC", 9),
            cursor="hand2",
        )
        approve_btn.pack(side="left", padx=(0, 8))
        deny_btn.pack(side="left")

        def _position_icon() -> tuple[int, int]:
            sw = root.winfo_screenwidth()
            x = max(0, (sw - icon_size) // 2)
            y = 10
            root.geometry(f"{icon_size}x{icon_size}+{x}+{y}")
            return x, y

        def _show_icon(tone: str = "active") -> None:
            dot_color = paused_col if tone == "paused" else amber_col
            pill.itemconfig(status_dot, fill=dot_color)
            _position_icon()
            root.deiconify()
            _apply_windows_overlay_flags(root)

        def _show_bubble(kind: str, text: str, approval_id: str, ttl_ms: int) -> None:
            _cancel_bubble_timer()
            _show_icon("active")
            bubble_label.config(text=(text or "").strip()[:280])
            if kind == "confirm" and approval_id:
                active_approval_id[0] = approval_id
                btn_row.pack(anchor="e", pady=(8, 0))
            else:
                active_approval_id[0] = ""
                btn_row.pack_forget()
            bubble_win.update_idletasks()
            bw = min(320, max(160, bubble_win.winfo_reqwidth()))
            bh = max(40, bubble_win.winfo_reqheight())
            sw = root.winfo_screenwidth()
            bx = max(8, (sw - bw) // 2)
            by = 10 + icon_size + 8
            bubble_win.geometry(f"{bw}x{bh}+{bx}+{by}")
            bubble_win.deiconify()
            _apply_windows_overlay_flags(bubble_win)
            if kind != "confirm":
                delay = max(1500, min(int(ttl_ms or 5500), 30000))
                bubble_hide_after_id[0] = root.after(delay, _hide_all)

        def _poll_queue() -> None:
            try:
                while True:
                    item = self._queue.get_nowait()
                    if item is None:
                        root.destroy()
                        return
                    op = str(item.get("op") or "")
                    if op in {"status", "point"}:
                        _show_icon(str(item.get("tone") or "active"))
                    elif op == "bubble":
                        _show_bubble(
                            str(item.get("kind") or "reply"),
                            str(item.get("text") or ""),
                            str(item.get("approval_id") or ""),
                            int(item.get("ttl_ms") or 5500),
                        )
                    elif op == "bubble_clear":
                        target_aid = str(item.get("approval_id") or "")
                        if not target_aid or not active_approval_id[0] or active_approval_id[0] == target_aid:
                            _hide_bubble()
                    elif op == "hide":
                        _hide_all()
            except queue.Empty:
                pass
            root.after(60, _poll_queue)

        root.after(60, _poll_queue)
        try:
            root.mainloop()
        except Exception as err:
            logger.debug("topbar_hud_loop_exited err=%s", type(err).__name__)
