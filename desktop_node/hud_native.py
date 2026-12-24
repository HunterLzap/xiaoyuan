"""Minimal Skydive-style top-center ambient icon and on-demand bubble overlay.

Design:
- Invisible while idle.
- During desktop actions, floats a tiny cat-head icon centered at the top of the screen
  (non-activating, excluded from screen capture on Windows or hidden with hide_ack on macOS).
- Clicking the icon toggles pause / resume immediately.
- Shows a compact bubble directly below the icon ONLY for:
  1. High-risk confirmation (two buttons: 允许 / 拒绝)
  2. Model clarification or final task reply (auto-hides with the icon after ttl_ms)
- On macOS, Tk runs inside a dedicated `--hud-worker` subprocess communicating via NDJSON
  over stdin/stdout (logs redirected strictly to stderr, with `ready` handshake, `stdin EOF`
  self-exit, `hide_ack` receipt, and confirmation bubble rectangle reporting).
"""
from __future__ import annotations

from collections.abc import Callable
import ctypes
import json
import logging
import os
import queue
import subprocess
import sys
import threading
from typing import Any

logger = logging.getLogger("desktop_node.hud_native")

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WDA_EXCLUDEFROMCAPTURE = 0x00000011


def _apply_windows_overlay_flags(tk_win) -> bool:
    """Apply non-activating overlay flags and exclude from screen capture on Windows.

    Returns True iff `SetWindowDisplayAffinity` succeeded (non-zero).
    """
    if sys.platform != "win32":
        return False
    try:
        tk_win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(tk_win.winfo_id()) or tk_win.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(
            hwnd, _GWL_EXSTYLE, style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW
        )
        ok = bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, _WDA_EXCLUDEFROMCAPTURE))
        if not ok:
            logger.warning("win32_display_affinity_failed hwnd=%s", hwnd)
        return ok
    except Exception as err:
        logger.debug("win32_overlay_flags_skipped err=%s", type(err).__name__)
        return False


