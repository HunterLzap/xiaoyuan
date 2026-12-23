"""Read-only active-control local double-Esc emergency stop observer (macOS & Windows)."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
import ctypes.util
import logging
import os
import platform
import threading
import time
from typing import Any

logger = logging.getLogger("desktop_node.escape_watcher")

DOUBLE_ESC_WINDOW_SECONDS = 0.6

# macOS CoreGraphics constants
_kCGHIDEventTap = 0
_kCGHeadInsertEventTap = 0
_kCGEventTapOptionListenOnly = 1
_kCGEventKeyDown = 10
_kCGKeyboardEventAutorepeat = 8
_kCGKeyboardEventKeycode = 9
_kCGEventSourceUnixProcessID = 41
_MAC_ESC_KEYCODE = 53

# Windows low-level keyboard hook constants
_WH_KEYBOARD_LL = 13
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_QUIT = 0x0012
_VK_ESCAPE = 0x1B
_LLKHF_INJECTED_MASK = 0x12  # LLKHF_INJECTED (0x10) | LLKHF_LOWER_IL_INJECTED (0x02)


class DoubleEscDetector:
    """Pure state machine detecting 2 real Esc presses within 600ms while active."""

    def __init__(self, *, window_seconds: float = DOUBLE_ESC_WINDOW_SECONDS) -> None:
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._active = False
        self._last_esc_at = 0.0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def set_active(self, active: bool) -> None:
        with self._lock:
            self._active = bool(active)
            if not self._active:
                self._last_esc_at = 0.0

    def on_key_event(
        self,
        *,
        is_esc: bool,
        is_key_down: bool,
        is_repeat: bool = False,
        is_synthetic: bool = False,
        now: float | None = None,
    ) -> bool:
        """Return True when two real Esc presses occur within the configured window."""
        if not is_esc or not is_key_down or is_repeat or is_synthetic:
            return False
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self._active:
                return False
            if self._last_esc_at > 0.0 and 0.0 <= (ts - self._last_esc_at) <= self.window_seconds:
                self._last_esc_at = 0.0
                return True
            self._last_esc_at = ts
            return False


class DoubleEscWatcher:
    """Cross-platform read-only listener for emergency double-Esc stop without swallowing keys."""

    def __init__(
        self,
        *,
        on_trigger: Callable[[], None],
        on_degraded: Callable[[str], None] | None = None,
        window_seconds: float = DOUBLE_ESC_WINDOW_SECONDS,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_degraded = on_degraded
        self.detector = DoubleEscDetector(window_seconds=window_seconds)
        self._lock = threading.Lock()
        self._started = False
        self._stop_requested = threading.Event()
        self._thread: threading.Thread | None = None
        self._available = False
        self._degraded_reason = ""
        self._cf_runloop = None
        self._win_thread_id: int = 0

    @property
    def available(self) -> bool:
        with self._lock:
            return self._available

    @property
    def degraded_reason(self) -> str:
        with self._lock:
            return self._degraded_reason

    def set_active(self, active: bool) -> None:
        self.detector.set_active(active)
        if active:
            self.start()

    def _report_degraded(self, reason: str) -> None:
        notify = False
        with self._lock:
            self._available = False
            if self._degraded_reason != reason:
                self._degraded_reason = reason
                notify = True
        if notify:
            logger.warning("double_esc_watcher_degraded reason=%s", reason)
            if callable(self._on_degraded):
                try:
                    self._on_degraded(reason)
                except Exception:
                    pass

    def _fire_trigger(self) -> None:
        try:
            self._on_trigger()
        except Exception as err:
            logger.warning("double_esc_trigger_callback_failed err=%s", type(err).__name__)

    def start(self) -> bool:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return False
        with self._lock:
            if self._started:
                return self._available
            self._started = True
            self._stop_requested.clear()

        sys_name = platform.system().lower()
        if sys_name == "darwin":
            target = self._run_macos
        elif sys_name == "windows":
            target = self._run_windows
        else:
            self._report_degraded("当前系统不支持全局双击 Esc 监听，请改用顶部图标或托盘暂停。")
            return False

        ready = threading.Event()
        thread = threading.Thread(
            target=target,
            args=(ready,),
            name="xiaoyuan-double-esc",
            daemon=True,
        )
        with self._lock:
            self._thread = thread
        thread.start()
        ready.wait(timeout=1.5)
        return self.available

    def stop(self) -> None:
        self.detector.set_active(False)
        self._stop_requested.set()
        with self._lock:
            rl = self._cf_runloop
            win_tid = self._win_thread_id
            thread = self._thread
            self._started = False
            self._thread = None
        if rl is not None and platform.system().lower() == "darwin":
            try:
                cf_path = ctypes.util.find_library("CoreFoundation") or (
                    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
                )
                cf = ctypes.CDLL(cf_path)
                cf.CFRunLoopStop.argtypes = [ctypes.c_void_p]
                cf.CFRunLoopStop(rl)
            except Exception:
                pass
        if win_tid and platform.system().lower() == "windows":
            try:
                windll: Any = getattr(ctypes, "windll", None)
                if windll is not None:
                    windll.user32.PostThreadMessageW(win_tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _run_macos(self, ready: threading.Event) -> None:
        try:
            app_path = ctypes.util.find_library("ApplicationServices") or (
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
            cf_path = ctypes.util.find_library("CoreFoundation") or (
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            )
            cg = ctypes.CDLL(app_path)
            cf = ctypes.CDLL(cf_path)

            tap_cb_t = ctypes.CFUNCTYPE(
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_void_p,
            )
            cg.CGEventTapCreate.argtypes = [
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint64,
                tap_cb_t,
                ctypes.c_void_p,
            ]
            cg.CGEventTapCreate.restype = ctypes.c_void_p
            cg.CGEventTapEnable.argtypes = [ctypes.c_void_p, ctypes.c_bool]
            cg.CGEventGetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            cg.CGEventGetIntegerValueField.restype = ctypes.c_int64

            cf.CFMachPortCreateRunLoopSource.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
            cf.CFMachPortCreateRunLoopSource.restype = ctypes.c_void_p
            cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
            cf.CFRunLoopAddSource.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            cf.CFRunLoopRun.argtypes = []
            cf.CFRelease.argtypes = [ctypes.c_void_p]

            kCFRunLoopCommonModes = ctypes.c_void_p.in_dll(cf, "kCFRunLoopCommonModes")

            def _callback(_proxy, event_type, event, _refcon):
                if event_type == _kCGEventKeyDown and event:
                    try:
                        keycode = int(cg.CGEventGetIntegerValueField(event, _kCGKeyboardEventKeycode))
                        if keycode == _MAC_ESC_KEYCODE:
                            is_repeat = bool(cg.CGEventGetIntegerValueField(event, _kCGKeyboardEventAutorepeat))
                            src_pid = int(cg.CGEventGetIntegerValueField(event, _kCGEventSourceUnixProcessID))
                            # Real hardware HID events have source Unix PID == 0; synthetic CGEvent posts have pid != 0.
                            is_synthetic = src_pid != 0
                            if self.detector.on_key_event(
                                is_esc=True,
                                is_key_down=True,
                                is_repeat=is_repeat,
                                is_synthetic=is_synthetic,
                            ):
                                self._fire_trigger()
                    except Exception:
                        pass
                return event

            cb_ref = tap_cb_t(_callback)
            mask = 1 << _kCGEventKeyDown
            tap = cg.CGEventTapCreate(
                _kCGHIDEventTap,
                _kCGHeadInsertEventTap,
                _kCGEventTapOptionListenOnly,
                mask,
                cb_ref,
                None,
            )
            if not tap:
                self._report_degraded("macOS 缺少输入监控/辅助功能权限，双击 Esc 急停已降级；请点击顶部图标或托盘暂停。")
                ready.set()
                return

            source = cf.CFMachPortCreateRunLoopSource(None, tap, 0)
            if not source:
                cf.CFRelease(tap)
                self._report_degraded("macOS 键盘监听初始化失败，双击 Esc 急停已降级；请点击顶部图标或托盘暂停。")
                ready.set()
                return

            rl = cf.CFRunLoopGetCurrent()
            with self._lock:
                self._cf_runloop = rl
                self._available = True
                self._degraded_reason = ""
            cf.CFRunLoopAddSource(rl, source, kCFRunLoopCommonModes)
            cg.CGEventTapEnable(tap, True)
            ready.set()
            try:
                if not self._stop_requested.is_set():
                    cf.CFRunLoopRun()
            finally:
                with self._lock:
                    self._cf_runloop = None
                cf.CFRelease(source)
                cf.CFRelease(tap)
        except Exception as err:
            self._report_degraded(f"macOS 双击 Esc 监听不可用（{type(err).__name__}），请改用顶部图标或托盘暂停。")
            ready.set()

    def _run_windows(self, ready: threading.Event) -> None:
        try:
            from ctypes import wintypes

            windll: Any = getattr(ctypes, "windll", None)
            winfunctype: Any = getattr(ctypes, "WINFUNCTYPE", None)
            if windll is None or winfunctype is None:
                self._report_degraded("Windows ctypes 不可用，双击 Esc 急停已降级；请点击顶部图标或托盘暂停。")
                ready.set()
                return
            user32 = windll.user32
            kernel32 = windll.kernel32

            class _KBDLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("vkCode", wintypes.DWORD),
                    ("scanCode", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
                ]

            lresult_t = ctypes.c_ssize_t
            hook_proc_t = winfunctype(lresult_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hook_proc_t, wintypes.HINSTANCE, wintypes.DWORD]
            user32.SetWindowsHookExW.restype = wintypes.HHOOK
            user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            user32.CallNextHookEx.restype = lresult_t
            user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
            user32.UnhookWindowsHookEx.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = wintypes.BOOL
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD

            esc_held = [False]

            def _hook_cb(n_code: int, w_param: int, l_param: int) -> int:
                if n_code >= 0 and l_param:
                    try:
                        info = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                        if int(info.vkCode) == _VK_ESCAPE:
                            is_synthetic = bool(int(info.flags) & _LLKHF_INJECTED_MASK)
                            if w_param in (_WM_KEYUP, _WM_SYSKEYUP):
                                esc_held[0] = False
                            elif w_param in (_WM_KEYDOWN, _WM_SYSKEYDOWN):
                                is_repeat = esc_held[0]
                                esc_held[0] = True
                                if self.detector.on_key_event(
                                    is_esc=True,
                                    is_key_down=True,
                                    is_repeat=is_repeat,
                                    is_synthetic=is_synthetic,
                                ):
                                    self._fire_trigger()
                    except Exception:
                        pass
                return int(user32.CallNextHookEx(None, n_code, w_param, l_param))

            cb_ref = hook_proc_t(_hook_cb)
            hook = user32.SetWindowsHookExW(_WH_KEYBOARD_LL, cb_ref, None, 0)
            if not hook:
                self._report_degraded("Windows 键盘监听注册失败，双击 Esc 急停已降级；请点击顶部图标或托盘暂停。")
                ready.set()
                return

            with self._lock:
                self._win_thread_id = int(kernel32.GetCurrentThreadId())
                self._available = True
                self._degraded_reason = ""
            ready.set()
            msg = wintypes.MSG()
            try:
                while not self._stop_requested.is_set():
                    res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if res <= 0:
                        break
            finally:
                with self._lock:
                    self._win_thread_id = 0
                user32.UnhookWindowsHookEx(hook)
        except Exception as err:
            self._report_degraded(f"Windows 双击 Esc 监听不可用（{type(err).__name__}），请改用顶部图标或托盘暂停。")
            ready.set()
