"""OS permission diagnostics and one-click Settings deep links for macOS & Windows."""
from __future__ import annotations

import platform
import subprocess


def check_system_permissions() -> dict[str, bool | str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        try:
            from desktop_node.platform_macos import MacOSDesktopAdapter
            perms = MacOSDesktopAdapter().check_permissions()
            return {
                "platform": "macos",
                "accessibility": bool(perms.get("accessibility", False)),
                "screen_recording": bool(perms.get("screen_recording", False)),
            }
        except Exception:
            return {"platform": "macos", "accessibility": False, "screen_recording": False}
    if sys_name == "windows":
        return {"platform": "windows", "accessibility": True, "screen_recording": True}
    return {"platform": sys_name, "accessibility": False, "screen_recording": False}


def open_permission_settings(kind: str) -> bool:
    sys_name = platform.system().lower()
    if sys_name != "darwin":
        return False
    targets = {
        "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
        "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    }
    url = targets.get(kind)
    if not url:
        return False
    try:
        subprocess.Popen(["open", url])
        return True
    except OSError:
        return False