def _run_tk_hud_loop(
    cmd_queue: queue.Queue[dict[str, Any] | None],
    *,
    on_toggle_pause: Callable[[], None] | None = None,
    on_approval: Callable[[str, str], None] | None = None,
    on_bubble_rect: Callable[[str, tuple[int, int, int, int] | None], None] | None = None,
    on_hide_ack: Callable[[int], None] | None = None,
    on_ready: Callable[[], None] | None = None,
    on_display_affinity: Callable[[bool], None] | None = None,
) -> bool:
    """Run the Tk HUD event loop (called in a thread on Windows or main thread of `--hud-worker` on macOS)."""
    try:
        import tkinter as tk
    except Exception as err:
        logger.debug("topbar_hud_tk_unavailable err=%s", type(err).__name__)
        return False

    try:
        root = tk.Tk()
    except Exception as err:
        logger.debug("topbar_hud_display_unavailable err=%s", type(err).__name__)
        return False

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
        if callable(on_toggle_pause):
            try:
                on_toggle_pause()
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
    bubble_win.configure(bg="#D4D4D8")

    bubble_shell = tk.Frame(bubble_win, bg=bg_pill)
    bubble_shell.pack(padx=1, pady=1, fill="both", expand=True)

    accent_strip = tk.Frame(bubble_shell, bg=ink_col, width=3)
    accent_strip.pack(side="left", fill="y")

    bubble_inner = tk.Frame(bubble_shell, bg=bg_pill, padx=15, pady=12)
    bubble_inner.pack(side="left", fill="both", expand=True)

    bubble_font_family = "Segoe UI" if sys.platform == "win32" else "PingFang SC"
    bubble_font_size = 11 if sys.platform == "win32" else 13
    btn_font_size = 10 if sys.platform == "win32" else 12

    bubble_label = tk.Label(
        bubble_inner,
        text="",
        bg=bg_pill,
        fg=ink_col,
        font=(bubble_font_family, bubble_font_size),
        wraplength=340,
        justify="left",
        anchor="w",
    )
    bubble_label.pack(fill="x")

    btn_row = tk.Frame(bubble_inner, bg=bg_pill, pady=0)
    active_approval_id = [""]
    bubble_hide_after_id: list[str | None] = [None]
    bubble_anim_after_id: list[str | None] = [None]
    icon_pulse_after_id: list[str | None] = [None]
    icon_pulse_state = [False]
    icon_visible = [False]
    icon_tone = ["active"]

    def _report_rect(aid: str, rect: tuple[int, int, int, int] | None) -> None:
        if callable(on_bubble_rect):
            try:
                on_bubble_rect(aid, rect)
            except Exception:
                pass

    def _cancel_bubble_timer() -> None:
        if bubble_hide_after_id[0] is not None:
            try:
                root.after_cancel(bubble_hide_after_id[0])
            except Exception:
                pass
            bubble_hide_after_id[0] = None

    def _cancel_bubble_anim() -> None:
        if bubble_anim_after_id[0] is not None:
            try:
                root.after_cancel(bubble_anim_after_id[0])
            except Exception:
                pass
            bubble_anim_after_id[0] = None

    def _cancel_icon_pulse() -> None:
        if icon_pulse_after_id[0] is not None:
            try:
                root.after_cancel(icon_pulse_after_id[0])
            except Exception:
                pass
            icon_pulse_after_id[0] = None

    def _step_icon_pulse() -> None:
        icon_pulse_after_id[0] = None
        if not icon_visible[0] or icon_tone[0] == "paused":
            pill.coords(status_dot, 29, 28, 36, 35)
            return
        icon_pulse_state[0] = not icon_pulse_state[0]
        if icon_pulse_state[0]:
            pill.coords(status_dot, 28.2, 27.2, 36.8, 35.8)
        else:
            pill.coords(status_dot, 29.3, 28.3, 35.7, 34.7)
        icon_pulse_after_id[0] = root.after(680, _step_icon_pulse)

    def _hide_bubble() -> None:
        _cancel_bubble_timer()
        _cancel_bubble_anim()
        active_approval_id[0] = ""
        btn_row.pack_forget()
        try:
            bubble_win.attributes("-alpha", 1.0)
        except Exception:
            pass
        bubble_win.withdraw()
        _report_rect("", None)

    def _hide_all(seq: int | None = None) -> None:
        _hide_bubble()
        icon_visible[0] = False
        _cancel_icon_pulse()
        root.withdraw()
        try:
            root.update_idletasks()
            root.update()
        except Exception:
            pass
        if seq is not None and callable(on_hide_ack):
            try:
                on_hide_ack(seq)
            except Exception:
                pass

    def _submit_decision(decision: str) -> None:
        aid = active_approval_id[0]
        _hide_bubble()
        if aid and callable(on_approval):
            try:
                on_approval(aid, decision)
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
        padx=14,
        pady=5,
        font=(bubble_font_family, btn_font_size, "bold"),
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
        padx=14,
        pady=5,
        font=(bubble_font_family, btn_font_size),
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
        icon_tone[0] = tone
        dot_color = paused_col if tone == "paused" else amber_col
        pill.itemconfig(status_dot, fill=dot_color)
        _position_icon()
        root.deiconify()
        icon_visible[0] = True
        if sys.platform == "win32":
            ok = _apply_windows_overlay_flags(root)
            if callable(on_display_affinity):
                on_display_affinity(ok)
        _cancel_icon_pulse()
        if tone != "paused":
            icon_pulse_after_id[0] = root.after(220, _step_icon_pulse)
        else:
            pill.coords(status_dot, 29, 28, 36, 35)

    def _animate_bubble_in(bw: int, bh: int, bx: int, by: int) -> None:
        """Spring slide-down + fade-in so every confirmation/reply bubble feels alive and unmissable."""
        _cancel_bubble_anim()
        offsets = (-12, -8, -4, -1, 2, 1, 0)
        alphas = (0.2, 0.45, 0.68, 0.86, 0.96, 1.0, 1.0)

        def _step(idx: int) -> None:
            bubble_anim_after_id[0] = None
            if idx >= len(offsets):
                return
            try:
                bubble_win.geometry(f"{bw}x{bh}+{bx}+{by + offsets[idx]}")
                bubble_win.attributes("-alpha", alphas[idx])
            except Exception:
                return
            if idx + 1 < len(offsets):
                bubble_anim_after_id[0] = root.after(22, lambda: _step(idx + 1))

        _step(0)

    def _show_bubble(kind: str, text: str, approval_id: str, ttl_ms: int) -> None:
        _cancel_bubble_timer()
        _cancel_bubble_anim()
        _show_icon("active")
        bubble_label.config(text=(text or "").strip()[:320])
        is_confirm = kind == "confirm" and bool(approval_id)
        accent_strip.config(bg=amber_col if is_confirm else ink_col)
        if is_confirm:
            active_approval_id[0] = approval_id
            btn_row.pack(anchor="e", pady=(10, 0))
        else:
            active_approval_id[0] = ""
            btn_row.pack_forget()
        bubble_win.update_idletasks()
        bw = min(388, max(210, bubble_win.winfo_reqwidth()))
        bh = max(48, bubble_win.winfo_reqheight())
        sw = root.winfo_screenwidth()
        bx = max(8, (sw - bw) // 2)
        by = 10 + icon_size + 10
        bubble_win.geometry(f"{bw}x{bh}+{bx}+{by - 12}")
        try:
            bubble_win.attributes("-alpha", 0.2)
        except Exception:
            pass
        bubble_win.deiconify()
        if sys.platform == "win32":
            ok = _apply_windows_overlay_flags(bubble_win)
            if callable(on_display_affinity):
                on_display_affinity(ok)
        # Always report the final settled rectangle immediately for self-approval click protection.
        if is_confirm:
            _report_rect(approval_id, (bx, by, bx + bw, by + bh))
        else:
            _report_rect("", None)
            delay = max(2000, min(int(ttl_ms or 6500), 30000))
            bubble_hide_after_id[0] = root.after(delay, _hide_all)
        _animate_bubble_in(bw, bh, bx, by)

    def _poll_queue() -> None:
        try:
            while True:
                item = cmd_queue.get_nowait()
                if item is None:
                    root.destroy()
                    return
                op = str(item.get("op") or "")
                if op == "quit":
                    root.destroy()
                    return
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
                    raw_seq = item.get("seq")
                    seq = int(raw_seq) if raw_seq is not None else None
                    _hide_all(seq=seq)
        except queue.Empty:
            pass
        root.after(40, _poll_queue)

    if callable(on_ready):
        try:
            on_ready()
        except Exception:
            pass

    root.after(40, _poll_queue)
    try:
        root.mainloop()
    except Exception as err:
        logger.debug("topbar_hud_loop_exited err=%s", type(err).__name__)
    return True


def run_hud_worker_main() -> int:
    """Entry point for the macOS `--hud-worker` NDJSON child process.

    Reserves real stdout exclusively for NDJSON events and redirects all logs/prints to stderr.
    Exits cleanly whenever stdin reaches EOF so no orphan HUD process can linger.
    """
    ndjson_out = sys.stdout
    sys.stdout = sys.stderr
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )
    write_lock = threading.Lock()

    def _emit_ndjson(obj: dict[str, Any]) -> None:
        line = json.dumps(obj, ensure_ascii=False) + "\n"
        with write_lock:
            try:
                ndjson_out.write(line)
                ndjson_out.flush()
            except OSError:
                pass

    cmd_q: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def _stdin_reader() -> None:
        try:
            while True:
                raw = sys.stdin.readline()
                if not raw:
                    # Parent closed stdin (EOF) -> terminate Tk loop cleanly.
                    cmd_q.put(None)
                    return
                text = raw.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    cmd_q.put(msg)
                    if msg.get("op") == "quit":
                        return
        except OSError:
            cmd_q.put(None)

    threading.Thread(target=_stdin_reader, name="hud-worker-stdin", daemon=True).start()

    ok = _run_tk_hud_loop(
        cmd_q,
        on_toggle_pause=lambda: _emit_ndjson({"event": "toggle_pause"}),
        on_approval=lambda aid, dec: _emit_ndjson({
            "event": "approval_decision",
            "approval_id": aid,
            "decision": dec,
        }),
        on_bubble_rect=lambda aid, rect: _emit_ndjson({
            "event": "bubble_rect",
            "approval_id": aid,
            "rect": list(rect) if rect is not None else None,
        }),
        on_hide_ack=lambda seq: _emit_ndjson({"event": "hide_ack", "seq": seq}),
        on_ready=lambda: _emit_ndjson({"event": "ready"}),
    )
    return 0 if ok else 1


