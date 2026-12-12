"""Cross-platform global hotkey listener (Option+Space on macOS, Alt+Space on Windows)."""
from __future__ import annotations

from collections.abc import Callable
import logging
import platform
import threading

logger = logging.getLogger("desktop_app.hotkey")


class GlobalHotkeyListener:
    """Listens for Option+Space (macOS) or Alt+Space (Windows) without extra dependencies."""

    def __init__(self, on_trigger: Callable[[], None]):
        self.on_trigger = on_trigger
        self._mac_monitors: list = []
        self._win_thread: threading.Thread | None = None
        self._win_stop = threading.Event()

    def start(self) -> None:
        sys_name = platform.system().lower()
        if sys_name == "darwin":
            self._start_macos()
        elif sys_name == "windows":
            self._start_windows()

    def stop(self) -> None:
        if self._mac_monitors:
            monitors = list(self._mac_monitors)
            self._mac_monitors.clear()
            try:
                import AppKit
                from PyObjCTools import AppHelper

                def _remove_monitors() -> None:
                    for mon in monitors:
                        try:
                            AppKit.NSEvent.removeMonitor_(mon)
                        except Exception:
                            pass

                if threading.current_thread() is threading.main_thread():
                    _remove_monitors()
                else:
                    AppHelper.callAfter(_remove_monitors)
            except Exception:
                pass
        self._win_stop.set()

    def _start_macos(self) -> None:
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._install_macos_monitors)
        except Exception as err:
            logger.debug("macos_hotkey_init_skipped err=%s", err)

    def _install_macos_monitors(self) -> None:
        import AppKit

        mask = AppKit.NSEventMaskKeyDown
        opt_flag = AppKit.NSEventModifierFlagOption
        bad_flags = (
            AppKit.NSEventModifierFlagCommand
            | AppKit.NSEventModifierFlagControl
            | AppKit.NSEventModifierFlagShift
        )

        def _matches(event) -> bool:
            try:
                if int(event.keyCode()) != 49:  # Space key
                    return False
                flags = int(event.modifierFlags())
                return bool(flags & opt_flag) and not bool(flags & bad_flags)
            except Exception:
                return False

        def _global_handler(event):
            if _matches(event):
                self.on_trigger()

        def _local_handler(event):
            if _matches(event):
                self.on_trigger()
                return None
            return event

        g_mon = AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, _global_handler)
        l_mon = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, _local_handler)
        if g_mon is not None:
            self._mac_monitors.append(g_mon)
        if l_mon is not None:
            self._mac_monitors.append(l_mon)

    def _start_windows(self) -> None:
        self._win_stop.clear()

        def _loop() -> None:
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                mod_alt = 0x0001
                vk_space = 0x20
                hotkey_id = 0x5859
                if not user32.RegisterHotKey(None, hotkey_id, mod_alt, vk_space):
                    logger.warning("windows_register_hotkey_failed")
                    return
                msg = wintypes.MSG()
                try:
                    while not self._win_stop.is_set():
                        if user32.PeekMessageW(ctypes.byref(msg), None, 0x0312, 0x0312, 1):
                            if msg.wParam == hotkey_id:
                                self.on_trigger()
                        self._win_stop.wait(0.05)
                finally:
                    user32.UnregisterHotKey(None, hotkey_id)
            except Exception as err:
                logger.debug("windows_hotkey_loop_ended err=%s", err)

        self._win_thread = threading.Thread(target=_loop, name="xiaoyuan-hotkey", daemon=True)
        self._win_thread.start()
