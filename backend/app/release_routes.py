"""Passcode auth and client release management routes extracted from main.py."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
import hashlib
from pathlib import Path
import tempfile
import urllib.parse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .config import Settings
from .releases import (
    MAX_RELEASE_BYTES,
    PASSCODE_COOKIE_NAME,
    PASSCODE_MAX_AGE_SECONDS,
    SUPPORTED_PLATFORMS,
    PasscodeGate,
    ReleaseStore,
)


class _PasscodeLoginBody(BaseModel):
    passcode: str = Field(default="", max_length=200)
    next: str = Field(default="", max_length=500)


class _ActivateReleaseBody(BaseModel):
    platform: str
    version: str


def register_release_routes(
    app: FastAPI,
    startup_config: Settings,
    *,
    render_html_page: Callable[[str], Response],
    client_ip: Callable[[Request], str],
    has_valid_upload_token: Callable[[Request], bool],
) -> None:
    """Register passcode login/logout and client release distribution routes."""

    def _attach_download_ticket(url: str) -> str:
        gate: PasscodeGate = app.state.passcode_gate
        if not gate.enabled or not url:
            return url
        clean = url.split("?", 1)[0]
        bp = startup_config.public_base_path.rstrip("/")
        internal = clean[len(bp):] if bp and clean.startswith(bp + "/") else clean
        if not internal.startswith("/downloads/"):
            return url
        ticket = gate.issue_download_ticket(internal)
        return f"{clean}?ticket={urllib.parse.quote(ticket, safe='')}"

    @app.get("/download", include_in_schema=False)
    async def download_page():
        return render_html_page("download.html")

    @app.get("/download.js", include_in_schema=False)
    async def download_script():
        return FileResponse(
            Path(__file__).with_name("download.js"),
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.post("/api/auth/login", include_in_schema=False)
    async def auth_login(body: _PasscodeLoginBody, request: Request):
        gate: PasscodeGate = app.state.passcode_gate
        if not gate.enabled:
            return {"ok": True}
        ip = client_ip(request)
        if not gate.login_limiter.allow(ip, record=False):
            raise HTTPException(
                status_code=429,
                detail={"code": "rate_limited", "message": "尝试次数过多，请 15 分钟后再试。"},
            )
        if not gate.verify_passcode(body.passcode):
            gate.login_limiter.record(ip)
            raise HTTPException(
                status_code=401,
                detail={"code": "invalid_passcode", "message": "口令不正确。"},
            )
        gate.login_limiter.clear(ip)
        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https"
            or startup_config.public_origin.startswith("https://")
        )
        payload: dict[str, object] = {"ok": True}
        nxt = (body.next or "").strip()
        if nxt.startswith("/") and not nxt.startswith("//"):
            payload["redirect_url"] = _attach_download_ticket(nxt)
        resp = JSONResponse(payload)
        resp.set_cookie(
            key=PASSCODE_COOKIE_NAME,
            value=gate.issue_cookie_value(),
            max_age=PASSCODE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path=startup_config.public_base_path or "/",
        )
        return resp

    @app.post("/api/auth/desktop-session", include_in_schema=False)
    async def auth_desktop_session(request: Request):
        """Exchange an already-paired desktop node Bearer token for a 30-day HttpOnly web cookie."""
        gate: PasscodeGate = app.state.passcode_gate
        ip = client_ip(request)
        if gate.enabled and not gate.login_limiter.allow(ip, record=False):
            raise HTTPException(
                status_code=429,
                detail={"code": "rate_limited", "message": "尝试次数过多，请 15 分钟后再试。"},
            )
        auth = request.headers.get("authorization") or ""
        supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        hub = getattr(app.state, "desktop", None)
        authorized = bool(supplied and hub is not None and hasattr(hub, "authorized") and hub.authorized(supplied))
        if not authorized:
            if gate.enabled:
                gate.login_limiter.record(ip)
            raise HTTPException(
                status_code=401,
                detail={"code": "invalid_desktop_token", "message": "桌面节点配对凭证无效。"},
            )
        if gate.enabled:
            gate.login_limiter.clear(ip)
        resp = JSONResponse({"ok": True})
        if gate.enabled:
            is_https = (
                request.url.scheme == "https"
                or request.headers.get("x-forwarded-proto") == "https"
                or startup_config.public_origin.startswith("https://")
            )
            resp.set_cookie(
                key=PASSCODE_COOKIE_NAME,
                value=gate.issue_cookie_value(),
                max_age=PASSCODE_MAX_AGE_SECONDS,
                httponly=True,
                samesite="lax",
                secure=is_https,
                path=startup_config.public_base_path or "/",
            )
        return resp

    @app.post("/api/auth/logout", include_in_schema=False)
    async def auth_logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(key=PASSCODE_COOKIE_NAME, path=startup_config.public_base_path or "/")
        return resp

    @app.get("/api/releases")
    async def list_releases():
        data = app.state.release_store.list_all(base_path=startup_config.public_base_path)
        for p in (data.get("platforms") or {}).values():
            latest = p.get("latest")
            if isinstance(latest, dict) and latest.get("download_url"):
                latest["download_url"] = _attach_download_ticket(latest["download_url"])
            for item in p.get("history") or []:
                if isinstance(item, dict) and item.get("download_url"):
                    item["download_url"] = _attach_download_ticket(item["download_url"])
        return data

    @app.get("/api/releases/latest")
    async def latest_release(platform: str = Query(..., description="macos-arm64 | windows-x64 | android")):
        if platform not in SUPPORTED_PLATFORMS:
            raise HTTPException(status_code=400, detail={"code": "invalid_platform", "message": "不支持的目标平台。"})
        item = app.state.release_store.get_latest(platform, base_path=startup_config.public_base_path)
        if isinstance(item, dict) and item.get("download_url"):
            item["download_url"] = _attach_download_ticket(item["download_url"])
        return {"platform": platform, "latest": item}

    @app.get("/api/releases/qr", include_in_schema=False)
    async def release_qr(request: Request, platform: str = Query(default="android")):
        if platform not in SUPPORTED_PLATFORMS:
            raise HTTPException(status_code=400, detail={"code": "invalid_platform", "message": "不支持的目标平台。"})
        item = app.state.release_store.get_latest(platform, base_path=startup_config.public_base_path)
        if not item:
            raise HTTPException(status_code=404, detail={"code": "release_not_found", "message": "暂无可用安装包。"})
        origin = startup_config.public_origin or str(request.base_url).rstrip("/")
        full_url = f"{origin}{item['download_url']}"
        try:
            import io as _io
            import segno  # type: ignore[import-not-found]
            buf = _io.BytesIO()
            segno.make(full_url, error="m").save(buf, kind="svg", xmldecl=False, scale=4, border=1, dark="#18181B")
            return Response(content=buf.getvalue(), media_type="image/svg+xml")
        except Exception:
            fallback_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
                '<rect width="128" height="128" rx="12" fill="#F4F4F6"/>'
                '<text x="64" y="68" text-anchor="middle" font-size="12" fill="#6E6E73" font-family="sans-serif">请点左侧按钮下载</text>'
                '</svg>'
            )
            return Response(content=fallback_svg, media_type="image/svg+xml")

    @app.get("/downloads/{platform}/{version}/{filename}", include_in_schema=False)
    async def download_release_file(platform: str, version: str, filename: str, request: Request):
        store: ReleaseStore = app.state.release_store
        if not store.download_limiter.allow(client_ip(request)):
            raise HTTPException(status_code=429, detail={"code": "rate_limited", "message": "下载过于频繁，请稍后再试。"})
        target = store.resolve_download_file(platform, version, filename)
        if target is None:
            raise HTTPException(status_code=404, detail={"code": "release_not_found", "message": "安装包不存在。"})
        media = "application/vnd.android.package-archive" if target.suffix.lower() == ".apk" else "application/octet-stream"
        return FileResponse(
            target,
            media_type=media,
            filename=target.name,
            headers={"X-Robots-Tag": "noindex, nofollow"},
        )

    @app.post("/api/releases/upload", include_in_schema=False)
    async def upload_release(
        request: Request,
        platform: str = Query(...),
        version: str = Query(...),
        filename: str = Query(...),
        notes: str = Query(default=""),
        sha256: str = Query(default=""),
    ):
        if not startup_config.release_upload_token.get_secret_value().strip():
            raise HTTPException(
                status_code=503,
                detail={"code": "release_upload_disabled", "message": "未配置 AI_RELEASE_UPLOAD_TOKEN，上传接口已关闭。"},
            )
        if not has_valid_upload_token(request):
            raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "上传令牌无效。"})
        try:
            app.state.release_store.validate_upload_meta(platform=platform, version=version, filename=filename)
        except ValueError as err:
            raise HTTPException(status_code=400, detail={"code": "invalid_release", "message": str(err)}) from err
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > MAX_RELEASE_BYTES:
            raise HTTPException(status_code=413, detail={"code": "payload_too_large", "message": "安装包超过 180 MB 上限。"})
        release_root = app.state.release_store.root
        release_root.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        hasher = hashlib.sha256()
        written = 0
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=release_root, prefix=".upload-", suffix=".part", delete=False,
            ) as tmp_file:
                temp_path = Path(tmp_file.name)
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > MAX_RELEASE_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail={"code": "payload_too_large", "message": "安装包超过 180 MB 上限。"},
                        )
                    hasher.update(chunk)
                    await asyncio.to_thread(tmp_file.write, chunk)
            note_text = notes or urllib.parse.unquote(request.headers.get("x-release-notes", ""))
            expected_sha = sha256 or request.headers.get("x-release-sha256", "")
            saved = await asyncio.to_thread(
                app.state.release_store.save_release_from_file,
                platform=platform,
                version=version,
                filename=filename,
                temp_path=temp_path,
                size_bytes=written,
                digest=hasher.hexdigest(),
                notes=note_text,
                expected_sha256=expected_sha,
                base_path=startup_config.public_base_path,
            )
            temp_path = None
        except ValueError as err:
            raise HTTPException(status_code=400, detail={"code": "invalid_release", "message": str(err)}) from err
        finally:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)
        return {"ok": True, "release": saved}

    @app.post("/api/releases/activate", include_in_schema=False)
    async def activate_release(body: _ActivateReleaseBody, request: Request):
        if not startup_config.release_upload_token.get_secret_value().strip():
            raise HTTPException(
                status_code=503,
                detail={"code": "release_upload_disabled", "message": "未配置 AI_RELEASE_UPLOAD_TOKEN。"},
            )
        if not has_valid_upload_token(request):
            raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "上传令牌无效。"})
        try:
            activated = app.state.release_store.activate_version(
                platform=body.platform,
                version=body.version,
                base_path=startup_config.public_base_path,
            )
        except ValueError as err:
            raise HTTPException(status_code=400, detail={"code": "invalid_release", "message": str(err)}) from err
        except FileNotFoundError as err:
            raise HTTPException(status_code=404, detail={"code": "release_not_found", "message": str(err)}) from err
        return {"ok": True, "release": activated}