class NativeTopBarHUD:
    """Thread-safe lightweight top-center icon + on-demand bubble driven by HUD events.

    - On macOS: spawns a `--hud-worker` subprocess over NDJSON so Cocoa/Tk never collides
      with pystray on the main thread.
    - On Windows: runs a dedicated Tk worker thread and verifies `SetWindowDisplayAffinity`.
    """

    def __init__(
        self,
        *,
        on_toggle_pause: Callable[[], None] | None = None,
        on_approval: Callable[[str, str], None] | None = None,
        use_subprocess: bool | None = None,
    ):
        self._on_toggle_pause = on_toggle_pause
        self._on_approval = on_approval
        self._use_subprocess = (sys.platform == "darwin") if use_subprocess is None else bool(use_subprocess)
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._started = False
        self._disabled = False
        self._lock = threading.Lock()
        self._ready_event = threading.Event()
        self._hide_ack_event = threading.Event()
        self._hide_seq = 0
        self._last_hide_ack_seq = 0
        self._confirm_bubble_rect: tuple[int, int, int, int] | None = None
        self._confirm_bubble_aid: str = ""
        self._active_visual: dict[str, Any] | None = None
        self._terminal_approval_ids: set[str] = set()
        self._display_affinity_ok: bool = sys.platform == "win32"

    def confirmation_bubble_rect(self) -> tuple[int, int, int, int] | None:
        """Return `(x0, y0, x1, y1)` of the active confirmation bubble in screen coordinates, or None."""
        with self._lock:
            return self._confirm_bubble_rect

    def mark_approval_terminal(self, approval_id: str) -> None:
        """Mark an approval_id as terminal so capture-restore will never resurrect its bubble."""
        clean = (approval_id or "").strip()
        if not clean:
            return
        with self._lock:
            self._terminal_approval_ids.add(clean)
            if len(self._terminal_approval_ids) > 256:
                self._terminal_approval_ids = set(list(self._terminal_approval_ids)[-128:])
            if self._confirm_bubble_aid == clean:
                self._confirm_bubble_aid = ""
                self._confirm_bubble_rect = None
            if (
                isinstance(self._active_visual, dict)
                and self._active_visual.get("op") == "bubble"
                and self._active_visual.get("approval_id") == clean
            ):
                self._active_visual = None

    def _set_bubble_rect(self, aid: str, rect: tuple[int, int, int, int] | None) -> None:
        with self._lock:
            if rect is not None and len(rect) == 4 and aid and aid not in self._terminal_approval_ids:
                self._confirm_bubble_aid = aid
                self._confirm_bubble_rect = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
            else:
                self._confirm_bubble_aid = ""
                self._confirm_bubble_rect = None

    def _on_hide_ack_received(self, seq: int) -> None:
        with self._lock:
            if seq > self._last_hide_ack_seq:
                self._last_hide_ack_seq = seq
            if self._last_hide_ack_seq >= self._hide_seq:
                self._hide_ack_event.set()

    def _worker_cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--hud-worker"]
        return [sys.executable, "-m", "desktop_node.tray", "--hud-worker"]

    def _start_subprocess_locked(self) -> bool:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            self._disabled = True
            return False
        self._ready_event.clear()
        cmd = self._worker_cmd()
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as err:
            logger.debug("hud_worker_spawn_failed err=%s", type(err).__name__)
            self._disabled = True
            return False
        self._proc = proc
        self._started = True
        reader = threading.Thread(
            target=self._read_subprocess_stdout,
            args=(proc,),
            name="xiaoyuan-hud-stdout",
            daemon=True,
        )
        self._thread = reader
        reader.start()
        return True

    def _read_subprocess_stdout(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in stream:
                text = raw.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                event = str(msg.get("event") or "")
                if event == "ready":
                    self._ready_event.set()
                elif event == "hide_ack":
                    try:
                        self._on_hide_ack_received(int(msg.get("seq") or 0))
                    except (TypeError, ValueError):
                        pass
                elif event == "bubble_rect":
                    aid = str(msg.get("approval_id") or "")
                    raw_rect = msg.get("rect")
                    if isinstance(raw_rect, list) and len(raw_rect) == 4:
                        try:
                            rect = (int(raw_rect[0]), int(raw_rect[1]), int(raw_rect[2]), int(raw_rect[3]))
                        except (TypeError, ValueError):
                            rect = None
                    else:
                        rect = None
                    self._set_bubble_rect(aid, rect)
                elif event == "toggle_pause":
                    cb = self._on_toggle_pause
                    if callable(cb):
                        try:
                            cb()
                        except Exception:
                            pass
                elif event == "approval_decision":
                    aid = str(msg.get("approval_id") or "").strip()
                    dec = str(msg.get("decision") or "").strip().lower()
                    if aid:
                        self.mark_approval_terminal(aid)
                    cb = self._on_approval
                    if aid and dec in {"approve", "deny"} and callable(cb):
                        try:
                            cb(aid, dec)
                        except Exception:
                            pass
        except OSError:
            pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                    self._started = False
                self._confirm_bubble_rect = None
                self._confirm_bubble_aid = ""
                self._hide_ack_event.set()

    def _ensure_started(self) -> bool:
        need_wait_ready = False
        with self._lock:
            if self._disabled:
                return False
            if self._use_subprocess:
                if self._started and self._proc is not None and self._proc.poll() is None:
                    return True
                if not self._start_subprocess_locked():
                    return False
                need_wait_ready = True
            else:
                if self._started and self._thread is not None and self._thread.is_alive():
                    return True
                self._started = True
                self._ready_event.clear()
                self._thread = threading.Thread(
                    target=self._run_tk_thread,
                    name="xiaoyuan-topbar-hud",
                    daemon=True,
                )
                self._thread.start()
                return True
        if need_wait_ready:
            if not self._ready_event.wait(timeout=3.0):
                logger.warning("hud_worker_ready_timeout")
                return False
        return True

    def _send_command(self, payload: dict[str, Any]) -> bool:
        if self._use_subprocess:
            with self._lock:
                proc = self._proc
                if proc is None or proc.poll() is not None or proc.stdin is None:
                    return False
                try:
                    proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
                    return True
                except OSError:
                    return False
        try:
            self._queue.put_nowait(dict(payload))
            return True
        except queue.Full:
            return False

    def emit(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or self._disabled:
            return
        op = str(payload.get("op") or "")
        if op == "bubble_clear":
            self.mark_approval_terminal(str(payload.get("approval_id") or ""))
        if op == "hide":
            with self._lock:
                self._active_visual = None
                self._confirm_bubble_rect = None
                self._confirm_bubble_aid = ""
                if not self._started:
                    return
        elif op in {"status", "point"}:
            with self._lock:
                self._active_visual = dict(payload)
        elif op == "bubble":
            aid = str(payload.get("approval_id") or "").strip()
            with self._lock:
                if payload.get("kind") == "confirm" and aid and aid in self._terminal_approval_ids:
                    return
                self._active_visual = dict(payload)

        if not self._ensure_started():
            return
        self._send_command(payload)

    def hide_and_wait(self, timeout: float = 0.8) -> bool:
        """Hide HUD and wait for `hide_ack` so screenshots never capture the overlay."""
        with self._lock:
            if not self._started or self._disabled:
                return True
            self._hide_seq += 1
            seq = self._hide_seq
            self._hide_ack_event.clear()
            self._confirm_bubble_rect = None
            self._confirm_bubble_aid = ""
        if not self._send_command({"event": "hud", "op": "hide", "seq": seq, "label": "", "tone": "idle"}):
            return False
        return self._hide_ack_event.wait(timeout=max(0.1, float(timeout)))

    def suspend_for_capture(self, timeout: float = 0.8) -> dict[str, Any] | None:
        """Temporarily hide HUD before screen capture if OS capture exclusion is not active."""
        with self._lock:
            if not self._started or self._disabled:
                return None
            # On Windows, if SetWindowDisplayAffinity succeeded, the OS already excludes HUD from screenshots.
            if not self._use_subprocess and sys.platform == "win32" and self._display_affinity_ok:
                return None
            saved = dict(self._active_visual) if isinstance(self._active_visual, dict) else None
        if saved is None:
            return None
        if not self.hide_and_wait(timeout=timeout):
            raise RuntimeError("hud_hide_timeout")
        return saved

    def restore_after_capture(self, saved_state: dict[str, Any] | None) -> None:
        """Restore HUD after capture, verifying any confirm approval has not reached terminal state."""
        if not isinstance(saved_state, dict):
            return
        op = str(saved_state.get("op") or "")
        if op == "bubble" and saved_state.get("kind") == "confirm":
            aid = str(saved_state.get("approval_id") or "").strip()
            with self._lock:
                if not aid or aid in self._terminal_approval_ids:
                    return
        self.emit(saved_state)

    def close(self) -> None:
        with self._lock:
            self._disabled = True
            proc = self._proc
            self._proc = None
            started = self._started
            self._started = False
            self._confirm_bubble_rect = None
            self._confirm_bubble_aid = ""
            self._active_visual = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
                        proc.stdin.flush()
                    except OSError:
                        pass
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.SubprocessError:
                try:
                    proc.terminate()
                    proc.wait(timeout=0.5)
                except (OSError, subprocess.SubprocessError):
                    try:
                        proc.kill()
                    except OSError:
                        pass
            return
        if started:
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass

    def _run_tk_thread(self) -> None:
        def _on_affinity(ok: bool) -> None:
            with self._lock:
                self._display_affinity_ok = bool(ok)

        def _on_approval(aid: str, dec: str) -> None:
            self.mark_approval_terminal(aid)
            cb = self._on_approval
            if callable(cb):
                try:
                    cb(aid, dec)
                except Exception:
                    pass

        ok = _run_tk_hud_loop(
            self._queue,
            on_toggle_pause=self._on_toggle_pause,
            on_approval=_on_approval,
            on_bubble_rect=self._set_bubble_rect,
            on_hide_ack=self._on_hide_ack_received,
            on_ready=self._ready_event.set,
            on_display_affinity=_on_affinity,
        )
        if not ok:
            with self._lock:
                self._disabled = True
                self._started = False
