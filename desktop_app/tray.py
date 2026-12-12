"""Cross-platform system tray / macOS menu bar controller for Xiaoyuan Desktop App."""
from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import platform
import threading

from .version import APP_VERSION

logger = logging.getLogger("desktop_app.tray")
ASSETS_DIR = Path(__file__).parent / "assets"

MODE_LABELS = {
    "off": "关闭",
    "confirm": "需确认（10 分钟闲置回关）",
    "auto": "自由操控",
}


def _make_tray_image(connected: bool, mode: str):
    from PIL import Image, ImageDraw

    size = 64
    base_path = ASSETS_DIR / "win-tray-64.png"
    if base_path.is_file():
        with Image.open(base_path) as raw:
            img = raw.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    else:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Status badge dot at bottom-right (no frame/plate behind the character)
    if not connected or mode == "off":
        dot_color = (152, 152, 157, 255)
    elif mode == "auto":
        dot_color = (22, 163, 74, 255)
    else:
        dot_color = (217, 119, 6, 255)
    draw.ellipse((44, 44, 60, 60), fill=dot_color, outline=(255, 255, 255, 255), width=2)
    return img


def _load_macos_tray_image():
    import AppKit

    for name in ("macos-tray-Template@2x.png", "macos-tray-Template.png"):
        path = ASSETS_DIR / name
        if path.is_file():
            img = AppKit.NSImage.alloc().initWithContentsOfFile_(str(path))
            if img is not None:
                img.setSize_(AppKit.NSMakeSize(18, 18))
                img.setTemplate_(True)
                return img
    return None


