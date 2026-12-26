"""Minimal windowless system-tray companion for Xiaoyuan desktop_node.

Runs desktop_node quietly in the background with a lightweight menu-bar / tray icon:
- Status display (connected / paused / unpaired / reconnecting / mode)
- Open Xiaoyuan web workbench in the system default browser
- Pause / resume remote desktop control
- Switch between automatic guardrail (`auto`) and per-action confirmation (`confirm`)
- Persistent shell command toggle (disabled by default)
- One-time pairing via native input dialog (persisted in ~/.xiaoyuan/desktop_client.json)
- Toggle launch at login (macOS LaunchAgent / Windows HKCU Run)
- Quit cleanly
"""
from __future__ import annotations

import sys

# Line-1 interception for macOS `--hud-worker` subprocess: must run BEFORE importing pystray
# or attaching stdout log handlers so stdout stays strictly reserved for NDJSON.
if __name__ == "__main__" and "--hud-worker" in sys.argv[1:]:
    from desktop_node.hud_native import run_hud_worker_main

    raise SystemExit(run_hud_worker_main())

import argparse
import asyncio
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import socket
import subprocess
import threading
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import webbrowser

from desktop_node.platform_base import register_sensitive_path
from desktop_node.voice_capsule import (
    VoiceCapsuleController,
    check_macos_microphone_status,
    prompt_macos_accessibility_access,
    request_macos_microphone_access,
)

DEFAULT_WEB_URL = "https://ryan406.online/xiaoyuan/"
PRIMARY_CONFIG_PATH = Path.home() / ".xiaoyuan" / "desktop_client.json"
LEGACY_ALT_CONFIG_PATH = Path.home() / ".xiaoyuan-desktop" / "config.json"
VALID_MODES = frozenset({"off", "confirm", "auto"})
MACOS_LAUNCH_AGENT_LABEL = "com.xiaoyuan.tray"
WINDOWS_RUN_VALUE_NAME = "XiaoyuanTray"

logger = logging.getLogger("desktop_node.tray")


def _is_loopback_host(host: str | None) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if not clean:
        return False
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def normalize_web_url(raw: str | None, *, require_tls_non_loopback: bool = True) -> str:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_WEB_URL
    if "://" not in text:
        text = "https://" + text
    parsed = urlsplit(text)
    scheme = parsed.scheme.lower()
    if scheme in {"ws", "wss"}:
        scheme = "https" if scheme == "wss" else "http"
    if scheme not in {"http", "https"} or not parsed.netloc:
        return DEFAULT_WEB_URL
    if require_tls_non_loopback and scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise ValueError("跨网络地址必须使用 https:// 或 wss:// 加密连接（仅本地回环允许 http/ws）。")
    path = parsed.path or "/"
    if path.rstrip("/").endswith("/desktop/v1"):
        path = path.rstrip("/")[: -len("/desktop/v1")] or "/"
    if not path.endswith("/"):
        path += "/"
    return urlunsplit((scheme, parsed.netloc, path, "", ""))


def derive_ws_url(web_url: str) -> str:
    normalized = normalize_web_url(web_url)
    parsed = urlsplit(normalized)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    base_path = parsed.path.rstrip("/")
    return urlunsplit((ws_scheme, parsed.netloc, f"{base_path}/desktop/v1/", "", ""))


def resolve_config_path(explicit: str | None = None) -> Path:
    if explicit and explicit.strip():
        resolved = Path(explicit.strip()).expanduser()
    elif PRIMARY_CONFIG_PATH.exists():
        resolved = PRIMARY_CONFIG_PATH
    elif LEGACY_ALT_CONFIG_PATH.exists():
        resolved = LEGACY_ALT_CONFIG_PATH
    else:
        resolved = PRIMARY_CONFIG_PATH
    register_sensitive_path(resolved)
    register_sensitive_path(PRIMARY_CONFIG_PATH)
    register_sensitive_path(LEGACY_ALT_CONFIG_PATH)
    return resolved


