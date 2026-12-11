"""Local persistent configuration for Xiaoyuan Desktop App (0600 user-scoped)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DEFAULT_WEB_URL = "https://ryan406.online/xiaoyuan/"
DEFAULT_CONFIG_PATH = Path.home() / ".xiaoyuan" / "desktop_client.json"
VALID_MODES = frozenset({"off", "confirm", "auto"})


def normalize_web_url(raw: str | None) -> str:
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


def derive_ws_url(web_url: str) -> str:
    normalized = normalize_web_url(web_url)
    parsed = urlsplit(normalized)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    base_path = parsed.path.rstrip("/")
    return urlunsplit((ws_scheme, parsed.netloc, f"{base_path}/desktop/v1/", "", ""))


@dataclass
class DesktopAppConfig:
    web_url: str = DEFAULT_WEB_URL
    token: str = ""
    node_id: str = ""
    node_name: str = ""
    default_mode: str = "confirm"
    idle_timeout_seconds: float = 600.0
    autostart: bool = False
    show_hud: bool = True

    @property
    def ws_url(self) -> str:
        return derive_ws_url(self.web_url)

    @property
    def is_paired(self) -> bool:
        return bool(self.token.strip())

    def normalized(self) -> DesktopAppConfig:
        mode = (self.default_mode or "confirm").strip().lower()
        if mode not in VALID_MODES:
            mode = "confirm"
        try:
            idle = max(30.0, min(float(self.idle_timeout_seconds), 3600.0))
        except (TypeError, ValueError):
            idle = 600.0
        return DesktopAppConfig(
            web_url=normalize_web_url(self.web_url),
            token=self.token.strip(),
            node_id=self.node_id.strip()[:64],
            node_name=self.node_name.strip()[:80],
            default_mode=mode,
            idle_timeout_seconds=idle,
            autostart=bool(self.autostart),
            show_hud=bool(self.show_hud),
        )


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> DesktopAppConfig:
    if not path.exists():
        return DesktopAppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return DesktopAppConfig()
        return DesktopAppConfig(
            web_url=str(raw.get("web_url") or DEFAULT_WEB_URL),
            token=str(raw.get("token") or ""),
            node_id=str(raw.get("node_id") or ""),
            node_name=str(raw.get("node_name") or ""),
            default_mode=str(raw.get("default_mode") or "confirm"),
            idle_timeout_seconds=float(raw.get("idle_timeout_seconds") or 600.0),
            autostart=bool(raw.get("autostart", False)),
            show_hud=bool(raw.get("show_hud", True)),
        ).normalized()
    except (OSError, ValueError, TypeError):
        return DesktopAppConfig()


def save_config(cfg: DesktopAppConfig, path: Path = DEFAULT_CONFIG_PATH) -> DesktopAppConfig:
    clean = cfg.normalized()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(asdict(clean), ensure_ascii=False, indent=2) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, 0o600)
    return clean
