"""Main thin-shell desktop application for Xiaoyuan (pywebview + embedded desktop_node + tray)."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import platform
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import webview

from desktop_node.client import DesktopNodeController, run_node

from .autostart import is_autostart_enabled, set_autostart
from .config import DEFAULT_CONFIG_PATH, DesktopAppConfig, load_config, save_config
from .hotkey import GlobalHotkeyListener
from .permissions import check_system_permissions, open_permission_settings
from .quickbar import render_quickbar_html
from .setup_ui import render_setup_html
from .tray import TrayController
from .updater import apply_update_and_restart, check_for_update, download_and_verify
from .version import APP_VERSION

logger = logging.getLogger("desktop_app")


def _desktop_user_agent() -> str:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) "
            f"XiaoyuanDesktop/{APP_VERSION}"
        )
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/124.0.0.0 Safari/537.36 XiaoyuanDesktop/{APP_VERSION}"
    )


def _with_desktop_shell_param(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return raw
    parts = urlsplit(raw)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.setdefault("desktop_shell", "1")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class _SetupJsBridge:
    """Minimal JS bridge for the main window (only active while setup page is open)."""

    def __init__(self, app: XiaoyuanDesktopApp):
        self._app = app

    def check_permissions(self) -> dict:
        return self._app.check_permissions()

    def open_permission(self, kind: str) -> bool:
        if not self._app._setup_active:
            return False
        return self._app.open_permission(kind)

    def save_setup(self, payload: dict) -> dict:
        if not self._app._setup_active:
            return {"error": "请从菜单栏打开「连接与权限设置」后再修改配置。"}
        return self._app.save_setup(payload)


class _QuickbarJsBridge:
    """Minimal JS bridge for the floating Quick Bar window."""

    def __init__(self, app: XiaoyuanDesktopApp):
        self._app = app

    def quickbar_submit(self, text: str) -> dict:
        return self._app.quickbar_submit(text)

    def quickbar_hide(self) -> None:
        self._app.quickbar_hide()

    def quickbar_expand(self) -> None:
        self._app.quickbar_expand()


class XiaoyuanDesktopApp:
    """Single-process desktop shell embedding webview, system tray, and desktop_node."""

    def __init__(
        self,
        *,
        config_path: Path = DEFAULT_CONFIG_PATH,
        web_url_override: str | None = None,
        force_setup: bool = False,
    ):
        self.config_path = config_path
        self.cfg: DesktopAppConfig = load_config(config_path)
        if web_url_override:
            self.cfg = DesktopAppConfig(**{**self.cfg.__dict__, "web_url": web_url_override}).normalized()
        self.force_setup = force_setup
        self.window: webview.Window | None = None
        self.quickbar_window: webview.Window | None = None
        self._quickbar_visible = False
        self.tray: TrayController | None = None
        self.hotkey: GlobalHotkeyListener | None = None
        self.controller = DesktopNodeController(
            initial_mode=self.cfg.default_mode,
            on_state_change=self._on_node_state_change,
        )
        self._node_thread: threading.Thread | None = None
        self._quitting = False
        self._setup_active = False
        self._update_lock = threading.Lock()
        self._updating = False

    def _get_node_state(self) -> dict:
        return self.controller.snapshot()

    def _on_node_state_change(self, _snapshot: dict) -> None:
        if self.tray is not None:
            self.tray.refresh()

    def start_node_background(self) -> None:
        if not self.cfg.is_paired:
            return
        self.stop_node_background()
        self.controller = DesktopNodeController(
            initial_mode=self.cfg.default_mode,
            on_state_change=self._on_node_state_change,
        )
        cfg = self.cfg

        def _runner() -> None:
            try:
                asyncio.run(run_node(
                    server=cfg.ws_url,
                    token=cfg.token,
                    node_id=cfg.node_id or None,
                    name=cfg.node_name or None,
                    show_hud=cfg.show_hud,
                    control_mode=cfg.default_mode,
                    idle_timeout_seconds=cfg.idle_timeout_seconds,
                    controller=self.controller,
                ))
            except Exception as err:
                logger.warning("embedded_desktop_node_stopped err=%s", err)

        self._node_thread = threading.Thread(target=_runner, name="xiaoyuan-desktop-node", daemon=True)
        self._node_thread.start()

    def stop_node_background(self) -> None:
        self.controller.stop()
        if self._node_thread is not None and self._node_thread.is_alive():
            self._node_thread.join(timeout=2.0)
        self._node_thread = None

    # ---- JS Bridge API exposed to setup page ----
    def check_permissions(self) -> dict:
        return check_system_permissions()

    def open_permission(self, kind: str) -> bool:
        return open_permission_settings(kind)

    def save_setup(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            return {"error": "无效配置参数。"}
        new_token = str(payload.get("token") or "").strip() or self.cfg.token
        updated = DesktopAppConfig(
            web_url=str(payload.get("web_url") or self.cfg.web_url),
            token=new_token,
            node_id=self.cfg.node_id,
            node_name=self.cfg.node_name,
            default_mode=str(payload.get("default_mode") or "confirm"),
            idle_timeout_seconds=self.cfg.idle_timeout_seconds,
            autostart=bool(payload.get("autostart", False)),
            show_hud=self.cfg.show_hud,
        ).normalized()
        self.cfg = save_config(updated, self.config_path)
        set_autostart(self.cfg.autostart)
        if self.cfg.is_paired:
            self.start_node_background()
        else:
            self.stop_node_background()
        if self.tray is not None:
            self.tray.refresh()
        self._setup_active = False
        if self.window is not None:
            self.window.load_url(_with_desktop_shell_param(self.cfg.web_url))
        return {"ok": True}

    # ---- Window & Tray Callbacks ----
    def show_window(self) -> None:
        if self.window is not None:
            self.window.show()

    def open_setup(self) -> None:
        if self.window is not None:
            self._setup_active = True
            self.window.load_html(render_setup_html(self.cfg, check_system_permissions()))
            self.window.show()

    def set_mode(self, mode: str) -> None:
        self.controller.request_mode(mode)
        if self.tray is not None:
            self.tray.refresh()

    def abort_now(self) -> None:
        self.controller.request_abort()
        if self.tray is not None:
            self.tray.refresh()

    def toggle_pause(self) -> None:
        self.controller.request_pause(not self.controller.paused)
        if self.tray is not None:
            self.tray.refresh()

    def _focus_quickbar_async(self) -> None:
        if not self._quickbar_visible or self.quickbar_window is None:
            return
        try:
            self.quickbar_window.run_js("window.focusQuickbar && window.focusQuickbar()")
        except Exception:
            pass

    def toggle_quickbar(self) -> None:
        if self.quickbar_window is None:
            self.show_window()
            return
        if self._quickbar_visible:
            self.quickbar_hide()
        else:
            self._quickbar_visible = True
            if platform.system().lower() == "darwin":
                try:
                    import AppKit
                    from PyObjCTools import AppHelper
                    AppHelper.callAfter(lambda: AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True))
                except Exception:
                    pass
            self.quickbar_window.show()
            # Never call evaluate_js/run_js synchronously from the Cocoa main thread
            # (hotkey/menu bar callbacks), because pywebview cocoa blocks on a semaphore
            # waiting for AppHelper.callAfter and deadlocks the main RunLoop.
            timer = threading.Timer(0.05, self._focus_quickbar_async)
            timer.daemon = True
            timer.start()

    def quickbar_hide(self) -> None:
        self._quickbar_visible = False
        if self.quickbar_window is not None:
            self.quickbar_window.hide()

    def quickbar_expand(self) -> None:
        self.quickbar_hide()
        self.show_window()

    def quickbar_submit(self, text: str) -> dict:
        prompt = (text or "").strip()
        self.quickbar_hide()
        if not prompt or self.window is None:
            return {"ok": False}
        self.window.show()
        js_text = json.dumps(prompt, ensure_ascii=False)
        script = (
            "(() => {"
            f"  const text = {js_text};"
            "  if (typeof window.xiaoyuanSubmitPrompt === 'function') {"
            "    window.xiaoyuanSubmitPrompt(text);"
            "    return;"
            "  }"
            "  const box = document.getElementById('message');"
            "  const form = document.getElementById('chat-form');"
            "  if (!box || !form) return;"
            "  box.value = text;"
            "  box.dispatchEvent(new Event('input', { bubbles: true }));"
            "  form.requestSubmit();"
            "})();"
        )
        try:
            # run_js executes without eval(), so strict `script-src 'self'` CSP will not block it.
            self.window.run_js(script)
            return {"ok": True}
        except Exception:
            return {"ok": False}

    def toggle_autostart(self) -> None:
        next_val = not is_autostart_enabled()
        set_autostart(next_val)
        self.cfg = save_config(DesktopAppConfig(**{**self.cfg.__dict__, "autostart": next_val}), self.config_path)
        if self.tray is not None:
            self.tray.refresh()

    def check_update_async(self, *, silent: bool = False) -> None:
        with self._update_lock:
            if self._updating:
                return
            self._updating = True

        def _worker() -> None:
            try:
                try:
                    release = check_for_update(self.cfg.web_url, token=self.cfg.token, current_version=APP_VERSION)
                except Exception as err:
                    logger.debug("update_check_failed err=%s", type(err).__name__)
                    if not silent:
                        code = getattr(err, "code", None)
                        if code == 401:
                            self._notify_web_message("检查更新需要先完成配对，请点击菜单栏「连接与权限设置…」填入配对令牌。")
                        else:
                            self._notify_web_message(f"检查更新失败（{type(err).__name__}），请稍后重试。")
                    return
                if not release:
                    if not silent:
                        self._notify_web_message(f"当前已是最新版本 (v{APP_VERSION})。")
                    return
                ver = str(release.get("version") or "")
                notes = str(release.get("notes") or "").strip()
                msg = f"发现小圆新版本 v{ver}" + (f"\n\n{notes}" if notes else "") + "\n\n是否立即下载并更新？"
                if self._confirm_in_window(msg):
                    try:
                        pkg = download_and_verify(self.cfg.web_url, release, token=self.cfg.token)
                        if apply_update_and_restart(pkg):
                            self.quit_app()
                        else:
                            self._notify_web_message(f"已下载 v{ver} 至 {pkg}（源码模式请 git pull）。")
                    except Exception as err:
                        logger.warning("update_apply_failed err=%s", err)
                        self._notify_web_message(f"自动更新失败：{err}")
            finally:
                with self._update_lock:
                    self._updating = False

        threading.Thread(target=_worker, name="xiaoyuan-updater", daemon=True).start()

    def _notify_web_message(self, text: str, title: str = "小圆") -> None:
        sys_name = platform.system().lower()
        if sys_name == "darwin":
            try:
                import AppKit
                from PyObjCTools import AppHelper

                def _show() -> None:
                    AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                    alert = AppKit.NSAlert.alloc().init()
                    alert.setMessageText_(title)
                    alert.setInformativeText_(text)
                    alert.addButtonWithTitle_("好")
                    alert.runModal()

                AppHelper.callAfter(_show)
                return
            except Exception:
                pass
        elif sys_name == "windows":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)  # type: ignore[attr-defined]
                return
            except Exception:
                pass
        if self.window is None:
            return
        try:
            self.window.run_js(f"window.alert({json.dumps(text, ensure_ascii=False)});")
        except Exception:
            pass

    def _confirm_in_window(self, text: str, title: str = "小圆更新") -> bool:
        sys_name = platform.system().lower()
        if sys_name == "darwin":
            try:
                import AppKit
                from PyObjCTools import AppHelper

                done = threading.Event()
                result = [False]

                def _ask() -> None:
                    try:
                        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                        alert = AppKit.NSAlert.alloc().init()
                        alert.setMessageText_(title)
                        alert.setInformativeText_(text)
                        alert.addButtonWithTitle_("立即更新")
                        alert.addButtonWithTitle_("稍后")
                        resp = alert.runModal()
                        result[0] = (resp == AppKit.NSAlertFirstButtonReturn)
                    finally:
                        done.set()

                AppHelper.callAfter(_ask)
                done.wait(timeout=120)
                return result[0]
            except Exception:
                pass
        elif sys_name == "windows":
            try:
                import ctypes
                resp = ctypes.windll.user32.MessageBoxW(0, text, title, 0x24)  # type: ignore[attr-defined]
                return resp == 6
            except Exception:
                pass
        if self.window is None:
            return False
        try:
            self.window.show()
            return bool(self.window.evaluate_js(f"window.confirm({json.dumps(text, ensure_ascii=False)});"))
        except Exception:
            return False

    def quit_app(self) -> None:
        self._quitting = True
        self.stop_node_background()
        if self.hotkey is not None:
            self.hotkey.stop()
        if self.tray is not None:
            self.tray.stop()
        if self.quickbar_window is not None:
            try:
                self.quickbar_window.destroy()
            except Exception:
                pass
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass

    def _on_window_closing(self) -> bool:
        if self._quitting:
            return True
        if self.window is not None:
            self.window.hide()
        return False

    def _on_quickbar_closing(self) -> bool:
        if self._quitting:
            return True
        self.quickbar_hide()
        return False

    def _on_window_loaded(self) -> None:
        if self.window is None:
            return
        script = (
            "(() => {"
            "  document.documentElement.dataset.desktopShell = '1';"
            "  const btn = document.getElementById('get-app-link');"
            "  if (btn) btn.style.setProperty('display', 'none', 'important');"
            "  if (!document.getElementById('xy-desktop-shell-style')) {"
            "    const st = document.createElement('style');"
            "    st.id = 'xy-desktop-shell-style';"
            "    st.textContent = '#get-app-link{display:none !important;}';"
            "    (document.head || document.documentElement).appendChild(st);"
            "  }"
            "})();"
        )
        try:
            # run_js avoids eval(), keeping fallback injection compatible with `script-src 'self'`.
            self.window.run_js(script)
        except Exception:
            pass

    def run(self) -> int:
        show_setup = self.force_setup or not self.cfg.is_paired
        self._setup_active = show_setup
        setup_bridge = _SetupJsBridge(self)
        quickbar_bridge = _QuickbarJsBridge(self)
        if show_setup:
            self.window = webview.create_window(
                "小圆",
                html=render_setup_html(self.cfg, check_system_permissions()),
                width=1120,
                height=760,
                min_size=(820, 560),
                js_api=setup_bridge,
            )
        else:
            self.window = webview.create_window(
                "小圆",
                url=_with_desktop_shell_param(self.cfg.web_url),
                width=1120,
                height=760,
                min_size=(820, 560),
                js_api=setup_bridge,
            )
        assert self.window is not None
        self.window.events.closing += self._on_window_closing
        self.window.events.loaded += self._on_window_loaded

        self.quickbar_window = webview.create_window(
            "小圆快捷条",
            html=render_quickbar_html(),
            width=620,
            height=74,
            frameless=True,
            on_top=True,
            hidden=True,
            resizable=False,
            js_api=quickbar_bridge,
        )
        assert self.quickbar_window is not None
        self.quickbar_window.events.closing += self._on_quickbar_closing

        self.tray = TrayController(
            on_show_window=self.show_window,
            on_toggle_quickbar=self.toggle_quickbar,
            on_open_setup=self.open_setup,
            on_check_update=lambda: self.check_update_async(silent=False),
            on_set_mode=self.set_mode,
            on_toggle_pause=self.toggle_pause,
            on_abort=self.abort_now,
            on_toggle_autostart=self.toggle_autostart,
            on_quit=self.quit_app,
            get_state=self._get_node_state,
            get_autostart=is_autostart_enabled,
        )
        self.hotkey = GlobalHotkeyListener(on_trigger=self.toggle_quickbar)

        self._mac_app_delegate: object | None = None
        self._mac_delegate_preregistered = False

        def _apply_macos_dock_icon() -> None:
            if platform.system().lower() != "darwin":
                return
            icon_path = Path(__file__).parent / "assets" / "app.icns"
            if not icon_path.is_file():
                return
            try:
                import AppKit
                from PyObjCTools import AppHelper

                def _set_icon() -> None:
                    img = AppKit.NSImage.alloc().initWithContentsOfFile_(str(icon_path))
                    if img is not None:
                        AppKit.NSApplication.sharedApplication().setApplicationIconImage_(img)

                AppHelper.callAfter(_set_icon)
            except Exception as err:
                logger.debug("macos_dock_icon_skipped err=%s", type(err).__name__)

        def _install_macos_app_delegate() -> None:
            if platform.system().lower() != "darwin":
                return
            try:
                import AppKit
                import webview.platforms.cocoa as cocoa

                owner = self

                class _XiaoyuanMacAppDelegate(AppKit.NSObject):
                    def applicationShouldTerminate_(self, _app):
                        owner._quitting = True
                        owner.stop_node_background()
                        if owner.hotkey is not None:
                            owner.hotkey.stop()
                        if owner.tray is not None:
                            owner.tray.stop()
                        return AppKit.NSTerminateNow

                    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, has_visible):
                        if not has_visible:
                            owner.show_window()
                        return True

                    def applicationSupportsSecureRestorableState_(self, _app):
                        return True

                delegate = _XiaoyuanMacAppDelegate.alloc().init()
                owner._mac_app_delegate = delegate
                if hasattr(cocoa.BrowserView, "_shared_app_delegate"):
                    cocoa.BrowserView._shared_app_delegate = delegate
                    owner._mac_delegate_preregistered = True
            except Exception as err:
                logger.debug("macos_app_delegate_skipped err=%s", type(err).__name__)

        _install_macos_app_delegate()

        def _bind_macos_delegate_fallback() -> None:
            if platform.system().lower() != "darwin" or self._mac_delegate_preregistered:
                return
            if self._mac_app_delegate is None:
                return
            try:
                import AppKit
                from PyObjCTools import AppHelper

                delegate = self._mac_app_delegate
                AppHelper.callAfter(lambda: AppKit.NSApplication.sharedApplication().setDelegate_(delegate))
            except Exception:
                pass

        def _on_started() -> None:
            _apply_macos_dock_icon()
            _bind_macos_delegate_fallback()
            if self.tray is not None:
                self.tray.start()
            if self.hotkey is not None:
                self.hotkey.start()
            if self.cfg.is_paired and not show_setup:
                self.start_node_background()
            threading.Timer(5.0, lambda: self.check_update_async(silent=True)).start()

        storage_dir = self.config_path.parent / "webview_storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview.start(
            _on_started,
            user_agent=_desktop_user_agent(),
            private_mode=False,
            storage_path=str(storage_dir),
        )
        self.stop_node_background()
        if self.hotkey is not None:
            self.hotkey.stop()
        if self.tray is not None:
            self.tray.stop()
        return 0
