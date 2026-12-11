"""Unit tests for 30-day passcode gate, ReleaseStore, download routes, and desktop updater."""
from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.desktop import DesktopHub
from backend.app.main import create_app
from desktop_app.updater import is_newer


def _make_app(tmp_path: Path, *, passcode: str = "", upload_token: str = ""):
    settings = Settings(
        _env_file=None,
        api_key="",
        model="",
        web_access_passcode=passcode,
        release_upload_token=upload_token,
        releases_dir=tmp_path / "releases",
    )
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    return create_app(settings=settings, desktop_hub=hub), hub


def test_release_upload_pruning_rollback_and_download(tmp_path: Path):
    app, _ = _make_app(tmp_path, upload_token="up-secret-123")
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        # Wrong upload token rejected
        r_bad = client.post(
            "/api/releases/upload?platform=macos-arm64&version=0.1.0&filename=xiaoyuan.zip",
            content=b"zipbytes",
            headers={"Authorization": "Bearer wrong"},
        )
        assert r_bad.status_code == 401

        # Upload 4 versions -> auto-prunes oldest so only 3 remain
        for ver in ("0.1.0", "0.2.0", "0.3.0", "0.4.0"):
            payload = f"pkg-{ver}".encode("utf-8")
            sha = hashlib.sha256(payload).hexdigest()
            r = client.post(
                f"/api/releases/upload?platform=macos-arm64&version={ver}&filename=xiaoyuan-{ver}.zip",
                content=payload,
                headers={
                    "Authorization": "Bearer up-secret-123",
                    "X-Release-Sha256": sha,
                    "X-Release-Notes": f"notes-{ver}",
                },
            )
            assert r.status_code == 200, r.text
            assert r.json()["release"]["sha256"] == sha

        # Verify SHA-256 mismatch rejected
        r_sha = client.post(
            "/api/releases/upload?platform=macos-arm64&version=0.5.0&filename=xiaoyuan-0.5.0.zip",
            content=b"corrupt",
            headers={"Authorization": "Bearer up-secret-123", "X-Release-Sha256": "0" * 64},
        )
        assert r_sha.status_code == 400

        listing = client.get("/api/releases").json()["platforms"]["macos-arm64"]
        assert listing["active_version"] == "0.4.0"
        assert [item["version"] for item in listing["history"]] == ["0.4.0", "0.3.0", "0.2.0"]
        assert not (tmp_path / "releases" / "macos-arm64" / "0.1.0").exists()

        # Rollback active version to 0.3.0
        r_act = client.post(
            "/api/releases/activate",
            json={"platform": "macos-arm64", "version": "0.3.0"},
            headers={"Authorization": "Bearer up-secret-123"},
        )
        assert r_act.status_code == 200
        latest = client.get("/api/releases/latest?platform=macos-arm64").json()["latest"]
        assert latest["version"] == "0.3.0"

        # Download artifact and verify noindex header
        r_dl = client.get(latest["download_url"])
        assert r_dl.status_code == 200
        assert r_dl.content == b"pkg-0.3.0"
        assert "noindex" in r_dl.headers.get("x-robots-tag", "")


def test_passcode_gate_cookie_login_and_client_token_access(tmp_path: Path):
    app, hub = _make_app(tmp_path, passcode="my-secret-pass", upload_token="up-tok")
    desktop_token = hub.gateway_token

    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        # Upload one package using upload token (bypasses passcode gate)
        payload = b"apk-content"
        r_up = client.post(
            "/api/releases/upload?platform=android&version=0.1.0&filename=xiaoyuan.apk",
            content=payload,
            headers={"Authorization": "Bearer up-tok"},
        )
        assert r_up.status_code == 200
        dl_url = r_up.json()["release"]["download_url"]

        # Unauthenticated browser hits / and /download -> 302 redirect to /login
        r_root = client.get("/", follow_redirects=False)
        assert r_root.status_code == 302 and "/login" in r_root.headers["location"]
        r_dl_page = client.get("/download", follow_redirects=False)
        assert r_dl_page.status_code == 302 and "/login" in r_dl_page.headers["location"]

        # Unauthenticated API & non-browser download blocked with 401
        assert client.get("/api/releases").status_code == 401
        assert client.get(dl_url).status_code == 401
        # Mobile browser scanning QR hits /downloads/... with Accept: text/html -> 302 to /login?next=...
        r_qr_browser = client.get(
            dl_url,
            headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
            follow_redirects=False,
        )
        assert r_qr_browser.status_code == 302
        assert "/login?next=" in r_qr_browser.headers["location"]
        assert "xiaoyuan.apk" in r_qr_browser.headers["location"]

        # Paired desktop_node Bearer token CAN check latest & download behind passcode!
        r_chk = client.get(
            "/api/releases/latest?platform=android",
            headers={"Authorization": f"Bearer {desktop_token}"},
        )
        assert r_chk.status_code == 200 and r_chk.json()["latest"]["version"] == "0.1.0"
        r_pkg = client.get(dl_url, headers={"Authorization": f"Bearer {desktop_token}"})
        assert r_pkg.status_code == 200 and r_pkg.content == payload

        # Wrong passcode returns 401
        r_wrong = client.post("/api/auth/login", json={"passcode": "nope"}, headers={"x-local-settings": "1"})
        assert r_wrong.status_code == 401

        # Correct passcode sets 30-day HttpOnly cookie and returns ticketed redirect_url for /downloads/...
        r_ok = client.post(
            "/api/auth/login",
            json={"passcode": "my-secret-pass", "next": dl_url},
            headers={"x-local-settings": "1"},
        )
        assert r_ok.status_code == 200
        assert "xy_access" in client.cookies
        ticketed_url = r_ok.json().get("redirect_url", "")
        assert "?ticket=" in ticketed_url
        assert client.get("/").status_code == 200
        assert client.get("/download").status_code == 200
        assert client.get("/api/releases").status_code == 200
        assert client.get("/api/releases/qr?platform=android").status_code == 200

        # Cookie-less mobile DownloadManager can download APK with the short-lived signed ticket
        with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50001)) as dm_client:
            r_dm = dm_client.get(ticketed_url)
            assert r_dm.status_code == 200 and r_dm.content == payload
            assert dm_client.get(f"{dl_url}?ticket=123.invalid").status_code == 401


def test_updater_semver_comparison():
    assert is_newer("0.1.1", "0.1.0") is True
    assert is_newer("v0.2.0", "0.1.9") is True
    assert is_newer("0.1.0", "0.1.0") is False
    assert is_newer("0.1.0", "0.1.0-beta.1") is True
    assert is_newer("0.1.0-beta.1", "0.1.0") is False
