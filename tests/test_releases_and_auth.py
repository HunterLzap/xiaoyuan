"""Unit tests for 30-day passcode gate, ReleaseStore, and download routes."""
from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.desktop import DesktopHub
from backend.app.main import create_app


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


def test_passcode_gate_ws_devices_health_desktop_shell_and_cache(tmp_path: Path):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    app, _ = _make_app(tmp_path, passcode="pass-999", upload_token="up-tok")
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        # 1. /devices must NOT be bypassed by /device prefix
        r_dev = client.get("/devices", follow_redirects=False)
        assert r_dev.status_code == 302 and "/login" in r_dev.headers["location"]

        # 2. Unauthenticated /health hides desktop_nodes & model details
        r_health_anon = client.get("/health")
        assert r_health_anon.status_code == 200
        assert r_health_anon.json() == {"status": "ok", "auth_required": True}

        # 3. Unauthenticated /api/voice/realtime WS must be rejected with 4401
        with pytest.raises(WebSocketDisconnect) as ws_exc:
            with client.websocket_connect("/api/voice/realtime", headers={"Host": "localhost", "Origin": "http://localhost"}):
                pass
        assert ws_exc.value.code == 4401

        # 4. Login -> authenticated /health exposes full fields, /assets keeps max-age=86400, desktop shell injects attr
        r_login = client.post("/api/auth/login", json={"passcode": "pass-999"}, headers={"x-local-settings": "1"})
        assert r_login.status_code == 200

        r_health_auth = client.get("/health")
        assert r_health_auth.status_code == 200
        assert "desktop_nodes" in r_health_auth.json()

        r_shell_ua = client.get("/", headers={"User-Agent": "Mozilla/5.0 XiaoyuanDesktop/0.1.7"})
        assert r_shell_ua.status_code == 200
        assert '<html data-desktop-shell="1"' in r_shell_ua.text
        assert "'unsafe-eval'" not in r_shell_ua.headers.get("content-security-policy", "")

        r_shell_q = client.get("/?desktop_shell=1")
        assert r_shell_q.status_code == 200
        assert '<html data-desktop-shell="1"' in r_shell_q.text

        r_android_ua = client.get("/", headers={"User-Agent": "Mozilla/5.0 XiaoyuanAndroid/0.1.7"})
        assert r_android_ua.status_code == 200
        assert '<html data-android-shell="1"' in r_android_ua.text
        assert "'unsafe-eval'" not in r_android_ua.headers.get("content-security-policy", "")

        r_asset = client.get("/assets/avatar-small.svg")
        assert r_asset.status_code == 200
        assert "max-age=86400" in r_asset.headers.get("cache-control", "")
        assert "no-store" in r_shell_ua.headers.get("cache-control", "")

        # 5. Authenticated WS passes passcode gate (reaches realtime handler, not 4401)
        cookie_val = client.cookies.get("xy_access")
        assert cookie_val
        with client.websocket_connect(
            "/api/voice/realtime",
            headers={"Host": "localhost", "Origin": "http://localhost", "Cookie": f"xy_access={cookie_val}"},
        ) as ws:
            msg = ws.receive_json()
            assert msg["type"] == "error"  # no rt_api_key configured -> reached handler past auth gate!