def load_tray_config(path: Path) -> dict[str, Any]:
    register_sensitive_path(path)
    register_sensitive_path(PRIMARY_CONFIG_PATH)
    register_sensitive_path(LEGACY_ALT_CONFIG_PATH)
    target = path
    if not target.exists() and path == PRIMARY_CONFIG_PATH and LEGACY_ALT_CONFIG_PATH.exists():
        target = LEGACY_ALT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, ValueError, TypeError):
            raw = {}
    try:
        web_url = normalize_web_url(str(raw.get("web_url") or DEFAULT_WEB_URL))
    except ValueError:
        web_url = DEFAULT_WEB_URL
    token = str(raw.get("token") or "").strip()
    node_id = str(raw.get("node_id") or "").strip()[:64]
    node_name = str(raw.get("node_name") or "").strip()[:80]
    # Plan 3.0.3: preserve historical `confirm` mode instead of silently upgrading to `auto`.
    raw_mode = str(raw.get("control_mode") or raw.get("default_mode") or "auto").strip().lower()
    control_mode = raw_mode if raw_mode in VALID_MODES else "auto"
    allow_shell = bool(raw.get("allow_shell", False))
    allow_unverified_privacy_capture = bool(raw.get("allow_unverified_privacy_capture", False))
    try:
        idle = max(30.0, min(float(raw.get("idle_timeout_seconds") or 600.0), 3600.0))
    except (TypeError, ValueError):
        idle = 600.0
    return {
        "web_url": web_url,
        "ws_url": derive_ws_url(web_url),
        "token": token,
        "paired": bool(token),
        "node_id": node_id,
        "node_name": node_name or socket.gethostname(),
        "control_mode": control_mode,
        "allow_shell": allow_shell,
        "allow_unverified_privacy_capture": allow_unverified_privacy_capture,
        "idle_timeout_seconds": idle,
    }


def save_tray_config(path: Path, updates: dict[str, Any]) -> dict[str, Any]:
    register_sensitive_path(path)
    register_sensitive_path(PRIMARY_CONFIG_PATH)
    register_sensitive_path(LEGACY_ALT_CONFIG_PATH)
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError, TypeError):
            existing = {}

    clean_updates = dict(updates)
    if "web_url" in clean_updates and clean_updates["web_url"] is not None:
        new_web_url = normalize_web_url(str(clean_updates["web_url"]))
        clean_updates["web_url"] = new_web_url
        old_raw = str(existing.get("web_url") or "")
        try:
            old_web_url = normalize_web_url(old_raw, require_tls_non_loopback=False) if old_raw else ""
        except ValueError:
            old_web_url = old_raw.strip()
        # Changing server URL automatically clears the old token unless a fresh token is explicitly supplied.
        if old_web_url and new_web_url != old_web_url and not str(clean_updates.get("token") or "").strip():
            clean_updates["token"] = ""

    merged = {**existing, **clean_updates}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return load_tray_config(path)


def parse_pairing_text(text: str) -> dict[str, str] | None:
    """Parse pairing info from clipboard JSON, CLI command, or raw token."""
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("{") and raw.endswith("}"):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            token = str(data.get("token") or "").strip()
            server = str(data.get("web_url") or data.get("server") or "").strip()
            if token:
                out = {"token": token}
                if server:
                    out["web_url"] = normalize_web_url(server)
                return out

    token_match = re.search(r"--token(?:=|\s+)(['\"]?)([^\s'\"]+)\1", raw)
    server_match = re.search(r"--server(?:=|\s+)(['\"]?)([^\s'\"]+)\1", raw)
    if token_match:
        out = {"token": token_match.group(2).strip()}
        if server_match:
            out["web_url"] = normalize_web_url(server_match.group(2).strip())
        return out

    if re.fullmatch(r"[A-Za-z0-9._-]{16,128}", raw):
        return {"token": raw}
    return None


def _prompt_pairing_input(prefill: str = "") -> str | None:
    """Open a lightweight OS-native input dialog in a child process (non-blocking to tray UI)."""
    sys_name = platform.system().lower()
    try:
        if sys_name == "darwin":
            script = (
                'on run argv\n'
                '  set defaultText to item 1 of argv\n'
                '  display dialog "请粘贴小圆的配对密钥或连接命令（只需输入一次，后续自动连接）：" '
                'with title "小圆桌面助手 · 配对" default answer defaultText '
                'buttons {"取消", "确定"} default button "确定"\n'
                '  return text returned of result\n'
                'end run'
            )
            res = subprocess.run(
                ["osascript", "-e", script, "--", prefill],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            if res.returncode != 0:
                return None
            return res.stdout.strip()
        if sys_name == "windows":
            ps_script = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                "$prefill = $env:XIAOYUAN_PAIR_PREFILL; "
                "$ans = [Microsoft.VisualBasic.Interaction]::InputBox("
                "'请粘贴小圆的配对密钥或连接命令（只需输入一次，后续自动连接）：', "
                "'小圆桌面助手 · 配对', $prefill); "
                "if ($ans) { Write-Output $ans }"
            )
            env = {**os.environ, "XIAOYUAN_PAIR_PREFILL": prefill}
            res = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                text=True,
                env=env,
                timeout=300,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode != 0 or not res.stdout.strip():
                return None
            return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _autostart_program_args(config_path: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        args = [str(Path(sys.executable).resolve())]
    else:
        exe = Path(sys.executable).resolve()
        if platform.system().lower() == "windows" and exe.name.lower() == "python.exe":
            pythonw = exe.with_name("pythonw.exe")
            if pythonw.exists():
                exe = pythonw
        args = [str(exe), "-m", "desktop_node.tray"]
    if config_path != PRIMARY_CONFIG_PATH:
        args.extend(["--config", str(config_path)])
    return args


def _macos_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LAUNCH_AGENT_LABEL}.plist"


