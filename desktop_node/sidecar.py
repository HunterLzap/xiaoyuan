"""Headless NDJSON sidecar runner for Xiaoyuan desktop_node (managed by Tauri shell)."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import socket
import sys
import threading
from typing import Any
from urllib.parse import urlsplit, urlunsplit

DEFAULT_WEB_URL = "https://ryan406.online/xiaoyuan/"
PRIMARY_CONFIG_PATH = Path.home() / ".xiaoyuan" / "desktop_client.json"
LEGACY_ALT_CONFIG_PATH = Path.home() / ".xiaoyuan-desktop" / "config.json"
VALID_MODES = frozenset({"off", "confirm", "auto"})

logger = logging.getLogger("desktop_node.sidecar")


def _maybe_run_hud_worker(argv: list[str]) -> int | None:
    if "--hud-worker" not in argv:
        return None
    from desktop_node.overlay import main as overlay_main
    return overlay_main(argv)


def _normalize_web_url(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_WEB_URL
    if "://" not in text:
        text = "https://" + text
    parsed = urlsplit(text)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        return DEFAULT_WEB_URL
    path = parsed.path or "/"
    if not path.endswith("/"):
        path += "/"
    return urlunsplit((scheme, parsed.netloc, path, "", ""))


def _derive_ws_url(web_url: str) -> str:
    normalized = _normalize_web_url(web_url)
    parsed = urlsplit(normalized)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    base_path = parsed.path.rstrip("/")
    return urlunsplit((ws_scheme, parsed.netloc, f"{base_path}/desktop/v1/", "", ""))


def resolve_config_path(explicit: str | None = None) -> Path:
    if explicit and explicit.strip():
        return Path(explicit.strip()).expanduser()
    if PRIMARY_CONFIG_PATH.exists():
        return PRIMARY_CONFIG_PATH
    if LEGACY_ALT_CONFIG_PATH.exists():
        return LEGACY_ALT_CONFIG_PATH
    return PRIMARY_CONFIG_PATH


def load_sidecar_config(path: Path) -> dict[str, Any]:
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
    web_url = _normalize_web_url(str(raw.get("web_url") or DEFAULT_WEB_URL))
    token = str(raw.get("token") or "").strip()
    node_id = str(raw.get("node_id") or "").strip()[:64]
    node_name = str(raw.get("node_name") or "").strip()[:80]
    raw_mode = str(raw.get("default_mode") or raw.get("control_mode") or "confirm").strip().lower()
    control_mode = raw_mode if raw_mode in VALID_MODES else "confirm"
    try:
        idle = max(30.0, min(float(raw.get("idle_timeout_seconds") or 600.0), 3600.0))
    except (TypeError, ValueError):
        idle = 600.0
    show_hud = bool(raw.get("show_hud", True))
    return {
        "web_url": web_url,
        "ws_url": _derive_ws_url(web_url),
        "token": token,
        "paired": bool(token),
        "node_id": node_id,
        "node_name": node_name or socket.gethostname(),
        "control_mode": control_mode,
        "idle_timeout_seconds": idle,
        "show_hud": show_hud,
    }


class SidecarHost:
    """Bridges DesktopNodeController lifecycle to NDJSON stdin/stdout IPC."""

    def __init__(self, config_path: Path, *, stdout=None, node_runner=None):
        self.config_path = config_path
        self._stdout = stdout if stdout is not None else sys.stdout
        self._out_lock = threading.Lock()
        self._node_runner = node_runner
        self._stop_all = threading.Event()
        self._lock = threading.Lock()
        self._controller = None
        self._node_thread: threading.Thread | None = None
        self._cfg: dict[str, Any] = load_sidecar_config(config_path)
        self._last_emitted: dict[str, Any] | None = None

    def emit(self, payload: dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._out_lock:
            try:
                self._stdout.write(line)
                self._stdout.flush()
            except OSError:
                pass

    def emit_state(self, snapshot: dict[str, Any] | None = None, *, force: bool = False) -> None:
        snap = snapshot if snapshot is not None else (
            self._controller.snapshot() if self._controller is not None else {
                "connected": False,
                "mode": self._cfg.get("control_mode", "confirm"),
                "paused": False,
                "last_error": "",
            }
        )
        payload = {
            "event": "state",
            "connected": bool(snap.get("connected", False)),
            "control_mode": str(snap.get("mode") or self._cfg.get("control_mode") or "confirm"),
            "paused": bool(snap.get("paused", False)),
            "node_name": str(self._cfg.get("node_name") or ""),
            "paired": bool(self._cfg.get("paired", False)),
            "last_error": str(snap.get("last_error") or ""),
        }
        if not force and payload == self._last_emitted:
            return
        self._last_emitted = payload
        self.emit(payload)

    def start_node(self) -> None:
        from desktop_node.client import DesktopNodeController, run_node

        self.stop_node()
        with self._lock:
            self._cfg = load_sidecar_config(self.config_path)
            cfg = dict(self._cfg)
            ctrl = DesktopNodeController(
                initial_mode=cfg["control_mode"],
                on_state_change=self.emit_state,
            )
            self._controller = ctrl

        self.emit_state(ctrl.snapshot(), force=True)
        if not cfg["paired"]:
            return

        runner_fn = self._node_runner or run_node

        def _worker() -> None:
            try:
                asyncio.run(runner_fn(
                    server=cfg["ws_url"],
                    token=cfg["token"],
                    node_id=cfg["node_id"] or None,
                    name=cfg["node_name"] or None,
                    show_hud=cfg["show_hud"],
                    control_mode=cfg["control_mode"],
                    idle_timeout_seconds=cfg["idle_timeout_seconds"],
                    controller=ctrl,
                ))
            except Exception as err:
                logger.warning("sidecar_node_stopped err=%s", err)
                ctrl.notify(connected=False, last_error=f"{type(err).__name__}: {err}")

        thread = threading.Thread(target=_worker, name="xiaoyuan-sidecar-node", daemon=True)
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

    def handle_command(self, msg: dict[str, Any]) -> bool:
        """Handle one NDJSON command. Returns False when the host should exit."""
        cmd = str(msg.get("cmd") or "").strip().lower()
        if cmd == "stop":
            self._stop_all.set()
            self.stop_node()
            return False
        if cmd == "reload":
            self.start_node()
            return True
        with self._lock:
            ctrl = self._controller
        if ctrl is None:
            self.emit_state()
            return True
        if cmd == "set_mode":
            mode = str(msg.get("mode") or "").strip().lower()
            if mode in VALID_MODES:
                ctrl.request_mode(mode)
                self.emit_state(ctrl.snapshot())
        elif cmd == "set_paused":
            paused = bool(msg.get("paused", False))
            ctrl.request_pause(paused)
            self.emit_state(ctrl.snapshot())
        elif cmd == "abort":
            ctrl.request_abort()
            self.emit_state(ctrl.snapshot())
        elif cmd == "ping":
            self.emit({"event": "pong"})
        return True

    def run_stdio(self, stdin=None) -> int:
        stream = stdin if stdin is not None else sys.stdin
        self.start_node()
        try:
            for raw_line in stream:
                if self._stop_all.is_set():
                    break
                text = raw_line.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if isinstance(msg, dict) and not self.handle_command(msg):
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self._stop_all.set()
            self.stop_node()
        return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    hud_rc = _maybe_run_hud_worker(raw_argv)
    if hud_rc is not None:
        return hud_rc

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Xiaoyuan headless desktop_node sidecar")
    parser.add_argument("--config", default="", help="Path to desktop client config JSON")
    args = parser.parse_args(raw_argv)

    cfg_path = resolve_config_path(args.config)
    host = SidecarHost(cfg_path)
    return host.run_stdio()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