def test_v020_public_passcode_required_x_real_ip_rate_limit_ssrf_and_internal_ready(tmp_path):
    """Section 4.1 (6a-6c): public mode without passcode refuses startup (RuntimeError);
    login rate-limit validates X-Real-IP (10 fails -> 11th returns 429);
    SSRF blocks loopback/private/Aliyun 100.100.100.200/IPv6-mapped;
    /internal/ready returns git_commit/db_writable/device_gateway_ok on loopback only."""
    import pytest
    from pydantic import SecretStr
    from backend.app.api_requests import validate_outbound_url
    from backend.app.llm import ProviderError
    from backend.app.settings_store import SettingsStore

    origin = "https://assistant.example.test"
    proxy_token = "proxy-secret-v020-token-with-32-chars-minimum"

    # (6b) Public mode without passcode MUST refuse startup with RuntimeError.
    no_pass_cfg = Settings(
        _env_file=None,
        api_key="",
        model="",
        public_origin=origin,
        admin_proxy_token=proxy_token,
        web_access_passcode=SecretStr(""),
        releases_dir=tmp_path / "releases",
        history_db_path=tmp_path / "history.sqlite3",
        assistant_db_path=tmp_path / "assistant_state.sqlite3",
    )
    with pytest.raises(RuntimeError, match="AI_WEB_ACCESS_PASSCODE"):
        create_app(no_pass_cfg, settings_store=SettingsStore(tmp_path / ".env"))

    # (6a) Login rate limit validates X-Real-IP under trusted proxy: 10 fails -> 11th returns 429.
    pub_cfg = no_pass_cfg.model_copy(update={"web_access_passcode": SecretStr("strong-pass-020")})
    app = create_app(pub_cfg, settings_store=SettingsStore(tmp_path / ".env"))
    with TestClient(app, base_url=origin, client=("127.0.0.1", 50000)) as client:
        base_headers = {
            "X-Assistant-Admin": proxy_token,
            "X-Local-Settings": "1",
            "Origin": origin,
            "X-Real-IP": "203.0.113.10",
        }
        for _ in range(10):
            r = client.post("/api/auth/login", json={"passcode": "wrong"}, headers=base_headers)
            assert r.status_code == 401
        r11 = client.post("/api/auth/login", json={"passcode": "wrong"}, headers=base_headers)
        assert r11.status_code == 429

        # Distinct valid client IP is NOT rate-limited by 203.0.113.10.
        other_ip_res = client.post(
            "/api/auth/login",
            json={"passcode": "strong-pass-020"},
            headers={**base_headers, "X-Real-IP": "203.0.113.11"},
        )
        assert other_ip_res.status_code == 200

        # /internal/ready MUST reject proxied requests (public Host or X-Real-IP).
        r_ready_proxied = client.get("/internal/ready", headers={"X-Assistant-Admin": proxy_token, "X-Real-IP": "203.0.113.10"})
        assert r_ready_proxied.status_code == 403

    # Direct loopback request (http://127.0.0.1, no proxy headers) to /internal/ready succeeds.
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as local_client:
        r_ready_proxied_local = local_client.get("/internal/ready", headers={"X-Real-IP": "203.0.113.10"})
        assert r_ready_proxied_local.status_code == 403

        r_ready_local = local_client.get("/internal/ready")
        assert r_ready_local.status_code == 200
        ready_body = r_ready_local.json()
        assert "git_commit" in ready_body
        assert ready_body["db_writable"] is True
        assert "device_gateway_ok" in ready_body

    # (6c) SSRF blocks loopback, private, link-local, Aliyun metadata 100.100.100.200, and IPv6-mapped loopback.
    blocked_urls = [
        "http://127.0.0.1:8000/internal/ready",
        "https://10.0.0.1/admin",
        "https://192.168.1.1/status",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.100.100.200/latest/meta-data/",
        "https://[::ffff:127.0.0.1]:8000/",
    ]
    for bad_url in blocked_urls:
        with pytest.raises(ProviderError) as ssrf_err:
            validate_outbound_url(bad_url, public_mode=True, resolve_dns=False)
        assert ssrf_err.value.code == "outbound_url_blocked", bad_url

    # Explicit allowlist permits an otherwise blocked host or exact host:port.
    allowed = validate_outbound_url(
        "http://127.0.0.1:11434/v1",
        public_mode=True,
        allow_hosts={"127.0.0.1"},
        resolve_dns=False,
    )
    assert allowed == "http://127.0.0.1:11434/v1"

    allowed_port = validate_outbound_url(
        "http://127.0.0.1:3425/v1/chat/completions",
        public_mode=True,
        allow_hosts={"127.0.0.1:3425"},
        resolve_dns=False,
    )
    assert allowed_port == "http://127.0.0.1:3425/v1/chat/completions"
    with pytest.raises(ProviderError) as other_port_err:
        validate_outbound_url(
            "http://127.0.0.1:3430/",
            public_mode=True,
            allow_hosts={"127.0.0.1:3425"},
            resolve_dns=False,
        )
    assert other_port_err.value.code == "outbound_url_blocked"

    # Startup-configured desktop_planner_base_url auto-allows only its exact host:port.
    app_with_planner = create_app(
        settings=Settings(
            _env_file=None,
            api_key="",
            model="",
            public_origin="https://planner.example.com",
            admin_proxy_token=proxy_token,
            web_access_passcode="strong-pass-planner",
            desktop_planner_base_url="http://127.0.0.1:3425/v1",
            releases_dir=tmp_path / "releases-planner",
            assistant_db_path=tmp_path / "assistant_state_planner.sqlite3",
        ),
        desktop_hub=DesktopHub(path=tmp_path / "desktop_nodes_planner.json"),
    )
    assert app_with_planner is not None
    assert validate_outbound_url("http://127.0.0.1:3425/v1/chat/completions", resolve_dns=False).startswith(
        "http://127.0.0.1:3425/"
    )
    with pytest.raises(ProviderError) as blocked_other:
        validate_outbound_url("http://127.0.0.1:3430/", resolve_dns=False)
    assert blocked_other.value.code == "outbound_url_blocked"