def is_autostart_enabled() -> bool:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return _macos_plist_path().is_file()
    if sys_name == "windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as key:
                val, _ = winreg.QueryValueEx(key, WINDOWS_RUN_VALUE_NAME)
                return bool(str(val).strip())
        except OSError:
            return False
    return False


def set_autostart_enabled(enabled: bool, config_path: Path) -> bool:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        plist_path = _macos_plist_path()
        if not enabled:
            plist_path.unlink(missing_ok=True)
            return False
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        program_args = _autostart_program_args(config_path)
        payload = {
            "Label": MACOS_LAUNCH_AGENT_LABEL,
            "ProgramArguments": program_args,
            "RunAtLoad": True,
            "KeepAlive": False,
        }
        if not getattr(sys, "frozen", False):
            payload["WorkingDirectory"] = str(Path(__file__).resolve().parents[1])
        plist_path.write_bytes(plistlib.dumps(payload))
        return True

    if sys_name == "windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if not enabled:
                    try:
                        winreg.DeleteValue(key, WINDOWS_RUN_VALUE_NAME)
                    except FileNotFoundError:
                        pass
                    return False
                cmd = subprocess.list2cmdline(_autostart_program_args(config_path))
                winreg.SetValueEx(key, WINDOWS_RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True
        except OSError as err:
            logger.warning("autostart_windows_failed err=%s", err)
            return is_autostart_enabled()

    return False


def _resolve_asset_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "desktop_node" / "assets"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "assets"


def _load_tray_image():
    from PIL import Image, ImageDraw

    asset_dir = _resolve_asset_dir()
    sys_name = platform.system().lower()
    candidates = (
        [asset_dir / "tray-macos.png", asset_dir / "tray.png", asset_dir / "icon.png"]
        if sys_name == "darwin"
        else [asset_dir / "tray.png", asset_dir / "icon.png"]
    )
    for path in candidates:
        if path.is_file():
            try:
                return Image.open(path).convert("RGBA")
            except OSError:
                continue

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 12, 56, 56), fill=(30, 30, 30, 255))
    draw.ellipse((20, 28, 28, 36), fill=(255, 255, 255, 255))
    draw.ellipse((36, 28, 44, 36), fill=(255, 255, 255, 255))
    return img


