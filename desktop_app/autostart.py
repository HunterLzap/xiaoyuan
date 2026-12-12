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


def _find_macos_app_bundle(executable: Path) -> Path | None:
    for parent in executable.resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def set_autostart(enabled: bool, *, python_exe: str | None = None, workdir: Path | None = None) -> bool:
    sys_name = platform.system().lower()
    is_frozen = bool(getattr(sys, "frozen", False)) and python_exe is None
    exe = python_exe or sys.executable
    cwd = str(workdir or (Path(exe).resolve().parent if is_frozen else _repo_root()))
    if sys_name == "darwin":
        plist_path = _mac_plist_path()
        if not enabled:
            plist_path.unlink(missing_ok=True)
            return False
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        if is_frozen:
            bundle = _find_macos_app_bundle(Path(exe))
            prog_args = ["/usr/bin/open", "-a", str(bundle)] if bundle else [exe]
        else:
            prog_args = [exe, "-m", "desktop_app"]
        payload = {
            "Label": MAC_LAUNCH_AGENT_LABEL,
            "ProgramArguments": prog_args,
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
        run_cmd = f'"""{escaped_exe}"""' if is_frozen else f'"""{escaped_exe}"" -m desktop_app"'
        script = (
            'Set WshShell = CreateObject("WScript.Shell")\r\n'
            f'WshShell.CurrentDirectory = "{escaped_cwd}"\r\n'
            f'WshShell.Run {run_cmd}, 0, False\r\n'
        )
        # Write UTF-16LE with BOM so wscript.exe handles Chinese / non-ASCII paths reliably.
        vbs_path.write_bytes(b"\xff\xfe" + script.encode("utf-16-le"))
        return True
    return False
