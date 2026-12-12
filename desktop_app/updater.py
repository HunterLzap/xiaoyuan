"""Lightweight self-updater for Xiaoyuan Desktop App (macOS & Windows, SHA-256 verified)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

from .version import APP_VERSION

logger = logging.getLogger("desktop_app.updater")


def current_platform_key() -> str:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "macos-arm64"
    if sys_name == "windows":
        return "windows-x64"
    return sys_name


def parse_semver(version: str) -> tuple[int, int, int, str]:
    clean = (version or "").strip().lstrip("v")
    main, _, pre = clean.partition("-")
    parts = main.split(".")
    nums = [int(p) if p.isdigit() else 0 for p in (parts + ["0", "0", "0"])[:3]]
    return (nums[0], nums[1], nums[2], pre)


def is_newer(candidate: str, current: str = APP_VERSION) -> bool:
    c = parse_semver(candidate)
    cur = parse_semver(current)
    if c[:3] != cur[:3]:
        return c[:3] > cur[:3]
    if cur[3] and not c[3]:
        return True
    if not cur[3] and c[3]:
        return False
    return c[3] > cur[3]


def _base_origin_and_root(web_url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit((web_url or "").strip())
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    root = (web_url or "").strip().rstrip("/")
    return origin, root


def _auth_headers(token: str) -> dict[str, str]:
    headers = {"User-Agent": f"XiaoyuanDesktop/{APP_VERSION}"}
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def check_for_update(
    web_url: str,
    *,
    token: str = "",
    current_version: str = APP_VERSION,
    platform_key: str | None = None,
    timeout: float = 8.0,
) -> dict | None:
    """Query /api/releases/latest and return release dict if a newer version is available."""
    _, root = _base_origin_and_root(web_url)
    if not root:
        return None
    plat = platform_key or current_platform_key()
    url = f"{root}/api/releases/latest?platform={urllib.parse.quote(plat)}"
    req = urllib.request.Request(url, headers=_auth_headers(token))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latest = data.get("latest") if isinstance(data, dict) else None
    if not isinstance(latest, dict):
        return None
    ver = str(latest.get("version") or "").strip()
    if ver and is_newer(ver, current_version):
        return latest
    return None


def download_and_verify(
    web_url: str,
    release: dict,
    *,
    token: str = "",
    dest_dir: Path | None = None,
    timeout: float = 120.0,
) -> Path:
    """Download release artifact and verify exact SHA-256 digest."""
    origin, _ = _base_origin_and_root(web_url)
    dl_path = str(release.get("download_url") or "")
    if not dl_path:
        raise ValueError("更新包缺少下载地址。")
    full_url = dl_path if dl_path.startswith(("http://", "https://")) else f"{origin}{dl_path}"
    filename = Path(str(release.get("filename") or "xiaoyuan-update.zip")).name
    target_dir = dest_dir or Path(tempfile.mkdtemp(prefix="xiaoyuan-update-"))
    target_dir.mkdir(parents=True, exist_ok=True)
    out_file = target_dir / filename

    req = urllib.request.Request(full_url, headers=_auth_headers(token))
    hasher = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as resp, out_file.open("wb") as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fh.write(chunk)
            hasher.update(chunk)

    expected = str(release.get("sha256") or "").strip().lower()
    actual = hasher.hexdigest()
    if expected and not secrets.compare_digest(actual, expected):
        out_file.unlink(missing_ok=True)
        raise ValueError("更新包 SHA-256 校验失败，已中止安装。")
    return out_file


def _find_macos_app_bundle(executable: Path) -> Path | None:
    for parent in executable.resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def apply_update_and_restart(package_path: Path) -> bool:
    """Replace the running frozen app bundle/exe with downloaded package and relaunch.

    Returns True if a replacement helper was spawned (caller should quit immediately),
    or False when running from source (.venv) where in-place binary swap does not apply.
    """
    if not getattr(sys, "frozen", False):
        return False

    sys_name = platform.system().lower()
    pid = os.getpid()
    stage_dir = package_path.parent / "extracted"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    if sys_name == "darwin":
        current_app = _find_macos_app_bundle(Path(sys.executable))
        if current_app is None:
            return False
        if package_path.suffix.lower() != ".zip":
            return False
        # Use macOS ditto so symlinks, code signatures and executable bits inside .app are preserved.
        subprocess.run(["ditto", "-x", "-k", str(package_path), str(stage_dir)], check=True)
        new_apps = list(stage_dir.rglob("*.app"))
        if not new_apps:
            raise ValueError("更新压缩包中未找到 .app 应用。")
        new_app = new_apps[0]
        backup_app = current_app.parent / f".{current_app.name}.bak-{pid}"
        helper = package_path.parent / "apply_update.sh"
        helper.write_text(
            "#!/bin/sh\n"
            f'CUR="{current_app}"\n'
            f'NEW="{new_app}"\n'
            f'BAK="{backup_app}"\n'
            f'STAGE="{package_path.parent}"\n'
            "i=0\n"
            f'while kill -0 {pid} 2>/dev/null && [ "$i" -lt 100 ]; do sleep 0.3; i=$((i+1)); done\n'
            'rm -rf "$BAK"\n'
            'if [ -e "$CUR" ]; then\n'
            '  mv "$CUR" "$BAK" || exit 1\n'
            'fi\n'
            'if mv "$NEW" "$CUR"; then\n'
            '  rm -rf "$BAK"\n'
            '  open -n "$CUR"\n'
            '  rm -rf "$STAGE"\n'
            'else\n'
            '  if [ -e "$BAK" ] && [ ! -e "$CUR" ]; then\n'
            '    mv "$BAK" "$CUR"\n'
            '  fi\n'
            '  exit 1\n'
            'fi\n',
            encoding="utf-8",
        )
        helper.chmod(0o700)
        subprocess.Popen(["/bin/sh", str(helper)], start_new_session=True)
        return True

    if sys_name == "windows":
        current_exe = Path(sys.executable).resolve()
        new_exe = package_path
        if package_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(package_path, "r") as zf:
                zf.extractall(stage_dir)
            exes = list(stage_dir.rglob("*.exe"))
            if not exes:
                raise ValueError("更新压缩包中未找到 .exe 程序。")
            new_exe = exes[0]
        helper = package_path.parent / "apply_update.bat"
        helper.write_text(
            "@echo off\r\n"
            "setlocal enabledelayedexpansion\r\n"
            f"set PID={pid}\r\n"
            f'set "NEW_EXE={new_exe}"\r\n'
            f'set "CUR_EXE={current_exe}"\r\n'
            f'set "STAGE={package_path.parent}"\r\n'
            "set /a WAIT_TRIES=0\r\n"
            ":wait_exit\r\n"
            'tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul\r\n'
            "if not errorlevel 1 (\r\n"
            "  set /a WAIT_TRIES+=1\r\n"
            "  if !WAIT_TRIES! LSS 40 (\r\n"
            "    timeout /t 1 /nobreak >nul\r\n"
            "    goto wait_exit\r\n"
            "  )\r\n"
            ")\r\n"
            "set /a MOVE_TRIES=0\r\n"
            ":retry_move\r\n"
            'move /Y "%NEW_EXE%" "%CUR_EXE%" >nul 2>&1\r\n'
            "if errorlevel 1 (\r\n"
            "  set /a MOVE_TRIES+=1\r\n"
            "  if !MOVE_TRIES! LSS 10 (\r\n"
            "    timeout /t 1 /nobreak >nul\r\n"
            "    goto retry_move\r\n"
            "  )\r\n"
            ")\r\n"
            'start "" "%CUR_EXE%"\r\n'
            'rmdir /S /Q "%STAGE%" >nul 2>&1\r\n',
            encoding="utf-8",
        )
        subprocess.Popen(["cmd", "/c", str(helper)], creationflags=0x08000000)
        return True

    return False