def _send_system_notification(title: str, message: str, icon=None) -> None:
    """Send a brief OS notification (only used for explicit user-triggered pairing feedback)."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        try:
            script = (
                "on run argv\n"
                "  display notification (item 2 of argv) with title (item 1 of argv)\n"
                "end run"
            )
            subprocess.Popen(
                ["osascript", "-e", script, "--", title, message],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    if icon is not None:
        try:
            icon.notify(message, title)
        except Exception:
            pass


def build_voice_launch_url(
    web_url: str,
    *,
    autostart: bool = True,
    mini: bool = True,
    capsule: bool = False,
) -> str:
    """Append voice-mode launch query params while preserving existing URL parts."""
    base = (web_url or DEFAULT_WEB_URL).strip() or DEFAULT_WEB_URL
    parts = urlsplit(base)
    params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k not in {"mode", "autostart", "mini", "capsule"}
    ]
    params.append(("mode", "voice"))
    if mini:
        params.append(("mini", "1"))
    if capsule:
        params.append(("capsule", "1"))
    if autostart:
        params.append(("autostart", "1"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _primary_screen_width() -> int:
    """Best-effort primary screen width in logical pixels for top-center capsule placement."""
    os_name = platform.system().lower()
    try:
        if os_name == "darwin":
            import AppKit  # type: ignore[import-not-found]

            ns_screen = getattr(AppKit, "NSScreen", None)
            screen = ns_screen.mainScreen() if ns_screen is not None else None
            if screen is not None:
                return max(640, int(screen.frame().size.width))
        elif os_name == "windows":
            import ctypes

            windll = getattr(ctypes, "windll", None)
            w = int(windll.user32.GetSystemMetrics(0)) if windll is not None else 0
            if w > 0:
                return w
    except Exception:
        pass
    return 1440


def _find_app_mode_browser(sys_name: str | None = None) -> str | None:
    """Locate an installed Chromium-family browser supporting `--app=` standalone windows."""
    os_name = (sys_name or platform.system()).lower()
    candidates: list[Path] = []
    if os_name == "darwin":
        app_dirs = [Path("/Applications"), Path.home() / "Applications"]
        bundles = (
            ("Google Chrome.app", "Google Chrome"),
            ("Microsoft Edge.app", "Microsoft Edge"),
            ("Brave Browser.app", "Brave Browser"),
            ("Chromium.app", "Chromium"),
        )
        for root in app_dirs:
            for bundle_name, exe_name in bundles:
                candidates.append(root / bundle_name / "Contents" / "MacOS" / exe_name)
    elif os_name == "windows":
        for exe in ("msedge.exe", "chrome.exe", "brave.exe"):
            found = shutil.which(exe)
            if found:
                return found
        roots = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")),
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")),
            Path(os.environ.get("LOCALAPPDATA", "")),
        ]
        rel_paths = (
            Path("Microsoft") / "Edge" / "Application" / "msedge.exe",
            Path("Google") / "Chrome" / "Application" / "chrome.exe",
            Path("BraveSoftware") / "Brave-Browser" / "Application" / "brave.exe",
        )
        for root in roots:
            if not str(root).strip():
                continue
            for rel in rel_paths:
                candidates.append(root / rel)
    else:
        for exe in ("google-chrome", "microsoft-edge", "chromium", "chromium-browser", "brave-browser"):
            found = shutil.which(exe)
            if found:
                return found
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


def open_voice_app_window(web_url: str, *, window_size: tuple[int, int] = (420, 230)) -> bool:
    """Fallback browser app-window launcher (Windows / Linux or when native macOS capsule is unavailable)."""
    target_url = build_voice_launch_url(web_url, autostart=True, mini=True, capsule=False)
    browser = _find_app_mode_browser()
    if browser:
        width, height = int(window_size[0]), int(window_size[1])
        pos_x = max(16, (_primary_screen_width() - width) // 2)
        pos_y = 34
        sys_name = platform.system().lower()
        cmd = [
            browser,
            f"--app={target_url}",
            f"--window-size={width},{height}",
            f"--window-position={pos_x},{pos_y}",
        ]
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys_name == "windows":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True
        try:
            subprocess.Popen(cmd, **popen_kwargs)
            return True
        except OSError as err:
            logger.warning("Failed to launch app-mode voice window via %s: %s", browser, err)
    webbrowser.open(target_url)
    return False


def inspect_macos_permissions() -> dict[str, Any]:
    """Inspect macOS microphone, screen recording, and accessibility permissions."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "darwin":
        return {"microphone": "authorized", "screen_recording": True, "accessibility": True, "missing": []}
    from desktop_node.platform_macos import MacOSDesktopAdapter

    adapter = MacOSDesktopAdapter()
    perms = adapter.check_permissions()
    mic_status = check_macos_microphone_status()
    missing: list[str] = []
    if mic_status in {"not_determined", "denied", "restricted"}:
        missing.append("microphone")
    if perms.get("screen_recording") is False:
        missing.append("screen_recording")
    if perms.get("accessibility") is False:
        missing.append("accessibility")
    return {
        "microphone": mic_status,
        "screen_recording": bool(perms.get("screen_recording", True)),
        "accessibility": bool(perms.get("accessibility", True)),
        "missing": missing,
    }


def _show_macos_alert(title: str, message: str, *, confirm_button: str = "", cancel_button: str = "好") -> bool:
    """Display a non-blocking macOS dialog via osascript; returns True if confirm_button was clicked."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "darwin":
        return False
    try:
        if confirm_button:
            script = (
                "on run argv\n"
                "  set dlgTitle to item 1 of argv\n"
                "  set dlgMsg to item 2 of argv\n"
                "  set btnCancel to item 3 of argv\n"
                "  set btnConfirm to item 4 of argv\n"
                "  set res to display dialog dlgMsg with title dlgTitle buttons {btnCancel, btnConfirm} default button btnConfirm\n"
                "  return button returned of res\n"
                "end run"
            )
            res = subprocess.run(
                ["osascript", "-e", script, "--", title, message, cancel_button, confirm_button],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            return res.returncode == 0 and res.stdout.strip() == confirm_button
        script = (
            "on run argv\n"
            "  set dlgTitle to item 1 of argv\n"
            "  set dlgMsg to item 2 of argv\n"
            "  set btnOk to item 3 of argv\n"
            "  display dialog dlgMsg with title dlgTitle buttons {btnOk} default button btnOk\n"
            "end run"
        )
        subprocess.run(
            ["osascript", "-e", script, "--", title, message, cancel_button],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False


def inspect_windows_permissions() -> dict[str, Any]:
    """Inspect Windows microphone privacy toggle and Edge WebView2 runtime availability."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "windows":
        return {"microphone": "authorized", "webview2": True, "missing": []}
    mic_status = "authorized"
    webview2_ok = False
    try:
        import winreg as _winreg

        winreg: Any = _winreg
        for subkey in (
            r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone",
            r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
        ):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                    val, _ = winreg.QueryValueEx(key, "Value")
                    if str(val).strip().lower() == "deny":
                        mic_status = "denied"
                        break
            except OSError:
                continue

        wv2_guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        for hive, path in (
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{wv2_guid}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{wv2_guid}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{wv2_guid}"),
        ):
            try:
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ) as key:
                    pv, _ = winreg.QueryValueEx(key, "pv")
                    if str(pv).strip() and str(pv).strip() != "0.0.0.0":
                        webview2_ok = True
                        break
            except OSError:
                continue
    except Exception:
        webview2_ok = True

    missing: list[str] = []
    if mic_status == "denied":
        missing.append("microphone")
    if not webview2_ok:
        missing.append("webview2")
    return {"microphone": mic_status, "webview2": webview2_ok, "missing": missing}


