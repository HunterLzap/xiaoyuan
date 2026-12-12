"""Client release manager (Mac / Windows / Android) and 30-day passcode gate helpers."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import shutil
import threading
import time
from typing import Any

SUPPORTED_PLATFORMS = ("macos-arm64", "windows-x64", "android")
PLATFORM_LABELS = {
    "macos-arm64": "macOS (Apple Silicon)",
    "windows-x64": "Windows (x64)",
    "android": "Android (APK)",
}
ALLOWED_EXTENSIONS = {
    "macos-arm64": {".zip", ".dmg"},
    "windows-x64": {".zip", ".exe", ".msi"},
    "android": {".apk"},
}
VERSION_RE = re.compile(r"^v?[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")
FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
MAX_RELEASE_BYTES = 180 * 1024 * 1024  # 180 MB hard ceiling
MAX_KEPT_PER_PLATFORM = 3
PASSCODE_COOKIE_NAME = "xy_access"
PASSCODE_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days


def normalize_version(raw: str) -> str:
    val = (raw or "").strip()
    if not VERSION_RE.match(val):
        raise ValueError("版本号格式无效，请使用如 0.1.0 或 v0.1.0。")
    return val[1:] if val.startswith("v") else val


def parse_semver_tuple(version: str) -> tuple[int, int, int, str]:
    clean = version.strip().lstrip("v")
    main, _, pre = clean.partition("-")
    parts = main.split(".")
    nums = [int(p) if p.isdigit() else 0 for p in (parts + ["0", "0", "0"])[:3]]
    return (nums[0], nums[1], nums[2], pre)


def is_newer_version(candidate: str, current: str) -> bool:
    c = parse_semver_tuple(candidate)
    cur = parse_semver_tuple(current)
    if c[:3] != cur[:3]:
        return c[:3] > cur[:3]
    # Stable release > pre-release for same numeric version
    if cur[3] and not c[3]:
        return True
    if not cur[3] and c[3]:
        return False
    return c[3] > cur[3]


class SlidingWindowLimiter:
    """In-memory per-key sliding-window rate limiter (login brute-force & download guard)."""

    def __init__(self, *, max_events: int, window_seconds: float):
        self.max_events = max_events
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, *, record: bool = True) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if len(self._hits) > 256:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            q = self._hits.setdefault(key, deque())
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_events:
                return False
            if record:
                q.append(now)
            return True

    def record(self, key: str) -> None:
        self.allow(key, record=True)

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


class PasscodeGate:
    """Stateless 30-day HMAC-SHA256 HttpOnly cookie verifier for optional AI_WEB_ACCESS_PASSCODE."""

    def __init__(self, passcode: str):
        self._passcode = (passcode or "").strip()
        self._signing_key = hashlib.sha256(f"xy-access-v1:{self._passcode}".encode("utf-8")).digest()
        self.login_limiter = SlidingWindowLimiter(max_events=10, window_seconds=15 * 60)

    @property
    def enabled(self) -> bool:
        return bool(self._passcode)

    def verify_passcode(self, supplied: str) -> bool:
        if not self._passcode:
            return True
        return secrets.compare_digest((supplied or "").strip().encode("utf-8"), self._passcode.encode("utf-8"))

    def issue_cookie_value(self, *, now: int | None = None) -> str:
        exp = (int(time.time()) if now is None else now) + PASSCODE_MAX_AGE_SECONDS
        nonce = secrets.token_hex(12)
        payload = f"{exp}.{nonce}"
        sig = hmac.new(self._signing_key, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_cookie(self, token: str | None, *, now: int | None = None) -> bool:
        if not self._passcode:
            return True
        if not token or token.count(".") != 2:
            return False
        exp_str, nonce, sig = token.split(".", 2)
        if not exp_str.isdigit() or not nonce or len(sig) != 64:
            return False
        cur = int(time.time()) if now is None else now
        if int(exp_str) < cur:
            return False
        payload = f"{exp_str}.{nonce}"
        expected = hmac.new(self._signing_key, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return secrets.compare_digest(sig.encode("ascii"), expected.encode("ascii"))

    def issue_download_ticket(self, download_path: str, *, ttl_seconds: int = 300, now: int | None = None) -> str:
        """Issue a short-lived HMAC ticket scoped to a single /downloads/... path (for mobile DownloadManager)."""
        exp = (int(time.time()) if now is None else now) + max(30, ttl_seconds)
        payload = f"dl:{exp}:{download_path}"
        sig = hmac.new(self._signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return f"{exp}.{sig}"

    def verify_download_ticket(self, download_path: str, ticket: str | None, *, now: int | None = None) -> bool:
        if not self._passcode:
            return True
        if not ticket or ticket.count(".") != 1:
            return False
        exp_str, sig = ticket.split(".", 1)
        if not exp_str.isdigit() or len(sig) != 32:
            return False
        cur = int(time.time()) if now is None else now
        if int(exp_str) < cur:
            return False
        payload = f"dl:{exp_str}:{download_path}"
        expected = hmac.new(self._signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return secrets.compare_digest(sig.encode("ascii"), expected.encode("ascii"))


class ReleaseStore:
    """File-backed release registry storing up to MAX_KEPT_PER_PLATFORM artifacts per platform."""

    def __init__(self, root: Path, *, max_kept: int = MAX_KEPT_PER_PLATFORM):
        self.root = Path(root)
        self.max_kept = max(1, max_kept)
        self._lock = threading.Lock()
        self.manifest_path = self.root / "manifest.json"
        self.download_limiter = SlidingWindowLimiter(max_events=10, window_seconds=10 * 60)

    def _read_manifest(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            return {"platforms": {p: {"active": "", "releases": []} for p in SUPPORTED_PLATFORMS}}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        platforms = data.get("platforms") if isinstance(data, dict) else None
        if not isinstance(platforms, dict):
            platforms = {}
        for p in SUPPORTED_PLATFORMS:
            entry = platforms.get(p)
            if not isinstance(entry, dict):
                platforms[p] = {"active": "", "releases": []}
            else:
                entry.setdefault("active", "")
                if not isinstance(entry.get("releases"), list):
                    entry["releases"] = []
        return {"platforms": platforms}

    def _write_manifest(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.manifest_path)

    def _public_record(self, platform: str, rec: dict[str, Any], base_path: str = "") -> dict[str, Any]:
        bp = base_path.rstrip("/")
        version = str(rec.get("version") or "")
        filename = str(rec.get("filename") or "")
        return {
            "platform": platform,
            "platform_label": PLATFORM_LABELS.get(platform, platform),
            "version": version,
            "filename": filename,
            "size_bytes": int(rec.get("size_bytes") or 0),
            "sha256": str(rec.get("sha256") or ""),
            "notes": str(rec.get("notes") or ""),
            "published_at": str(rec.get("published_at") or ""),
            "download_url": f"{bp}/downloads/{platform}/{version}/{filename}",
        }

    def list_all(self, *, base_path: str = "") -> dict[str, Any]:
        with self._lock:
            manifest = self._read_manifest()
        out: dict[str, Any] = {}
        for p in SUPPORTED_PLATFORMS:
            entry = manifest["platforms"][p]
            active_ver = str(entry.get("active") or "")
            items = [self._public_record(p, r, base_path) for r in entry.get("releases", [])]
            latest = next((it for it in items if it["version"] == active_ver), items[0] if items else None)
            out[p] = {
                "platform": p,
                "label": PLATFORM_LABELS[p],
                "active_version": latest["version"] if latest else "",
                "latest": latest,
                "history": items,
            }
        return {"platforms": out}

    def get_latest(self, platform: str, *, base_path: str = "") -> dict[str, Any] | None:
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        data = self.list_all(base_path=base_path)
        return data["platforms"][platform]["latest"]

    def validate_upload_meta(self, *, platform: str, version: str, filename: str) -> tuple[str, str]:
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        clean_ver = normalize_version(version)
        clean_name = Path(filename or "").name.strip()
        if not FILENAME_RE.match(clean_name):
            raise ValueError("安装包文件名不合法。")
        ext = Path(clean_name).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS[platform]:
            allowed = ", ".join(sorted(ALLOWED_EXTENSIONS[platform]))
            raise ValueError(f"{platform} 仅支持 {allowed} 安装包。")
        return clean_ver, clean_name

    def save_release_from_file(
        self,
        *,
        platform: str,
        version: str,
        filename: str,
        temp_path: Path,
        size_bytes: int,
        digest: str,
        notes: str = "",
        expected_sha256: str = "",
        base_path: str = "",
    ) -> dict[str, Any]:
        clean_ver, clean_name = self.validate_upload_meta(platform=platform, version=version, filename=filename)
        if size_bytes <= 0:
            raise ValueError("安装包内容为空。")
        if size_bytes > MAX_RELEASE_BYTES:
            raise ValueError("安装包超出最大体积限制（180 MB）。")
        exp = (expected_sha256 or "").strip().lower()
        if exp and not secrets.compare_digest(digest, exp):
            raise ValueError("安装包 SHA-256 校验不一致。")

        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            root_resolved = self.root.resolve()
            target_dir = (self.root / platform / clean_ver).resolve()
            if not target_dir.is_relative_to(root_resolved):
                raise ValueError("非法发布路径。")
            target_dir.mkdir(parents=True, exist_ok=True)
            dest = target_dir / clean_name
            shutil.move(str(temp_path), str(dest))

            manifest = self._read_manifest()
            entry = manifest["platforms"][platform]
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            record = {
                "version": clean_ver,
                "filename": clean_name,
                "size_bytes": int(size_bytes),
                "sha256": digest,
                "notes": (notes or "").strip()[:4000],
                "published_at": now_iso,
            }
            existing = [r for r in entry["releases"] if r.get("version") != clean_ver]
            existing.insert(0, record)
            kept = existing[: self.max_kept]
            pruned = existing[self.max_kept :]
            entry["releases"] = kept
            entry["active"] = clean_ver
            self._write_manifest(manifest)

            for old in pruned:
                old_ver = str(old.get("version") or "")
                if old_ver and old_ver != clean_ver:
                    old_dir = (self.root / platform / old_ver).resolve()
                    if old_dir.is_relative_to(root_resolved) and old_dir.is_dir():
                        shutil.rmtree(old_dir, ignore_errors=True)

            return self._public_record(platform, record, base_path)

    def save_release(
        self,
        *,
        platform: str,
        version: str,
        filename: str,
        content: bytes,
        notes: str = "",
        expected_sha256: str = "",
        base_path: str = "",
    ) -> dict[str, Any]:
        clean_ver, clean_name = self.validate_upload_meta(platform=platform, version=version, filename=filename)
        if not content:
            raise ValueError("安装包内容为空。")
        if len(content) > MAX_RELEASE_BYTES:
            raise ValueError("安装包超出最大体积限制（180 MB）。")

        digest = hashlib.sha256(content).hexdigest()
        exp = (expected_sha256 or "").strip().lower()
        if exp and not secrets.compare_digest(digest, exp):
            raise ValueError("安装包 SHA-256 校验不一致。")

        with self._lock:
            target_dir = (self.root / platform / clean_ver).resolve()
            root_resolved = self.root.resolve()
            self.root.mkdir(parents=True, exist_ok=True)
            if not target_dir.is_relative_to(root_resolved):
                raise ValueError("非法发布路径。")
            target_dir.mkdir(parents=True, exist_ok=True)
            dest = target_dir / clean_name
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(content)
            tmp.replace(dest)

            manifest = self._read_manifest()
            entry = manifest["platforms"][platform]
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            record = {
                "version": clean_ver,
                "filename": clean_name,
                "size_bytes": len(content),
                "sha256": digest,
                "notes": (notes or "").strip()[:4000],
                "published_at": now_iso,
            }
            existing = [r for r in entry["releases"] if r.get("version") != clean_ver]
            existing.insert(0, record)
            kept = existing[: self.max_kept]
            pruned = existing[self.max_kept :]
            entry["releases"] = kept
            entry["active"] = clean_ver
            self._write_manifest(manifest)

            for old in pruned:
                old_ver = str(old.get("version") or "")
                if old_ver and old_ver != clean_ver:
                    old_dir = (self.root / platform / old_ver).resolve()
                    if old_dir.is_relative_to(root_resolved) and old_dir.is_dir():
                        shutil.rmtree(old_dir, ignore_errors=True)

            return self._public_record(platform, record, base_path)

    def activate_version(self, *, platform: str, version: str, base_path: str = "") -> dict[str, Any]:
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台：{platform}")
        clean_ver = normalize_version(version)
        with self._lock:
            manifest = self._read_manifest()
            entry = manifest["platforms"][platform]
            match = next((r for r in entry["releases"] if r.get("version") == clean_ver), None)
            if match is None:
                raise FileNotFoundError(f"未找到 {platform} 的 {clean_ver} 版本。")
            entry["active"] = clean_ver
            self._write_manifest(manifest)
            return self._public_record(platform, match, base_path)

    def resolve_download_file(self, platform: str, version: str, filename: str) -> Path | None:
        if platform not in SUPPORTED_PLATFORMS:
            return None
        try:
            clean_ver = normalize_version(version)
        except ValueError:
            return None
        if not FILENAME_RE.match(filename or ""):
            return None
        root_resolved = self.root.resolve()
        candidate = (self.root / platform / clean_ver / filename).resolve()
        if not candidate.is_relative_to(root_resolved) or not candidate.is_file():
            return None
        return candidate