class TrayController:
    """Manages native macOS status bar item or Windows pystray icon."""

    def __init__(
        self,
        *,
        on_show_window: Callable[[], None],
        on_toggle_quickbar: Callable[[], None] | None = None,
        on_open_setup: Callable[[], None],
        on_check_update: Callable[[], None] | None = None,
        on_set_mode: Callable[[str], None],
        on_toggle_pause: Callable[[], None] | None = None,
        on_abort: Callable[[], None],
        on_toggle_autostart: Callable[[], None],
        on_quit: Callable[[], None],
        get_state: Callable[[], dict],
        get_autostart: Callable[[], bool],
    ):
        self.on_show_window = on_show_window
        self.on_toggle_quickbar = on_toggle_quickbar
        self.on_open_setup = on_open_setup
        self.on_check_update = on_check_update
        self.on_set_mode = on_set_mode
        self.on_toggle_pause = on_toggle_pause
        self.on_abort = on_abort
        self.on_toggle_autostart = on_toggle_autostart
        self.on_quit = on_quit
        self.get_state = get_state
        self.get_autostart = get_autostart
        self._pystray_icon = None
        self._mac_status_item = None
        self._mac_delegate = None

    def start(self) -> None:
        sys_name = platform.system().lower()
        if sys_name == "darwin":
            self._start_macos()
        elif sys_name == "windows":
            self._start_pystray()

    def refresh(self) -> None:
        state = self.get_state()
        connected = bool(state.get("connected"))
        mode = str(state.get("mode") or "off")
        if self._pystray_icon is not None:
            try:
                self._pystray_icon.icon = _make_tray_image(connected, mode)
                self._pystray_icon.update_menu()
            except Exception as err:
                logger.debug("pystray_refresh_failed err=%s", type(err).__name__)
        if self._mac_status_item is not None:
            try:
                from PyObjCTools import AppHelper
                AppHelper.callAfter(self._refresh_macos_ui, connected, mode)
            except Exception as err:
                logger.debug("mac_tray_refresh_failed err=%s", type(err).__name__)

    def stop(self) -> None:
        if self._pystray_icon is not None:
            try:
                self._pystray_icon.stop()
            except Exception:
                pass
            self._pystray_icon = None
        if self._mac_status_item is not None:
            item = self._mac_status_item
            self._mac_status_item = None
            try:
                import AppKit
                from PyObjCTools import AppHelper

                def _remove() -> None:
                    try:
                        AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(item)
                    except Exception:
                        pass

                if threading.current_thread() is threading.main_thread():
                    _remove()
                else:
                    AppHelper.callAfter(_remove)
            except Exception:
                pass

    def _status_text(self, connected: bool, mode: str) -> str:
        if not connected:
            return "电脑操控：未连接"
        return f"电脑操控：{MODE_LABELS.get(mode, mode)}"

    # ---- Windows (pystray) ----
    def _start_pystray(self) -> None:
        import pystray

        def _is_mode(target: str):
            return lambda item: bool(self.get_state().get("connected")) and self.get_state().get("mode") == target

        menu = pystray.Menu(
            pystray.MenuItem(lambda item: self._status_text(bool(self.get_state().get("connected")), str(self.get_state().get("mode") or "off")), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("打开小圆工作台", lambda icon, item: self.on_show_window(), default=True),
            pystray.MenuItem("呼出快捷悬浮条 (Alt+Space)", lambda icon, item: self.on_toggle_quickbar() if self.on_toggle_quickbar else None),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("关闭操控", lambda icon, item: self.on_set_mode("off"), checked=_is_mode("off"), radio=True),
            pystray.MenuItem("需确认（10 分钟闲置回关）", lambda icon, item: self.on_set_mode("confirm"), checked=_is_mode("confirm"), radio=True),
            pystray.MenuItem("自由操控", lambda icon, item: self.on_set_mode("auto"), checked=_is_mode("auto"), radio=True),
            pystray.MenuItem(
                lambda item: "继续操控" if self.get_state().get("paused") else "暂停操控（人工接管）",
                lambda icon, item: self.on_toggle_pause() if self.on_toggle_pause else None,
            ),
            pystray.MenuItem("紧急停止操控", lambda icon, item: self.on_abort()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("开机自动启动", lambda icon, item: self.on_toggle_autostart(), checked=lambda item: self.get_autostart()),
            pystray.MenuItem(f"检查更新 (v{APP_VERSION})…", lambda icon, item: self.on_check_update() if self.on_check_update else None),
            pystray.MenuItem("连接与权限设置…", lambda icon, item: self.on_open_setup()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出小圆", lambda icon, item: self.on_quit()),
        )
        state = self.get_state()
        icon = pystray.Icon(
            "xiaoyuan-desktop",
            _make_tray_image(bool(state.get("connected")), str(state.get("mode") or "off")),
            "小圆工作台",
            menu,
        )
        self._pystray_icon = icon
        icon.run_detached()

    # ---- macOS native NSStatusItem (shares pywebview main Cocoa runloop cleanly) ----
    def _start_macos(self) -> None:
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._init_macos_status_item)
        except Exception as err:
            logger.warning("macOS status bar init skipped: %s", err)

    def _init_macos_status_item(self) -> None:
        import AppKit
        import objc

        controller = self

        class _MacMenuTarget(AppKit.NSObject):
            def showWindow_(self, _sender):
                controller.on_show_window()

            def toggleQuickbar_(self, _sender):
                if controller.on_toggle_quickbar:
                    controller.on_toggle_quickbar()

            def togglePause_(self, _sender):
                if controller.on_toggle_pause:
                    controller.on_toggle_pause()

            def modeOff_(self, _sender):
                controller.on_set_mode("off")

            def modeConfirm_(self, _sender):
                controller.on_set_mode("confirm")

            def modeAuto_(self, _sender):
                controller.on_set_mode("auto")

            def abortNow_(self, _sender):
                controller.on_abort()

            def toggleAutostart_(self, _sender):
                controller.on_toggle_autostart()

            def openSetup_(self, _sender):
                controller.on_open_setup()

            def checkUpdate_(self, _sender):
                if controller.on_check_update:
                    controller.on_check_update()

            def quitApp_(self, _sender):
                controller.on_quit()

        self._mac_delegate = _MacMenuTarget.alloc().init()
        status_bar = AppKit.NSStatusBar.systemStatusBar()
        item = status_bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        self._mac_status_item = item
        state = self.get_state()
        self._refresh_macos_ui(bool(state.get("connected")), str(state.get("mode") or "off"))
        objc.registerMetaDataForSelector  # keep objc reference explicit

    def _refresh_macos_ui(self, connected: bool, mode: str) -> None:
        import AppKit

        item = self._mac_status_item
        if item is None or self._mac_delegate is None:
            return
        btn = item.button()
        if btn is not None:
            icon_img = _load_macos_tray_image()
            if icon_img is not None:
                btn.setImage_(icon_img)
                btn.setImagePosition_(AppKit.NSImageLeft)
                status_dot = "" if (not connected or mode == "off") else (" 🟢" if mode == "auto" else " 🟠")
                btn.setTitle_(status_dot)
            else:
                dot = "⚪" if (not connected or mode == "off") else ("🟢" if mode == "auto" else "🟠")
                btn.setTitle_(f"{dot} 小圆")
            btn.setToolTip_(self._status_text(connected, mode))

        menu = AppKit.NSMenu.alloc().init()
        target = self._mac_delegate

        def _add(title: str, action: str | None = None, *, checked: bool = False, enabled: bool = True):
            mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action or "", "")
            if action:
                mi.setTarget_(target)
            mi.setEnabled_(enabled)
            mi.setState_(AppKit.NSControlStateValueOn if checked else AppKit.NSControlStateValueOff)
            menu.addItem_(mi)

        paused = bool(self.get_state().get("paused"))
        _add(self._status_text(connected, mode) + (" · 已暂停" if paused else ""), enabled=False)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        _add("打开小圆工作台", "showWindow:")
        _add("呼出快捷悬浮条 (⌥Space)", "toggleQuickbar:")
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        _add("关闭操控", "modeOff:", checked=connected and mode == "off")
        _add("需确认（10 分钟闲置回关）", "modeConfirm:", checked=connected and mode == "confirm")
        _add("自由操控", "modeAuto:", checked=connected and mode == "auto")
        _add("继续操控" if paused else "暂停操控（人工接管）", "togglePause:")
        _add("紧急停止操控", "abortNow:")
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        _add("开机自动启动", "toggleAutostart:", checked=self.get_autostart())
        _add(f"检查更新 (v{APP_VERSION})…", "checkUpdate:")
        _add("连接与权限设置…", "openSetup:")
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        _add("退出小圆", "quitApp:")
        item.setMenu_(menu)