def test_desktop_session_token_exchange_unlocks_capsule_without_second_passcode(tmp_path):
    """Paired desktop node Bearer token exchanges for the 30-day HttpOnly web cookie (zero second login wall)."""
    proxy_token = "proxy-secret-capsule-0123456789abcdef"
    settings = Settings(
        _env_file=None,
        api_key="",
        model="",
        public_origin="https://capsule.example.com",
        public_base_path="/xiaoyuan",
        admin_proxy_token=proxy_token,
        web_access_passcode="strong-pass-capsule",
        releases_dir=tmp_path / "releases",
        assistant_db_path=tmp_path / "assistant_state.sqlite3",
    )
    hub = DesktopHub(path=tmp_path / "desktop_nodes.json")
    app = create_app(settings=settings, desktop_hub=hub)
    base_headers = {
        "X-Assistant-Admin": proxy_token,
        "X-Local-Settings": "1",
        "X-Real-IP": "203.0.113.25",
    }
    with TestClient(app, base_url="https://capsule.example.com", client=("127.0.0.1", 50000)) as client:
        # Without cookie, `/` redirects to `/login`.
        r_unauth = client.get("/", headers={"X-Assistant-Admin": proxy_token, "X-Real-IP": "203.0.113.25"}, follow_redirects=False)
        assert r_unauth.status_code == 302
        assert "/login" in (r_unauth.headers.get("location") or "")

        # Wrong desktop token is rejected with 401.
        r_bad = client.post(
            "/api/auth/desktop-session",
            headers={**base_headers, "Authorization": "Bearer invalid-token"},
        )
        assert r_bad.status_code == 401

        # Valid paired desktop token issues the 30-day HttpOnly cookie and unlocks `/` directly.
        paired_token = hub.gateway_token
        assert paired_token
        r_ok = client.post(
            "/api/auth/desktop-session",
            headers={**base_headers, "Authorization": f"Bearer {paired_token}"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json() == {"ok": True}
        set_cookie = r_ok.headers.get("set-cookie") or ""
        assert "xy_access=" in set_cookie
        assert "HttpOnly" in set_cookie
        cookie_val = set_cookie.split("xy_access=", 1)[1].split(";", 1)[0]

        # Subsequent request with issued cookie loads the app directly (200, no /login redirect).
        r_authed = client.get(
            "/",
            headers={"X-Assistant-Admin": proxy_token, "X-Real-IP": "203.0.113.25"},
            cookies={"xy_access": cookie_val},
            follow_redirects=False,
        )
        assert r_authed.status_code == 200
