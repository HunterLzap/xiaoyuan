"""Windows desktop control & screenshot adapter using built-in Win32 ctypes and PowerShell/.NET."""
from __future__ import annotations

import base64
from collections.abc import Callable
import ctypes
from ctypes import wintypes
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from .platform_base import (
    DesktopAdapter,
    DesktopRpcError,
    check_stop_flag,
    resolve_safe_path,
    sleep_interruptible,
)

_VK_MAP: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "option": 0x12,
    "esc": 0x1B, "escape": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "delete": 0x2E, "win": 0x5B, "super": 0x5B, "cmd": 0x5B, "command": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE,
    ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    _VK_MAP[_c] = ord(_c.upper())

_MODIFIERS = {"ctrl", "control", "shift", "alt", "option", "win", "super", "cmd", "command"}
_WIN_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "飞书": ("Feishu", "Lark", "飞书"),
    "feishu": ("Feishu", "Lark", "飞书"),
    "lark": ("Lark", "Feishu"),
    "微信": ("WeChat", "Weixin", "微信"),
    "wechat": ("WeChat", "Weixin"),
    "企业微信": ("WXWork", "WeCom", "企业微信"),
    "钉钉": ("DingTalk", "钉钉"),
    "腾讯会议": ("wemeetapp", "Tencent Meeting", "腾讯会议"),
    "谷歌浏览器": ("chrome", "Google Chrome"),
    "chrome": ("chrome", "Google Chrome"),
    "浏览器": ("msedge", "chrome", "Microsoft Edge"),
    "edge": ("msedge", "Microsoft Edge"),
    "记事本": ("notepad", "Notepad"),
    "计算器": ("calc", "Calculator", "计算器"),
    "画图": ("mspaint", "Paint", "画图"),
    "截图": ("SnippingTool", "ScreenSketch", "截图工具"),
    "终端": ("wt", "WindowsTerminal", "powershell", "cmd"),
    "资源管理器": ("explorer",),
    "设置": ("ms-settings:", "Settings"),
    "剪映": ("JianyingPro", "CapCut", "剪映专业版"),
    "wps": ("wps", "WPS Office"),
    "qq": ("QQ",),
    "网易云音乐": ("cloudmusic", "网易云音乐"),
    "qq音乐": ("QQMusic", "QQ音乐"),
    "vscode": ("Code", "Visual Studio Code"),
    "百度网盘": ("BaiduNetdisk", "百度网盘"),
}
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_WHEEL = 0x0800
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_CREATE_NO_WINDOW = 0x08000000


def _ensure_dpi_aware() -> None:
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        elif hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def _win32_open_clipboard(user32, retries: int = 5) -> bool:
    for attempt in range(retries):
        if user32.OpenClipboard(None):
            return True
        if attempt + 1 < retries:
            time.sleep(0.015)
    return False


def _win32_clipboard_get() -> str | None:
    """In-process Win32 ctypes clipboard read (avoids powershell.exe cold start)."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        if not _win32_open_clipboard(user32):
            return None
        try:
            if not user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
                return ""
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _win32_clipboard_set(text: str) -> bool:
    """In-process Win32 ctypes clipboard write (avoids powershell.exe cold start)."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p

        raw = text.encode("utf-16-le") + b"\x00\x00"
        hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, raw, len(raw))
        finally:
            kernel32.GlobalUnlock(hmem)

        if not _win32_open_clipboard(user32):
            kernel32.GlobalFree(hmem)
            return False
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                kernel32.GlobalFree(hmem)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _capture_pil_imagegrab(
    max_w: int, max_h: int, quality: int,
) -> tuple[bytes, int, int, Any] | None:
    """In-process GDI screen capture via Pillow ImageGrab (zero powershell.exe cold start)."""
    try:
        from PIL import Image, ImageGrab
    except ImportError:
        return None
    try:
        img = ImageGrab.grab()
        rgb = img.convert("RGB")
        w, h = rgb.size
        if w > max_w or h > max_h:
            ratio = min(max_w / max(w, 1), max_h / max(h, 1))
            target_w = max(1, round(w * ratio))
            target_h = max(1, round(h * ratio))
            rgb = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS)
            w, h = rgb.size
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), w, h, rgb
    except Exception:
        return None


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


