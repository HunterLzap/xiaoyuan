"""Shared cross-platform adapter interface, filesystem/path guards, and shell runner."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
import inspect
import os
from pathlib import Path
import platform
import signal
import subprocess
import threading
import time
from typing import Any

from .ui_tree import inspect_ui_tree

SENSITIVE_PATH_PARTS = frozenset({
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    "keychains",
    ".xiaoyuan",
    ".xiaoyuan-desktop",
})
SENSITIVE_FILENAMES = frozenset({
    ".env",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "desktop_nodes.json",
    "desktop_client.json",
    "assistant_state.sqlite3",
    "devices.json",
    "cookies",
    "login data",
    "desktop_node.lock",
    "tray.log",
})
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")

_EXTRA_SENSITIVE_LOCK = threading.Lock()
_EXTRA_SENSITIVE_PATHS: set[str] = set()

_STDOUT_MAX_CHARS = 6000
_STDERR_MAX_CHARS = 2000
_STDOUT_BUF_BYTES = 32 * 1024
_STDERR_BUF_BYTES = 16 * 1024


class DesktopRpcError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        partial_side_effect: bool = False,
        completed_steps: int = 0,
        detail: dict[str, Any] | None = None,
    ):
        self.code = code
        self.message = message
        self.partial_side_effect = bool(partial_side_effect)
        self.completed_steps = int(completed_steps or 0)
        self.detail = dict(detail) if isinstance(detail, dict) else {}
        super().__init__(message)


def _normalize_path_key(raw: str | Path) -> str:
    text = str(Path(raw).expanduser()).replace("\\", "/")
    if platform.system().lower() == "windows":
        text = text.lower()
    return text.rstrip("/")


def register_sensitive_path(path: Path | str | None) -> None:
    """Register an additional runtime config/credential path (e.g. tray --config path) to block."""
    if not path:
        return
    try:
        expanded = Path(path).expanduser()
        keys = {_normalize_path_key(expanded)}
        try:
            keys.add(_normalize_path_key(expanded.resolve()))
        except OSError:
            pass
    except OSError:
        return
    with _EXTRA_SENSITIVE_LOCK:
        for k in keys:
            if k:
                _EXTRA_SENSITIVE_PATHS.add(k)


def is_sensitive_path(path_str: str) -> bool:
    raw = (path_str or "").strip()
    if not raw:
        return False
    expanded = Path(raw).expanduser()
    normalized = str(expanded).replace("\\", "/")
    parts = [p.lower() for p in normalized.split("/") if p and p != "."]
    if any(part in SENSITIVE_PATH_PARTS for part in parts):
        return True
    name = parts[-1] if parts else ""
    if name in SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    if any(name.endswith(ext) for ext in SENSITIVE_SUFFIXES):
        return True
    with _EXTRA_SENSITIVE_LOCK:
        extra = set(_EXTRA_SENSITIVE_PATHS)
    if extra:
        candidates = {_normalize_path_key(expanded)}
        try:
            candidates.add(_normalize_path_key(expanded.resolve()))
        except OSError:
            pass
        for cand in candidates:
            for protected in extra:
                if cand == protected or cand.startswith(protected + "/"):
                    return True
    return False


def resolve_safe_path(path_str: str) -> Path:
    raw = (path_str or "").strip() or "~"
    if is_sensitive_path(raw):
        raise DesktopRpcError("access_denied", "为保护凭证与私钥安全，桌面节点拒绝访问该路径。")
    resolved = Path(raw).expanduser().resolve()
    if is_sensitive_path(str(resolved)):
        raise DesktopRpcError("access_denied", "为保护凭证与私钥安全，桌面节点拒绝访问该路径。")
    return resolved


def check_stop_flag(stop_flag: threading.Event | None) -> None:
    if stop_flag is not None and stop_flag.is_set():
        raise DesktopRpcError("desktop_aborted", "操作已中止。")


def sleep_interruptible(seconds: float, stop_flag: threading.Event | None = None) -> None:
    check_stop_flag(stop_flag)
    if seconds <= 0:
        return
    if stop_flag is None:
        time.sleep(seconds)
        return
    if stop_flag.wait(timeout=float(seconds)):
        raise DesktopRpcError("desktop_aborted", "操作已中止。")


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass
    else:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


class DesktopAdapter(ABC):
    os_name: str = "unknown"

    def capabilities(self, *, allow_shell: bool = False, allow_gui: bool = True) -> list[str]:
        caps = ["screenshot", "clipboard", "files", "open"]
        if allow_gui:
            caps.append("gui")
        if allow_shell:
            caps.append("shell")
        return caps

    @abstractmethod
    def screen_size(self) -> dict[str, int]:
        ...

    @abstractmethod
    def active_window(self) -> dict[str, str]:
        ...

    @abstractmethod
    def capture_screenshot(self, max_width: int = 1280, max_height: int = 800, quality: int = 80) -> dict[str, Any]:
        ...

    @abstractmethod
    def clipboard_get(self) -> dict[str, str]:
        ...

    @abstractmethod
    def clipboard_set(self, text: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def open_target(self, target: str, kind: str = "auto") -> dict[str, Any]:
        ...

    def ui_tree(self, max_elements: int = 70) -> dict[str, Any]:
        return inspect_ui_tree(os_name=self.os_name, focus_only=False, max_elements=max_elements)

    def focused_element_fast(self) -> dict[str, Any] | None:
        ui = inspect_ui_tree(os_name=self.os_name, focus_only=True)
        focused = ui.get("focused")
        return focused if isinstance(focused, dict) else None

    def visible_windows(self) -> list[dict[str, Any]]:
        """Optional enumeration of visible top-level windows for local privacy masking."""
        return []

    def visible_windows_checked(self) -> tuple[list[dict[str, Any]], bool]:
        """Return `(windows, capability_available)` so callers can detect enumeration failure."""
        try:
            wins = self.visible_windows()
            return (list(wins) if wins else [], True)
        except Exception:
            return ([], False)

    def post_action_readback(self) -> dict[str, Any]:
        ui = inspect_ui_tree(os_name=self.os_name, focus_only=True)
        return {
            "active_window": self.active_window(),
            "focused_element": ui.get("focused"),
        }

    def _wait_for_ui(self, seconds: float, *, stop_flag: threading.Event | None = None) -> dict[str, Any]:
        duration = max(0.2, min(float(seconds), 5.0))
        sleep_interruptible(duration, stop_flag)
        return {"ok": True, "action": "wait", "wait_seconds": duration, **self.post_action_readback()}

    def _call_hotkey_internal(self, keys: list[str], *, stop_flag: threading.Event | None = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"keys": keys, "_readback": False}
        try:
            if "stop_flag" in inspect.signature(self.gui_action).parameters:
                kwargs["stop_flag"] = stop_flag
        except (TypeError, ValueError):
            pass
        return self.gui_action("hotkey", **kwargs)

    def _paste_via_clipboard(
        self,
        text: str,
        paste_keys: list[str],
        enter_key: str,
        *,
        submit: bool = False,
        stop_flag: threading.Event | None = None,
        verify_before_submit: Callable[[str], None] | None = None,
    ) -> bool:
        check_stop_flag(stop_flag)
        prev: str | None = None
        try:
            got = self.clipboard_get()
            raw = got.get("text")
            if isinstance(raw, str) and len(raw) <= 2000 and got.get("truncated") != "true":
                prev = raw
        except DesktopRpcError:
            prev = None
        try:
            self.clipboard_set(text)
        except DesktopRpcError:
            return False
        try:
            sleep_interruptible(0.05, stop_flag)
            self._call_hotkey_internal(paste_keys, stop_flag=stop_flag)
            sleep_interruptible(0.14, stop_flag)
            if submit:
                check_stop_flag(stop_flag)
                if callable(verify_before_submit):
                    verify_before_submit("before_return")
                self._call_hotkey_internal([enter_key], stop_flag=stop_flag)
                sleep_interruptible(0.12, stop_flag)
        finally:
            if prev is not None:
                try:
                    self.clipboard_set(prev)
                except DesktopRpcError:
                    pass
        return True

    @abstractmethod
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
        ...

    def list_dir(self, path: str = "~", max_entries: int = 60) -> dict[str, Any]:
        target = resolve_safe_path(path)
        if not target.exists():
            raise DesktopRpcError("not_found", f"路径不存在：{target}")
        if not target.is_dir():
            raise DesktopRpcError("not_directory", f"目标不是目录：{target}")
        entries = []
        truncated = False
        try:
            items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            raise DesktopRpcError("access_denied", f"没有权限读取目录：{target}") from None
        limit = max(1, min(int(max_entries), 120))
        for item in items:
            if len(entries) >= limit:
                truncated = True
                break
            entry: dict[str, Any] = {
                "name": item.name,
                "type": "dir" if item.is_dir() else "file",
            }
            if item.is_file():
                try:
                    entry["size_bytes"] = item.stat().st_size
                except OSError:
                    entry["size_bytes"] = None
            entries.append(entry)
        return {"path": str(target), "entries": entries, "truncated": truncated}

    def read_file(self, path: str, offset: int = 0, limit: int = 6000) -> dict[str, Any]:
        target = resolve_safe_path(path)
        if not target.exists():
            raise DesktopRpcError("not_found", f"文件不存在：{target}")
        if not target.is_file():
            raise DesktopRpcError("not_file", f"目标不是文件：{target}")
        start = max(0, int(offset))
        max_chars = max(100, min(int(limit), 12000))
        # Read a bounded byte window starting directly at `offset` so >256KB files paginate cleanly.
        read_window = min(max_chars * 4 + 64, 256 * 1024)
        try:
            size = target.stat().st_size
            with open(target, "rb") as handle:
                head = handle.read(1024)
                if b"\x00" in head:
                    raise DesktopRpcError("binary_file", "该文件似乎是二进制文件，无法以纯文本读取。")
                if start >= size:
                    return {
                        "path": str(target),
                        "size_bytes": size,
                        "offset": start,
                        "content": "",
                        "truncated": False,
                    }
                handle.seek(start)
                raw = handle.read(read_window)
        except DesktopRpcError:
            raise
        except PermissionError:
            raise DesktopRpcError("access_denied", f"没有权限读取文件：{target}") from None
        except OSError as error:
            raise DesktopRpcError("io_error", f"读取文件失败：{error}") from None

        raw_len = len(raw)
        if start > 0 and raw:
            # Skip at most 3 leading UTF-8 continuation bytes if offset landed mid-codepoint.
            skip = 0
            while skip < min(3, len(raw)) and (raw[skip] & 0xC0) == 0x80:
                skip += 1
            if skip:
                raw = raw[skip:]
        text = raw.decode("utf-8", errors="replace")
        chunk = text[:max_chars]
        has_more_in_window = len(text) > max_chars
        has_more_in_file = (start + raw_len) < size
        return {
            "path": str(target),
            "size_bytes": size,
            "offset": start,
            "content": chunk,
            "truncated": has_more_in_window or has_more_in_file,
        }

    def run_command(
        self,
        command: str,
        cwd: str | None = None,
        timeout_seconds: int = 10,
        *,
        stop_flag: threading.Event | None = None,
    ) -> dict[str, Any]:
        check_stop_flag(stop_flag)
        work_dir = resolve_safe_path(cwd) if cwd else Path.home()
        if not work_dir.is_dir():
            raise DesktopRpcError("invalid_cwd", f"工作目录不存在：{work_dir}")
        timeout = max(1, min(int(timeout_seconds), 30))
        system = platform.system().lower()
        try:
            proc: subprocess.Popen[bytes]
            if system == "windows":
                args = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
                flags = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
                proc = subprocess.Popen(
                    args,
                    cwd=str(work_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=flags,
                )
            else:
                shell = "/bin/zsh" if Path("/bin/zsh").exists() else "/bin/sh"
                args = [shell, "-lc", command]
                proc = subprocess.Popen(
                    args,
                    cwd=str(work_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                )
        except OSError as error:
            raise DesktopRpcError("command_failed", f"无法启动命令：{error}") from None

        out_buf = bytearray()
        err_buf = bytearray()
        out_overflow = [False]
        err_overflow = [False]

        def _drain(stream, buf: bytearray, max_bytes: int, overflow_flag: list[bool]) -> None:
            if stream is None:
                return
            try:
                while True:
                    piece = stream.read(4096)
                    if not piece:
                        break
                    if len(buf) < max_bytes:
                        remain = max_bytes - len(buf)
                        buf.extend(piece[:remain])
                        if len(piece) > remain:
                            overflow_flag[0] = True
                    else:
                        overflow_flag[0] = True
            except OSError:
                pass
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        t_out = threading.Thread(
            target=_drain,
            args=(proc.stdout, out_buf, _STDOUT_BUF_BYTES, out_overflow),
            name="xiaoyuan-cmd-stdout",
            daemon=True,
        )
        t_err = threading.Thread(
            target=_drain,
            args=(proc.stderr, err_buf, _STDERR_BUF_BYTES, err_overflow),
            name="xiaoyuan-cmd-stderr",
            daemon=True,
        )
        t_out.start()
        t_err.start()

        deadline = time.monotonic() + float(timeout)
        try:
            while proc.poll() is None:
                if stop_flag is not None and stop_flag.is_set():
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.SubprocessError:
                        pass
                    t_out.join(timeout=0.5)
                    t_err.join(timeout=0.5)
                    raise DesktopRpcError("desktop_aborted", "用户已中止命令执行。")
                if time.monotonic() >= deadline:
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.SubprocessError:
                        pass
                    t_out.join(timeout=0.5)
                    t_err.join(timeout=0.5)
                    raise DesktopRpcError("command_timeout", f"命令执行超过 {timeout} 秒已终止。")
                if stop_flag is not None:
                    stop_flag.wait(timeout=0.05)
                else:
                    time.sleep(0.05)
        except DesktopRpcError:
            raise
        except Exception:
            _kill_process_tree(proc)
            raise

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        stdout_text = bytes(out_buf).decode("utf-8", errors="replace")
        stderr_text = bytes(err_buf).decode("utf-8", errors="replace")
        return {
            "exit_code": int(proc.returncode if proc.returncode is not None else -1),
            "cwd": str(work_dir),
            "stdout": stdout_text[:_STDOUT_MAX_CHARS],
            "stderr": stderr_text[:_STDERR_MAX_CHARS],
            "stdout_truncated": out_overflow[0] or len(stdout_text) > _STDOUT_MAX_CHARS,
            "stderr_truncated": err_overflow[0] or len(stderr_text) > _STDERR_MAX_CHARS,
        }
