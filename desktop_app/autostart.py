"""Cross-platform login autostart management (macOS LaunchAgent & Windows Startup)."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import plistlib
import sys

MAC_LAUNCH_AGENT_LABEL = "com.xiaoyuan.desktop"


def _mac_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MAC_LAUNCH_AGENT_LABEL}.plist"


def _win_startup_vbs_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "XiaoyuanDesktop.vbs"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def is_autostart_enabled() -> bool:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return _mac_plist_path().exists()
    if sys_name == "windows":
        return _win_startup_vbs_path().exists()
    return False


def set_autostart(enabled: bool, *, python_exe: str | None = None, workdir: Path | None = None) -> bool:
    sys_name = platform.system().lower()
    exe = python_exe or sys.executable
    cwd = str(workdir or _repo_root())
    if sys_name == "darwin":
        plist_path = _mac_plist_path()
        if not enabled:
            plist_path.unlink(missing_ok=True)
            return False
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "Label": MAC_LAUNCH_AGENT_LABEL,
            "ProgramArguments": [exe, "-m", "desktop_app"],
            "WorkingDirectory": cwd,
            "RunAtLoad": True,
            "KeepAlive": False,
        }
        plist_path.write_bytes(plistlib.dumps(payload))
        return True
    if sys_name == "windows":
        vbs_path = _win_startup_vbs_path()
        if not enabled:
            vbs_path.unlink(missing_ok=True)
            return False
        vbs_path.parent.mkdir(parents=True, exist_ok=True)
        escaped_exe = exe.replace('"', '""')
        escaped_cwd = cwd.replace('"', '""')
        script = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.CurrentDirectory = "{escaped_cwd}"\n'
            f'WshShell.Run """{escaped_exe}"" -m desktop_app", 0, False\n'
        )
        vbs_path.write_text(script, encoding="utf-8")
        return True
    return False