def _show_windows_alert(title: str, message: str, *, ask_confirm: bool = False) -> bool:
    """Display a native Win32 MessageBoxW dialog; returns True if Yes/OK clicked."""
    if os.environ.get("PYTEST_CURRENT_TEST") or platform.system().lower() != "windows":
        return False
    try:
        import ctypes

        windll: Any = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        flags = (0x00000004 | 0x00000030) if ask_confirm else (0x00000000 | 0x00000040)
        res = int(windll.user32.MessageBoxW(0, str(message), str(title), flags))
        return res == 6 if ask_confirm else True
    except Exception:
        return False


class TrayCompanion:
    """Runs DesktopNodeController in a background thread controlled by a minimal tray menu."""

    def __init__(self, config_path: Path, *, node_runner=None):
        self.config_path = config_path
        register_sensitive_path(config_path)
        self._node_runner = node_runner
        self._lock = threading.Lock()
        self._controller = None
        self._node_thread: threading.Thread | None = None
        self._cfg: dict[str, Any] = load_tray_config(config_path)
        self._icon = None
        self._autostart = is_autostart_enabled()
        self._notice: str = ""
        self._notify_next_result: bool = False
        self._missing_permissions: list[str] = []
        self._perm_check_lock = threading.Lock()
        self._voice_capsule = VoiceCapsuleController(
            on_exit=self._on_voice_capsule_exit,
            on_fallback=lambda _url: open_voice_app_window(self._cfg.get("web_url") or DEFAULT_WEB_URL),
        )

    def _on_voice_capsule_exit(self) -> None:
        with self._lock:
            ctrl = self._controller
        if ctrl is not None:
            ctrl.set_hud_suppressed(False)
        self._refresh_menu()

    def status_text(self) -> str:
        with self._lock:
            cfg = dict(self._cfg)
            ctrl = self._controller
            notice = self._notice
        if notice:
            return notice
        if not cfg["paired"]:
            return "未配对"
        if ctrl is None:
            return "启动中..."
        snap = ctrl.snapshot()
        if snap.get("paused"):
            return "已暂停操控"
        if snap.get("connected"):
            mode_labels = {"off": "已连接 · 仅查看", "confirm": "已连接 · 逐次确认", "auto": "已连接 · 自动护栏"}
            base = mode_labels.get(str(snap.get("mode") or "auto"), "已连接")
            if self._missing_permissions:
                return f"{base}（缺少系统权限）"
            if snap.get("degraded_notice"):
                return f"{base}（双击Esc降级）"
            return base
        if snap.get("last_error"):
            err_lower = str(snap.get("last_error") or "").lower()
            if any(k in err_lower for k in ("401", "403", "unauthorized", "forbidden", "invalid", "rejected")):
                return "配对密钥无效，请重新配对"
            return "连接断开，重试中..."
        return "正在连接..."

    def _dispatch_ui(self, fn) -> None:
        if platform.system().lower() == "darwin" and threading.current_thread() is not threading.main_thread():
            try:
                from PyObjCTools import AppHelper  # type: ignore[import-not-found]

                AppHelper.callAfter(fn)
                return
            except Exception:
                pass
        try:
            fn()
        except Exception:
            pass

    def _refresh_menu(self) -> None:
        icon = self._icon
        if icon is not None:
            self._dispatch_ui(icon.update_menu)

    def _on_state_change(self, snapshot: dict[str, Any]) -> None:
        notify_msg = ""
        with self._lock:
            self._notice = ""
            if self._notify_next_result:
                if snapshot.get("connected"):
                    self._notify_next_result = False
                    notify_msg = "已成功连接到小圆云端"
                elif snapshot.get("last_error"):
                    self._notify_next_result = False
                    err_lower = str(snapshot.get("last_error") or "").lower()
                    if any(k in err_lower for k in ("401", "403", "unauthorized", "forbidden", "invalid", "rejected")):
                        notify_msg = "配对密钥无效，请重新配对"
                    else:
                        notify_msg = "暂时无法连上小圆云端，正在自动重试"
        if notify_msg:
            _send_system_notification("小圆桌面助手", notify_msg, self._icon)
        self._refresh_menu()

    def start_node(self) -> None:
        from desktop_node.client import DesktopNodeController, run_node

        self.stop_node()
        with self._lock:
            self._cfg = load_tray_config(self.config_path)
            cfg = dict(self._cfg)
            ctrl = DesktopNodeController(
                initial_mode=cfg["control_mode"],
                on_state_change=self._on_state_change,
                allow_shell=cfg["allow_shell"],
            )
            self._controller = ctrl

        self._refresh_menu()
        if not cfg["paired"]:
            return

        runner_fn = self._node_runner or run_node

        def _worker() -> None:
            try:
                asyncio.run(
                    runner_fn(
                        server=cfg["ws_url"],
                        token=cfg["token"],
                        node_id=cfg["node_id"] or None,
                        name=cfg["node_name"] or None,
                        allow_shell=cfg["allow_shell"],
                        show_hud=True,
                        control_mode=cfg["control_mode"],
                        idle_timeout_seconds=cfg["idle_timeout_seconds"],
                        controller=ctrl,
                        allow_unverified_privacy_capture=cfg["allow_unverified_privacy_capture"],
                        config_path=self.config_path,
                    )
                )
            except Exception as err:
                logger.warning("tray_node_stopped err=%s", err)
                ctrl.notify(connected=False, last_error=f"{type(err).__name__}: {err}")

        thread = threading.Thread(target=_worker, name="xiaoyuan-tray-node", daemon=True)
        with self._lock:
            self._node_thread = thread
        thread.start()

    def stop_node(self) -> None:
        with self._lock:
            ctrl = self._controller
            thread = self._node_thread
            self._node_thread = None
        if ctrl is not None:
            ctrl.stop()
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def open_web(self, *_args) -> None:
        with self._lock:
            url = self._cfg.get("web_url") or DEFAULT_WEB_URL
        webbrowser.open(url)

    def open_voice(self, *_args) -> None:
        with self._lock:
            url = self._cfg.get("web_url") or DEFAULT_WEB_URL
            token = str(self._cfg.get("token") or "").strip()
            ctrl = self._controller
        if platform.system().lower() in {"darwin", "windows"}:
            if self._voice_capsule.is_running():
                self._voice_capsule.stop()
                if ctrl is not None:
                    ctrl.set_hud_suppressed(False)
                self._refresh_menu()
                return
            capsule_url = build_voice_launch_url(url, autostart=True, mini=True, capsule=True)
            if self._voice_capsule.start(capsule_url, token=token):
                if ctrl is not None:
                    ctrl.set_hud_suppressed(True)
                self._refresh_menu()
                return
        open_voice_app_window(url)

    def toggle_pause(self, *_args) -> None:
        with self._lock:
            ctrl = self._controller
        if ctrl is None:
            return
        ctrl.request_pause(not ctrl.paused)
        self._refresh_menu()

    def toggle_control_mode(self, *_args) -> None:
        """Toggle between `auto` (automatic guardrail) and `confirm` (per-action confirmation)."""
        with self._lock:
            current = self._controller.mode if self._controller is not None else str(self._cfg.get("control_mode") or "auto")
            next_mode = "auto" if current == "confirm" else "confirm"
            self._cfg = save_tray_config(
                self.config_path,
                {"control_mode": next_mode, "default_mode": next_mode},
            )
            ctrl = self._controller
        if ctrl is not None:
            ctrl.request_mode(next_mode)
        self._refresh_menu()

    def toggle_allow_shell(self, *_args) -> None:
        """Persistently toggle `allow_shell`; disabling revokes permission & cancels queued commands immediately."""
        with self._lock:
            current = bool(self._cfg.get("allow_shell", False))
            next_val = not current
            self._cfg = save_tray_config(self.config_path, {"allow_shell": next_val})
            ctrl = self._controller
        if ctrl is not None:
            ctrl.request_allow_shell(next_val)
        self._refresh_menu()

    def check_permissions(self, *_args, interactive: bool = True) -> None:
        """Inspect OS permissions/readiness and guide the user directly to the missing Settings pane."""
        sys_name = platform.system().lower()
        if sys_name not in {"darwin", "windows"} or os.environ.get("PYTEST_CURRENT_TEST"):
            return

        def _worker() -> None:
            if not self._perm_check_lock.acquire(blocking=False):
                return
            try:
                if sys_name == "windows":
                    info = inspect_windows_permissions()
                    missing = list(info.get("missing") or [])
                    with self._lock:
                        self._missing_permissions = missing
                    self._refresh_menu()
                    if not missing:
                        if interactive:
                            _show_windows_alert(
                                "小圆桌面助手 · 权限检查",
                                "全部权限与运行环境已就绪（麦克风隐私、WebView2 悬浮胶囊）。",
                            )
                        return
                    lines = []
                    if "microphone" in missing:
                        lines.append("• 麦克风权限（系统隐私设置中未允许桌面应用访问麦克风）")
                    if "webview2" in missing:
                        lines.append("• Microsoft Edge WebView2 运行时（缺少时悬浮胶囊将自动降级为浏览器小窗）")
                    msg = (
                        "检测到以下项目未就绪：\n"
                        + "\n".join(lines)
                        + ("\n\n是否立即打开 Windows 麦克风隐私设置？" if "microphone" in missing else "")
                    )
                    if "microphone" in missing:
                        if _show_windows_alert("小圆桌面助手 · 权限检查", msg, ask_confirm=True):
                            try:
                                os.startfile("ms-settings:privacy-microphone")  # type: ignore[attr-defined]
                            except OSError:
                                webbrowser.open("ms-settings:privacy-microphone")
                    elif interactive:
                        _show_windows_alert("小圆桌面助手 · 权限检查", msg, ask_confirm=False)
                    return

                from desktop_node.platform_macos import MacOSDesktopAdapter

                info = inspect_macos_permissions()
                missing = list(info.get("missing") or [])
                with self._lock:
                    self._missing_permissions = missing
                self._refresh_menu()
                if not missing:
                    if interactive:
                        _show_macos_alert(
                            "小圆桌面助手 · 权限检查",
                            "全部权限已就绪（麦克风、录屏与系统录音、辅助功能）。",
                        )
                    return

                labels = {
                    "microphone": "麦克风（顶部语音对话）",
                    "screen_recording": "录屏与系统录音（看清屏幕窗口）",
                    "accessibility": "辅助功能（点击与键盘输入）",
                }
                lines = [f"• {labels.get(k, k)}" for k in missing]
                msg = (
                    "检测到尚未开启以下系统权限：\n"
                    + "\n".join(lines)
                    + "\n\n点击「前往设置」将直接打开对应隐私界面。"
                    + "如果刚更新过安装包，请在列表里先点「-」移除旧的 XiaoyuanTray，再点「+」重新添加并重启应用。"
                )
                if not _show_macos_alert(
                    "小圆桌面助手 · 权限检查",
                    msg,
                    confirm_button="前往设置",
                    cancel_button="稍后再说",
                ):
                    return

                if "microphone" in missing and info.get("microphone") == "not_determined":
                    request_macos_microphone_access()
                if "screen_recording" in missing:
                    MacOSDesktopAdapter.request_screen_recording_access()
                if "accessibility" in missing:
                    prompt_macos_accessibility_access()

                first_pane = missing[0]
                if first_pane == "microphone" and info.get("microphone") == "not_determined" and len(missing) > 1:
                    first_pane = missing[1]
                MacOSDesktopAdapter.open_privacy_settings(first_pane)
            finally:
                self._perm_check_lock.release()

        threading.Thread(target=_worker, name="xiaoyuan-tray-perm-check", daemon=True).start()

    def prompt_pairing(self, *_args) -> None:
        def _worker() -> None:
            raw = _prompt_pairing_input()
            if raw is None:
                return
            try:
                parsed = parse_pairing_text(raw)
            except ValueError as err:
                with self._lock:
                    self._notice = str(err)
                self._refresh_menu()
                return
            if not parsed:
                with self._lock:
                    self._notice = "输入内容不是有效的配对信息"
                self._refresh_menu()
                return
            try:
                save_tray_config(self.config_path, parsed)
            except ValueError as err:
                with self._lock:
                    self._notice = str(err)
                self._refresh_menu()
                return
            with self._lock:
                self._notice = ""
                self._notify_next_result = True
            self.start_node()

        threading.Thread(target=_worker, name="xiaoyuan-pair-dialog", daemon=True).start()

    def toggle_autostart(self, *_args) -> None:
        self._autostart = set_autostart_enabled(not self._autostart, self.config_path)
        self._refresh_menu()

    def quit(self, *_args) -> None:
        self._voice_capsule.stop()
        self.stop_node()
        icon = self._icon
        if icon is not None:
            self._dispatch_ui(icon.stop)

    def _is_paused(self) -> bool:
        with self._lock:
            ctrl = self._controller
        return bool(ctrl and ctrl.paused)

    def _is_paired(self) -> bool:
        with self._lock:
            return bool(self._cfg.get("paired"))

    def _current_mode(self) -> str:
        with self._lock:
            if self._controller is not None:
                return str(self._controller.mode or "auto")
            return str(self._cfg.get("control_mode") or "auto")

    def _allow_shell_enabled(self) -> bool:
        with self._lock:
            return bool(self._cfg.get("allow_shell", False))

    def run(self) -> int:
        import pystray

        image = _load_tray_image()
        settings_items = [
            pystray.MenuItem(
                lambda _item: "切换为自动护栏" if self._current_mode() == "confirm" else "切换为逐次确认",
                self.toggle_control_mode,
                enabled=lambda _item: self._is_paired(),  # type: ignore[arg-type]
            ),
            pystray.MenuItem(
                "允许终端命令",
                self.toggle_allow_shell,
                checked=lambda _item: self._allow_shell_enabled(),
            ),
        ]
        if platform.system().lower() in {"darwin", "windows"}:
            settings_items.append(
                pystray.MenuItem("检查系统权限...", lambda *_a: self.check_permissions(interactive=True))
            )
        settings_items.extend([
            pystray.MenuItem(
                lambda _item: "重新配对..." if self._is_paired() else "配对连接...",
                self.prompt_pairing,
            ),
            pystray.MenuItem(
                "开机自动启动",
                self.toggle_autostart,
                checked=lambda _item: self._autostart,
            ),
        ])
        settings_menu = pystray.Menu(*settings_items)
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: self.status_text(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda _item: "结束语音对话" if self._voice_capsule.is_running() else "开始语音对话",
                self.open_voice,
                default=True,
            ),
            pystray.MenuItem("打开小圆网页", self.open_web),
            pystray.MenuItem(
                lambda _item: "继续操控" if self._is_paused() else "暂停操控",
                self.toggle_pause,
                enabled=lambda _item: self._is_paired(),  # type: ignore[arg-type]
            ),
            pystray.MenuItem("设置", settings_menu),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self.quit),
        )
        icon = pystray.Icon("xiaoyuan-tray", image, "小圆桌面助手", menu)
        self._icon = icon

        def _setup(tray_icon) -> None:
            def _activate_on_main() -> None:
                tray_icon.visible = True
                # macOS template icon auto-adapts to light/dark menu bar
                if platform.system().lower() == "darwin":
                    try:
                        img_obj = getattr(tray_icon, "_icon_image", None)
                        if img_obj is not None and hasattr(img_obj, "setTemplate_"):
                            img_obj.setTemplate_(True)
                    except Exception:
                        pass
                tray_icon.update_menu()

            self._dispatch_ui(_activate_on_main)
            self.start_node()
            if platform.system().lower() in {"darwin", "windows"} and not os.environ.get("PYTEST_CURRENT_TEST"):
                threading.Timer(1.8, lambda: self.check_permissions(interactive=False)).start()

        try:
            icon.run(setup=_setup)
        finally:
            self.stop_node()
        return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--hud-worker" in raw_argv:
        from desktop_node.hud_native import run_hud_worker_main

        return run_hud_worker_main()

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        log_path = Path.home() / ".xiaoyuan" / "tray.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_path, maxBytes=256 * 1024, backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )
    parser = argparse.ArgumentParser(description="Xiaoyuan minimal system-tray companion")
    parser.add_argument("--config", default="", help="Path to desktop client config JSON")
    parser.add_argument("--server", default="", help="Optional web/ws server URL to save before starting")
    parser.add_argument("--token", default="", help="Optional node pairing token to save before starting")
    parser.add_argument("--autostart", choices=["on", "off"], default="", help="Configure launch at login and exit")
    args = parser.parse_args(raw_argv)

    cfg_path = resolve_config_path(args.config)
    updates: dict[str, Any] = {}
    if args.server.strip():
        try:
            updates["web_url"] = normalize_web_url(args.server)
        except ValueError as err:
            print(str(err), file=sys.stderr)
            return 2
    if args.token.strip():
        updates["token"] = args.token.strip()
    if updates:
        save_tray_config(cfg_path, updates)

    if args.autostart:
        enabled = set_autostart_enabled(args.autostart == "on", cfg_path)
        print(f"autostart={'on' if enabled else 'off'}")
        return 0

    app = TrayCompanion(cfg_path)
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