class WindowsDesktopAdapter(DesktopAdapter):
    os_name = "windows"

    def __init__(self):
        _ensure_dpi_aware()

    def screen_size(self) -> dict[str, int]:
        _ensure_dpi_aware()
        user32 = ctypes.windll.user32
        return {"width": int(user32.GetSystemMetrics(0)), "height": int(user32.GetSystemMetrics(1))}

    def active_window(self) -> dict[str, str]:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        title = ""
        app_name = ""
        if hwnd:
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
            try:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
                if pid.value:
                    kernel32.OpenProcess.restype = wintypes.HANDLE
                    handle = kernel32.OpenProcess(0x1000, False, pid.value)
                    if handle:
                        proc_handle = wintypes.HANDLE(handle)
                        try:
                            exe_buf = ctypes.create_unicode_buffer(1024)
                            size = wintypes.DWORD(len(exe_buf))
                            if kernel32.QueryFullProcessImageNameW(proc_handle, 0, exe_buf, ctypes.byref(size)):
                                app_name = Path(exe_buf.value).stem
                        finally:
                            kernel32.CloseHandle(proc_handle)
            except (AttributeError, OSError):
                app_name = ""
        return {"app": app_name, "title": title}

    def visible_windows_checked(self) -> tuple[list[dict[str, Any]], bool]:
        _ensure_dpi_aware()
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
        except Exception:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                return ([], True)
            return ([], False)
        windows: list[dict[str, Any]] = []

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                rect = _RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                w = int(rect.right - rect.left)
                h = int(rect.bottom - rect.top)
                if w < 40 or h < 40:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                app_name = ""
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
                if pid.value:
                    kernel32.OpenProcess.restype = wintypes.HANDLE
                    handle = kernel32.OpenProcess(0x1000, False, pid.value)
                    if handle:
                        proc_handle = wintypes.HANDLE(handle)
                        try:
                            exe_buf = ctypes.create_unicode_buffer(1024)
                            size = wintypes.DWORD(len(exe_buf))
                            if kernel32.QueryFullProcessImageNameW(proc_handle, 0, exe_buf, ctypes.byref(size)):
                                app_name = Path(exe_buf.value).stem
                        finally:
                            kernel32.CloseHandle(proc_handle)
                windows.append({
                    "app": app_name,
                    "title": title,
                    "x": rect.left + w / 2.0,
                    "y": rect.top + h / 2.0,
                    "width": w,
                    "height": h,
                })
            except Exception:
                pass
            return True

        try:
            ok = bool(user32.EnumWindows(enum_proc_t(_cb), 0))
            if not ok and not windows:
                return ([], False)
        except Exception:
            return ([], False)
        return (windows, True)

    def visible_windows(self) -> list[dict[str, Any]]:
        wins, _ok = self.visible_windows_checked()
        return wins

    def capture_screenshot(self, max_width: int = 1280, max_height: int = 800, quality: int = 80) -> dict[str, Any]:
        screen = self.screen_size()
        active = self.active_window()
        max_w = max(320, min(int(max_width), 1920))
        max_h = max(240, min(int(max_height), 1200))
        q = max(40, min(int(quality), 95))

        grabbed = _capture_pil_imagegrab(max_w, max_h, q)
        if grabbed is not None:
            raw_bytes, img_w, img_h, pil_image = grabbed
            ui = self.ui_tree()
            return {
                "image_base64": base64.b64encode(raw_bytes).decode("ascii"),
                "mime_type": "image/jpeg",
                "image_width": img_w,
                "image_height": img_h,
                "screen_width": screen["width"],
                "screen_height": screen["height"],
                "active_window": active,
                "focused_element": ui.get("focused"),
                "ui_elements": ui.get("elements") or [],
                "password_rects": ui.get("password_rects") or [],
                "ui_tree_available": bool(ui.get("available", True)),
                "_pil_image": pil_image,
            }

        ps = (
            "try {"
            "  Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class XyDpi { [DllImport(\"user32.dll\")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v); [DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); }' -ErrorAction SilentlyContinue;"
            "  if (-not [XyDpi]::SetProcessDpiAwarenessContext([IntPtr](-4))) { [void][XyDpi]::SetProcessDPIAware() }"
            "} catch {};"
            "Add-Type -AssemblyName System.Drawing;"
            "$w = " + str(screen["width"]) + "; $h = " + str(screen["height"]) + ";"
            "$bmp = New-Object System.Drawing.Bitmap($w, $h);"
            "$g = [System.Drawing.Graphics]::FromImage($bmp);"
            "$g.CopyFromScreen(0, 0, 0, 0, $bmp.Size);"
            "$g.Dispose();"
            "$tw = $w; $th = $h;"
            "if ($w -gt " + str(max_w) + " -or $h -gt " + str(max_h) + ") {"
            "  $rx = " + str(max_w) + " / [double]$w; $ry = " + str(max_h) + " / [double]$h;"
            "  $r = [Math]::Min($rx, $ry);"
            "  $tw = [Math]::Max(1, [int][Math]::Round($w * $r));"
            "  $th = [Math]::Max(1, [int][Math]::Round($h * $r));"
            "  $scaled = New-Object System.Drawing.Bitmap($tw, $th);"
            "  $sg = [System.Drawing.Graphics]::FromImage($scaled);"
            "  $sg.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic;"
            "  $sg.DrawImage($bmp, 0, 0, $tw, $th);"
            "  $sg.Dispose(); $bmp.Dispose(); $bmp = $scaled;"
            "}"
            "$ms = New-Object System.IO.MemoryStream;"
            "$codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1;"
            "$ep = New-Object System.Drawing.Imaging.EncoderParameters(1);"
            "$ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]" + str(q) + ");"
            "$bmp.Save($ms, $codec, $ep);"
            "$bmp.Dispose();"
            "$out = @{ width = $tw; height = $th; b64 = [Convert]::ToBase64String($ms.ToArray()) };"
            "$ms.Dispose();"
            "$out | ConvertTo-Json -Compress"
        )
        run_kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 15,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = _CREATE_NO_WINDOW
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], **run_kwargs)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise DesktopRpcError("screen_capture_failed", proc.stderr.strip() or "Windows 截屏失败。")
        data = json.loads(proc.stdout.strip())
        ui = self.ui_tree()
        return {
            "image_base64": data["b64"],
            "mime_type": "image/jpeg",
            "image_width": int(data["width"]),
            "image_height": int(data["height"]),
            "screen_width": screen["width"],
            "screen_height": screen["height"],
            "active_window": active,
            "focused_element": ui.get("focused"),
            "ui_elements": ui.get("elements") or [],
            "password_rects": ui.get("password_rects") or [],
            "ui_tree_available": bool(ui.get("available", True)),
        }

    def clipboard_get(self) -> dict[str, str]:
        native = _win32_clipboard_get()
        if native is not None:
            return {"text": native[:10000], "truncated": str(len(native) > 10000).lower()}
        ps = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"
        run_kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 5,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = _CREATE_NO_WINDOW
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], **run_kwargs)
        if proc.returncode != 0:
            raise DesktopRpcError("clipboard_failed", proc.stderr.strip() or "读取剪贴板失败。")
        text = proc.stdout.rstrip("\r\n")
        return {"text": text[:10000], "truncated": str(len(text) > 10000).lower()}

    def clipboard_set(self, text: str) -> dict[str, Any]:
        if _win32_clipboard_set(text):
            return {"ok": True, "length": len(text)}
        ps = "[Console]::InputEncoding = [Text.Encoding]::UTF8; $t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t"
        run_kwargs: dict[str, Any] = {
            "input": text,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "timeout": 5,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = _CREATE_NO_WINDOW
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], **run_kwargs)
        if proc.returncode != 0:
            raise DesktopRpcError("clipboard_failed", proc.stderr.strip() or "写入剪贴板失败。")
        return {"ok": True, "length": len(text)}

    def _resolve_windows_app(self, target: str) -> tuple[str, str] | None:
        clean = (target or "").strip()
        lowered = clean.lower()
        candidates: list[str] = [clean]
        for key, vals in _WIN_APP_ALIASES.items():
            if lowered == key.lower() or key.lower() in lowered:
                candidates.extend(vals)
        roots: list[Path] = [Path.home() / "Desktop"]
        for env_key, sub in (
            ("ProgramData", Path("Microsoft") / "Windows" / "Start Menu" / "Programs"),
            ("AppData", Path("Microsoft") / "Windows" / "Start Menu" / "Programs"),
            ("PUBLIC", Path("Desktop")),
        ):
            val = os.environ.get(env_key, "").strip()
            if val:
                roots.append(Path(val) / sub)
        shortcuts: list[Path] = []
        for root in roots:
            if root and root.exists():
                for ext in ("*.lnk", "*.url"):
                    shortcuts.extend(p for p in root.rglob(ext))
        for cand in candidates:
            cl = cand.lower()
            for sc in shortcuts:
                if sc.stem.lower() == cl:
                    return ("file", str(sc))
        for cand in candidates:
            cl = cand.lower()
            for sc in shortcuts:
                if cl in sc.stem.lower():
                    return ("file", str(sc))
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                sub = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
                try:
                    with winreg.OpenKey(hive, sub) as key_handle:
                        idx = 0
                        while True:
                            try:
                                name = winreg.EnumKey(key_handle, idx)
                                idx += 1
                            except OSError:
                                break
                            stem = Path(name).stem.lower()
                            if any(c.lower() == stem or c.lower() in stem for c in candidates):
                                with winreg.OpenKey(key_handle, name) as exe_key:
                                    exe_path, _ = winreg.QueryValueEx(exe_key, "")
                                    if isinstance(exe_path, str) and exe_path.strip():
                                        return ("file", exe_path.strip().strip('"'))
                except OSError:
                    continue
        except ImportError:
            pass
        try:
            ps = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                apps = json.loads(proc.stdout.strip())
                if isinstance(apps, dict):
                    apps = [apps]
                if isinstance(apps, list):
                    for cand in candidates:
                        cl = cand.lower()
                        for app in apps:
                            app_name = str(app.get("Name") or "").strip().lower()
                            app_id = str(app.get("AppID") or "").strip()
                            if app_id and (app_name == cl or cl in app_name):
                                return ("uwp", app_id)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            pass
        return None

    def open_target(self, target: str, kind: str = "auto") -> dict[str, Any]:
        clean = (target or "").strip()
        if not clean:
            raise DesktopRpcError("invalid_target", "打开目标不能为空。")
        parsed = urlsplit(clean)
        is_url = kind == "url" or (kind == "auto" and parsed.scheme in {"http", "https"} and bool(parsed.netloc))
        if kind == "url" and parsed.scheme not in {"http", "https"}:
            raise DesktopRpcError("invalid_url", "仅允许打开 http:// 或 https:// 网址。")
        try:
            if is_url:
                os.startfile(clean)
            elif kind == "path" or clean.startswith(("~", "\\\\")) or (len(clean) >= 2 and clean[1] == ":"):
                resolved = resolve_safe_path(clean)
                if not resolved.exists():
                    raise DesktopRpcError("not_found", f"路径不存在：{resolved}")
                os.startfile(str(resolved))
            else:
                candidate = Path(clean).expanduser()
                if candidate.exists():
                    os.startfile(str(candidate))
                else:
                    found = self._resolve_windows_app(clean)
                    if found is not None:
                        mode, target_ref = found
                        if mode == "uwp":
                            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target_ref}"], shell=False)
                        else:
                            os.startfile(target_ref)
                        time.sleep(0.7)
                        return {"ok": True, "opened": target_ref, "requested": clean}
                    aliases = _WIN_APP_ALIASES.get(clean.lower(), ())
                    launch_name = aliases[0] if aliases else clean
                    if launch_name.endswith(":") and launch_name in {"ms-settings:"}:
                        os.startfile(launch_name)
                    else:
                        resolved_exe = shutil.which(launch_name)
                        if resolved_exe:
                            subprocess.Popen([resolved_exe], shell=False)
                        elif re.fullmatch(r"[A-Za-z0-9._ -]{1,80}", launch_name):
                            # Use ShellExecute directly without cmd.exe so metacharacters can never inject commands.
                            os.startfile(launch_name)
                        else:
                            raise DesktopRpcError("open_failed", f"未找到可安全打开的应用：{clean}")
                    time.sleep(0.7)
        except OSError as error:
            raise DesktopRpcError("open_failed", f"打开失败：{error}") from None
        return {"ok": True, "opened": clean}

    def _focus_window(self, text: str | None) -> dict[str, Any]:
        target = (text or "").strip().casefold()
        if not target:
            raise DesktopRpcError("invalid_args", "focus_window 需要窗口标题或应用名。")
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        kernel32.OpenProcess.restype = wintypes.HANDLE
        user32.GetForegroundWindow.restype = wintypes.HWND
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        found = None

        @callback
        def match_window(hwnd, _):
            nonlocal found
            window = wintypes.HWND(hwnd)
            if not user32.IsWindowVisible(window):
                return True
            length = user32.GetWindowTextLengthW(window)
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(window, title, length + 1)
            if target not in title.value.casefold():
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
                handle = kernel32.OpenProcess(0x1000, False, pid)
                if not handle:
                    return True
                process = wintypes.HANDLE(handle)
                try:
                    executable = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(len(executable))
                    if (not kernel32.QueryFullProcessImageNameW(process, 0, executable, ctypes.byref(size))
                            or target not in Path(executable.value).name.casefold()):
                        return True
                finally:
                    kernel32.CloseHandle(process)
            found = hwnd
            return False

        user32.EnumWindows(match_window, 0)
        if found is None:
            raise DesktopRpcError("window_not_found", "未找到匹配的已打开窗口。")
        window = wintypes.HWND(found)
        if user32.IsIconic(window):
            user32.ShowWindow(window, 9)
        if not user32.SetForegroundWindow(window) and user32.GetForegroundWindow() != found:
            raise DesktopRpcError("window_focus_failed", "Windows 拒绝将匹配的窗口切到前台。")
        return {"ok": True, "action": "focus_window", **self.post_action_readback()}

    @staticmethod
    def _set_cursor_pos(user32, x: int, y: int) -> None:
        ok = user32.SetCursorPos(int(x), int(y))
        if not ok:
            raise DesktopRpcError(
                "gui_cursor_failed",
                f"Windows 移动鼠标至 ({int(x)}, {int(y)}) 失败（可能被高权限窗口或锁屏拦截）。",
            )

    @staticmethod
    def _send_inputs(user32, events: list[_INPUT], *, held_modifiers: list[int] | None = None) -> None:
        if not events:
            return
        arr = (_INPUT * len(events))(*events)
        sent = user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))
        if sent != len(events):
            # Best-effort release of any modifier keys so partial sends never leave Ctrl/Alt/Shift stuck.
            mods_to_release = list(dict.fromkeys(held_modifiers or ()))
            if mods_to_release:
                rel_events: list[_INPUT] = []
                for vk in reversed(mods_to_release):
                    ev = _INPUT(type=_INPUT_KEYBOARD)
                    ev.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=_KEYEVENTF_KEYUP, time=0, dwExtraInfo=None)
                    rel_events.append(ev)
                try:
                    rel_arr = (_INPUT * len(rel_events))(*rel_events)
                    user32.SendInput(len(rel_events), rel_arr, ctypes.sizeof(_INPUT))
                except Exception:
                    pass
            raise DesktopRpcError(
                "gui_send_input_failed",
                f"Windows 键盘输入未完整送达（已发送 {sent}/{len(events)}，可能被高权限窗口 UIPI 拦截）。",
            )

    def gui_action(
        self,
        action: str,
        *,
        x: int | None = None,
        y: int | None = None,
        text: str | None = None,
        keys: list[str] | None = None,
        scroll_y: int = 0,
        submit: bool = False,
        wait_seconds: float = 1.5,
        _readback: bool = True,
        stop_flag: threading.Event | None = None,
        verify_target: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        check_stop_flag(stop_flag)
        if action == "wait":
            return self._wait_for_ui(wait_seconds, stop_flag=stop_flag)
        if action == "focus_window":
            return self._focus_window(text)
        user32 = ctypes.windll.user32
        _ensure_dpi_aware()

        def _finish(res: dict[str, Any]) -> dict[str, Any]:
            if _readback and not os.environ.get("PYTEST_CURRENT_TEST"):
                res.update(self.post_action_readback())
            return res

        if action in {"click", "double_click", "right_click", "move"}:
            if x is None or y is None:
                raise DesktopRpcError("invalid_args", f"{action} 需要坐标 x 和 y。")
            check_stop_flag(stop_flag)
            self._set_cursor_pos(user32, int(x), int(y))
            if action == "click":
                user32.mouse_event(_MOUSEEVENTF_LEFTDOWN | _MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            elif action == "double_click":
                user32.mouse_event(_MOUSEEVENTF_LEFTDOWN | _MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                sleep_interruptible(0.04, stop_flag)
                user32.mouse_event(_MOUSEEVENTF_LEFTDOWN | _MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            elif action == "right_click":
                user32.mouse_event(_MOUSEEVENTF_RIGHTDOWN | _MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
            sleep_interruptible(0.12, stop_flag)
            return _finish({"ok": True, "action": action, "x": int(x), "y": int(y)})

        if action == "click_and_type":
            if x is None or y is None or not text:
                raise DesktopRpcError("invalid_args", "click_and_type 需要坐标 x、y 以及文本 text。")
            check_stop_flag(stop_flag)
            self.gui_action("click", x=x, y=y, _readback=False, stop_flag=stop_flag)
            sleep_interruptible(0.14, stop_flag)
            if callable(verify_target):
                verify_target("after_click")
            check_stop_flag(stop_flag)
            typed = self.gui_action(
                "paste_text",
                text=text,
                submit=submit,
                _readback=False,
                stop_flag=stop_flag,
                verify_target=verify_target,
            )
            return _finish({
                "ok": True,
                "action": "click_and_type",
                "x": int(x),
                "y": int(y),
                "length": len(text),
                "method": typed.get("method"),
            })

        if action == "scroll":
            check_stop_flag(stop_flag)
            if x is not None and y is not None:
                self._set_cursor_pos(user32, int(x), int(y))
            user32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, int(scroll_y) * 120, 0)
            sleep_interruptible(0.08, stop_flag)
            return _finish({"ok": True, "action": "scroll", "scroll_y": int(scroll_y)})

        if action in {"type_text", "paste_text"}:
            if not text:
                raise DesktopRpcError("invalid_args", f"{action} 需要输入文本。")
            check_stop_flag(stop_flag)
            if action == "paste_text" and not os.environ.get("PYTEST_CURRENT_TEST"):
                if self._paste_via_clipboard(
                    text,
                    ["ctrl", "v"],
                    "enter",
                    submit=submit,
                    stop_flag=stop_flag,
                    verify_before_submit=verify_target,
                ):
                    return _finish({"ok": True, "action": action, "length": len(text), "method": "paste"})
            utf16 = text.encode("utf-16-le")
            units = [int.from_bytes(utf16[i:i + 2], "little") for i in range(0, len(utf16), 2)]
            for start in range(0, len(units), 16):
                check_stop_flag(stop_flag)
                chunk_events: list[_INPUT] = []
                for code in units[start:start + 16]:
                    for flag in (_KEYEVENTF_UNICODE, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP):
                        ev = _INPUT(type=_INPUT_KEYBOARD)
                        ev.union.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=flag, time=0, dwExtraInfo=None)
                        chunk_events.append(ev)
                self._send_inputs(user32, chunk_events)
            sleep_interruptible(0.08, stop_flag)
            if submit:
                check_stop_flag(stop_flag)
                if callable(verify_target):
                    verify_target("before_return")
                self.gui_action("hotkey", keys=["enter"], _readback=False, stop_flag=stop_flag)
            return _finish({"ok": True, "action": action, "length": len(text), "method": "unicode"})

        if action == "hotkey":
            if not keys:
                raise DesktopRpcError("invalid_args", "hotkey 需要按键列表。")
            check_stop_flag(stop_flag)
            mods: list[int] = []
            normal: list[int] = []
            for raw in keys:
                token = str(raw).strip().lower()
                vk = _VK_MAP.get(token)
                if vk is None:
                    raise DesktopRpcError("unsupported_key", f"不支持的按键名称：{raw}")
                if token in _MODIFIERS:
                    mods.append(vk)
                else:
                    normal.append(vk)
            order = mods + normal
            events: list[_INPUT] = []
            for vk in order:
                ev = _INPUT(type=_INPUT_KEYBOARD)
                ev.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=None)
                events.append(ev)
            for vk in reversed(order):
                ev = _INPUT(type=_INPUT_KEYBOARD)
                ev.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=_KEYEVENTF_KEYUP, time=0, dwExtraInfo=None)
                events.append(ev)
            self._send_inputs(user32, events, held_modifiers=mods)
            sleep_interruptible(0.14, stop_flag)
            return _finish({"ok": True, "action": "hotkey", "keys": list(keys)})
        raise DesktopRpcError("unsupported_action", f"不支持的 GUI 动作：{action}")
