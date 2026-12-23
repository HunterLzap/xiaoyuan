"""Remote MCP (Streamable HTTP / SSE) client, SQLite store, and ToolRegistry adapter."""
from __future__ import annotations

import asyncio
from contextlib import closing, suppress
from datetime import datetime, timezone
import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .api_requests import validate_outbound_url_async, validate_url
from .llm import ProviderError
from .tools import ToolSpec

_MCP_PROTOCOL_VERSION = "2025-03-26"
MAX_MCP_RESPONSE_BYTES = 512 * 1024
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_READONLY_NAME_RE = re.compile(
    r"^(?:get|list|read|search|find|query|fetch|lookup|describe|inspect|show|check|count|view|browse|ping|status|info|resolve)(?:_|-|$)",
    re.I,
)
_WRITE_NAME_RE = re.compile(
    r"(?:create|update|edit|write|set|put|patch|post|delete|remove|drop|send|publish|deploy|exec|run|execute|trigger|approve|pay|transfer|commit|push|merge|close|archive|move|rename|upload|install)",
    re.I,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(value: str, fallback: str = "mcp") -> str:
    cleaned = _SLUG_RE.sub("_", (value or "").strip().lower()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"{fallback}_{cleaned}" if cleaned else fallback
    return cleaned[:24].rstrip("_") or fallback


def _safe_tool_segment(value: str) -> str:
    cleaned = _SLUG_RE.sub("_", (value or "").strip().lower()).strip("_")
    return cleaned[:40].rstrip("_") or "tool"


def infer_mcp_permission(tool_meta: dict[str, Any]) -> str:
    """Conservatively infer 'read' vs 'write' from MCP annotations and tool name."""
    annotations = tool_meta.get("annotations")
    if isinstance(annotations, dict):
        if annotations.get("destructiveHint") is True:
            return "write"
        if annotations.get("readOnlyHint") is True:
            return "read"
        if annotations.get("readOnlyHint") is False:
            return "write"
    name = str(tool_meta.get("name") or "").strip()
    if _WRITE_NAME_RE.search(name):
        return "write"
    if _READONLY_NAME_RE.match(name):
        return "read"
    return "write"


def _normalize_input_schema(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"type": "object", "properties": {}, "additionalProperties": True}
    schema = dict(raw)
    if schema.get("type") != "object":
        schema["type"] = "object"
    if not isinstance(schema.get("properties"), dict):
        schema["properties"] = {}
    return schema


class MCPServerUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=1000)
    transport: str = Field(default="streamable_http", pattern=r"^(streamable_http|sse)$")
    description: str = Field(default="", max_length=300)
    auth_header: str = Field(default="Authorization", max_length=64)
    auth_scheme: str = Field(default="Bearer", pattern=r"^(Bearer|raw)$")
    auth_token: str | None = Field(default=None, max_length=2000)
    clear_auth: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    timeout_seconds: float = Field(default=25.0, ge=3.0, le=120.0)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return validate_url(value.strip())

    @field_validator("name", "description", "auth_header")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("auth_header")
    @classmethod
    def check_auth_header(cls, value: str) -> str:
        val = value or "Authorization"
        if not re.match(r"^[A-Za-z][A-Za-z0-9-]{0,63}$", val):
            raise ValueError("鉴权请求头格式无效。")
        if val.lower() in {"host", "content-length", "content-type", "connection"}:
            raise ValueError("不能覆盖基础协议请求头。")
        return val

    @field_validator("headers")
    @classmethod
    def check_headers(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for k, v in list(value.items())[:12]:
            key = str(k or "").strip()
            if not key or not re.match(r"^[A-Za-z][A-Za-z0-9-]{0,63}$", key):
                raise ValueError(f"自定义请求头名无效：{key}")
            if key.lower() in {"host", "content-length", "content-type", "connection"}:
                raise ValueError(f"不能覆盖基础协议请求头：{key}")
            cleaned[key] = str(v or "").strip()
        return cleaned


class MCPToolPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy: str = Field(pattern=r"^(auto|read|write|disabled)$")


def _parse_sse_json_messages(text: str) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line and data_lines:
            blob = "\n".join(data_lines).strip()
            data_lines.clear()
            if blob and blob != "[DONE]":
                with suppress(json.JSONDecodeError):
                    parsed = json.loads(blob)
                    if isinstance(parsed, dict):
                        messages.append(parsed)
    if data_lines:
        blob = "\n".join(data_lines).strip()
        if blob and blob != "[DONE]":
            with suppress(json.JSONDecodeError):
                parsed = json.loads(blob)
                if isinstance(parsed, dict):
                    messages.append(parsed)
    return messages


class RemoteMCPClient:
    """Minimal async MCP client supporting Streamable HTTP and legacy SSE JSON-RPC."""

    def __init__(self, url: str, headers: dict[str, str] | None = None, *, timeout: float = 25.0):
        self.url = url
        self.headers = dict(headers or {})
        self.timeout = max(3.0, float(timeout))
        self.session_id: str | None = None

    def _request_headers(self) -> dict[str, str]:
        req = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **self.headers,
        }
        if self.session_id:
            req["Mcp-Session-Id"] = self.session_id
        return req

    async def _rpc(self, client: httpx.AsyncClient, method: str, params: dict[str, Any] | None = None, *, req_id: int | None = 1) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if req_id is not None:
            body["id"] = req_id
        if params is not None:
            body["params"] = params
        try:
            async with asyncio.timeout(self.timeout):
                async with client.stream("POST", self.url, json=body, headers=self._request_headers()) as resp:
                    sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
                    if sid:
                        self.session_id = sid.strip()
                    if req_id is None and resp.status_code in (200, 202, 204):
                        return {}
                    raw = bytearray()
                    too_large = False
                    async for chunk in resp.aiter_bytes():
                        remaining = MAX_MCP_RESPONSE_BYTES - len(raw)
                        if len(chunk) > remaining:
                            raw.extend(chunk[:remaining])
                            too_large = True
                            break
                        raw.extend(chunk)
                    encoding = resp.encoding or "utf-8"
                    resp_text = bytes(raw).decode(encoding, errors="replace")
                    status_code = resp.status_code
                    ctype = (resp.headers.get("content-type") or "").lower()
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderError(504, "mcp_timeout", "连接 MCP 服务超时。") from None
        except httpx.HTTPError as exc:
            raise ProviderError(502, "mcp_network_error", f"无法连接 MCP 服务：{type(exc).__name__}") from None
        if status_code >= 400:
            detail = resp_text.strip()[:240]
            raise ProviderError(502, "mcp_http_error", f"MCP 服务返回 HTTP {status_code}：{detail or '请求失败'}")
        if too_large:
            raise ProviderError(502, "mcp_response_too_large", "MCP 响应体积超过安全上限（512KB）。")
        payload: dict[str, Any] | None = None
        if "text/event-stream" in ctype:
            items = _parse_sse_json_messages(resp_text)
            for item in reversed(items):
                if item.get("id") == req_id or "result" in item or "error" in item:
                    payload = item
                    break
        else:
            try:
                parsed = json.loads(resp_text)
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError:
                payload = None
        if payload is None:
            raise ProviderError(502, "mcp_invalid_response", "MCP 服务未返回合法 JSON-RPC 响应。")
        if "error" in payload and payload["error"]:
            err = payload["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise ProviderError(502, "mcp_rpc_error", f"MCP 调用报错：{msg}")
        result = payload.get("result")
        return result if isinstance(result, dict) else {"value": result}

    async def _initialize(self, client: httpx.AsyncClient) -> dict[str, Any]:
        init_res = await self._rpc(
            client,
            "initialize",
            {
                "protocolVersion": _MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "xiaoyuan", "version": "0.2.0"},
            },
            req_id=1,
        )
        with suppress(ProviderError):
            await self._rpc(client, "notifications/initialized", {}, req_id=None)
        return init_res

    async def list_tools(self) -> list[dict[str, Any]]:
        await validate_outbound_url_async(self.url)
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False) as client:
            await self._initialize(client)
            tools: list[dict[str, Any]] = []
            cursor: str | None = None
            for page in range(1, 6):
                params = {"cursor": cursor} if cursor else {}
                res = await self._rpc(client, "tools/list", params, req_id=page + 1)
                batch = res.get("tools")
                if isinstance(batch, list):
                    for item in batch:
                        if isinstance(item, dict) and item.get("name"):
                            tools.append(item)
                cursor = res.get("nextCursor") if isinstance(res.get("nextCursor"), str) else None
                if not cursor:
                    break
            return tools

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        await validate_outbound_url_async(self.url)
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False) as client:
            await self._initialize(client)
            res = await self._rpc(
                client,
                "tools/call",
                {"name": tool_name, "arguments": arguments or {}},
                req_id=2,
            )
            return _normalize_mcp_call_result(res)


def _normalize_mcp_call_result(res: dict[str, Any]) -> dict[str, Any]:
    is_error = bool(res.get("isError"))
    structured = res.get("structuredContent")
    content = res.get("content")
    text_parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                text_parts.append(item["text"])
            elif item.get("type") == "resource" and isinstance(item.get("resource"), dict):
                rtext = item["resource"].get("text")
                if isinstance(rtext, str):
                    text_parts.append(rtext)
    merged_text = "\n".join(text_parts).strip()
    if is_error:
        raise ProviderError(502, "mcp_tool_error", merged_text or "MCP 工具返回错误。")
    if structured is not None:
        return {"data": structured, **({"text": merged_text} if merged_text else {})}
    if merged_text:
        with suppress(json.JSONDecodeError):
            parsed = json.loads(merged_text)
            if isinstance(parsed, (dict, list)):
                return {"data": parsed}
        return {"text": merged_text}
    return {"data": res}


class MCPToolAdapter:
    """Adapts a discovered remote MCP tool to xiaoyuan's ToolRegistry / ToolGateway contract."""

    def __init__(
        self,
        *,
        server_id: str,
        server_name: str,
        server_url: str,
        headers: dict[str, str],
        timeout_seconds: float,
        remote_name: str,
        qualified_name: str,
        description: str,
        parameters: dict[str, Any],
        permission: str,
    ):
        self.server_id = server_id
        self.server_name = server_name
        self.server_url = server_url
        self.headers = headers
        self.timeout_seconds = timeout_seconds
        self.remote_name = remote_name
        self.spec = ToolSpec(
            qualified_name,
            f"[{server_name}] {description or remote_name}"[:500],
            parameters,
            permission=permission,
        )

    async def run(self, arguments: dict[str, Any], *, trace: dict | None = None) -> dict[str, Any]:
        client = RemoteMCPClient(self.server_url, self.headers, timeout=self.timeout_seconds)
        if trace is not None:
            trace["request"] = {
                "mcp_server": self.server_name,
                "remote_tool": self.remote_name,
                "arguments": arguments,
            }
        result = await client.call_tool(self.remote_name, arguments)
        if trace is not None:
            trace["response"] = result
        return result


class MCPStore:
    """SQLite-backed store for remote MCP servers, cached tool schemas, and per-tool policies."""

    def __init__(self, path: Path | None):
        self.path = path
        self._mem_servers: dict[str, dict[str, Any]] = {}
        self._mem_policies: dict[tuple[str, str], str] = {}
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as conn, conn:
                with suppress(sqlite3.OperationalError):
                    conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS mcp_servers (
                        server_id TEXT PRIMARY KEY,
                        slug TEXT NOT NULL,
                        name TEXT NOT NULL,
                        url TEXT NOT NULL,
                        transport TEXT NOT NULL DEFAULT 'streamable_http',
                        description TEXT NOT NULL DEFAULT '',
                        auth_header TEXT NOT NULL DEFAULT 'Authorization',
                        auth_scheme TEXT NOT NULL DEFAULT 'Bearer',
                        auth_token TEXT NOT NULL DEFAULT '',
                        headers_json TEXT NOT NULL DEFAULT '{}',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        timeout_seconds REAL NOT NULL DEFAULT 25.0,
                        status TEXT NOT NULL DEFAULT 'idle',
                        last_error TEXT NOT NULL DEFAULT '',
                        tools_json TEXT NOT NULL DEFAULT '[]',
                        last_synced_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS mcp_tool_policies (
                        server_id TEXT NOT NULL,
                        remote_name TEXT NOT NULL,
                        policy TEXT NOT NULL DEFAULT 'auto',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (server_id, remote_name)
                    )
                """)

    def _connect(self) -> sqlite3.Connection:
        assert self.path is not None
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    def _load_policies(self, server_id: str) -> dict[str, str]:
        if self.path is None:
            return {rname: pol for (sid, rname), pol in self._mem_policies.items() if sid == server_id}
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT remote_name, policy FROM mcp_tool_policies WHERE server_id=?",
                (server_id,),
            ).fetchall()
        return {row["remote_name"]: row["policy"] for row in rows}

    def _row_to_record(self, row: dict[str, Any]) -> dict[str, Any]:
        tools = []
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(row.get("tools_json") or "[]")
            if isinstance(parsed, list):
                tools = parsed
        headers = {}
        with suppress(json.JSONDecodeError, TypeError):
            parsed = json.loads(row.get("headers_json") or "{}")
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
        return {
            "server_id": row["server_id"],
            "slug": row["slug"],
            "name": row["name"],
            "url": row["url"],
            "transport": row["transport"],
            "description": row["description"] or "",
            "auth_header": row["auth_header"] or "Authorization",
            "auth_scheme": row["auth_scheme"] or "Bearer",
            "auth_token": row["auth_token"] or "",
            "headers": headers,
            "enabled": bool(row["enabled"]),
            "timeout_seconds": float(row["timeout_seconds"] or 25.0),
            "status": row["status"] or "idle",
            "last_error": row["last_error"] or "",
            "tools": tools,
            "last_synced_at": row["last_synced_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _raw_servers(self) -> list[dict[str, Any]]:
        if self.path is None:
            return [self._row_to_record(v) for v in self._mem_servers.values()]
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM mcp_servers ORDER BY created_at ASC").fetchall()
        return [self._row_to_record(dict(r)) for r in rows]

    def _get_raw(self, server_id: str) -> dict[str, Any] | None:
        if self.path is None:
            row = self._mem_servers.get(server_id)
            return self._row_to_record(row) if row else None
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM mcp_servers WHERE server_id=?", (server_id,)).fetchone()
        return self._row_to_record(dict(row)) if row else None

    def _effective_headers(self, rec: dict[str, Any]) -> dict[str, str]:
        headers = dict(rec.get("headers") or {})
        token = (rec.get("auth_token") or "").strip()
        if token:
            header_name = rec.get("auth_header") or "Authorization"
            scheme = rec.get("auth_scheme") or "Bearer"
            headers[header_name] = f"Bearer {token}" if scheme == "Bearer" else token
        return headers

    def secrets(self) -> list[str]:
        values: list[str] = []
        for rec in self._raw_servers():
            if rec.get("auth_token"):
                values.append(rec["auth_token"])
            for v in (rec.get("headers") or {}).values():
                if v:
                    values.append(v)
        return values

    def _public_server(self, rec: dict[str, Any]) -> dict[str, Any]:
        policies = self._load_policies(rec["server_id"])
        tools_public = []
        for item in rec["tools"]:
            rname = str(item.get("name") or "")
            if not rname:
                continue
            inferred = infer_mcp_permission(item)
            policy = policies.get(rname, "auto")
            effective = inferred if policy == "auto" else policy
            tools_public.append({
                "remote_name": rname,
                "qualified_name": f"mcp__{rec['slug']}__{_safe_tool_segment(rname)}",
                "description": str(item.get("description") or "").strip(),
                "inferred_permission": inferred,
                "policy": policy,
                "effective_permission": effective,
                "enabled": policy != "disabled",
                "parameters": _normalize_input_schema(item.get("inputSchema")),
            })
        return {
            "server_id": rec["server_id"],
            "slug": rec["slug"],
            "name": rec["name"],
            "url": rec["url"],
            "transport": rec["transport"],
            "description": rec["description"],
            "auth_header": rec["auth_header"],
            "auth_scheme": rec["auth_scheme"],
            "auth_configured": bool(rec["auth_token"]),
            "header_keys": sorted((rec["headers"] or {}).keys()),
            "enabled": rec["enabled"],
            "timeout_seconds": rec["timeout_seconds"],
            "status": rec["status"],
            "last_error": rec["last_error"],
            "last_synced_at": rec["last_synced_at"],
            "tool_count": len(tools_public),
            "enabled_tool_count": sum(1 for t in tools_public if t["enabled"]),
            "tools": tools_public,
        }

    def list_servers(self) -> list[dict[str, Any]]:
        return [self._public_server(rec) for rec in self._raw_servers()]

    def get_server(self, server_id: str) -> dict[str, Any]:
        rec = self._get_raw(server_id)
        if rec is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        return self._public_server(rec)

    def upsert_server(self, body: MCPServerUpsert, *, server_id: str | None = None) -> dict[str, Any]:
        existing = self._get_raw(server_id) if server_id else None
        if server_id and existing is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        sid = server_id or uuid4().hex[:12]
        slug = existing["slug"] if existing else self._unique_slug(body.name)
        now = _now_iso()
        url_changed = existing is not None and body.url != existing["url"]
        if body.clear_auth:
            token = ""
        elif body.auth_token is not None and body.auth_token != "":
            token = body.auth_token
        elif url_changed:
            # Changing MCP target URL automatically clears old credentials to prevent cross-host leakage.
            token = ""
        else:
            token = existing["auth_token"] if existing else ""
        if url_changed:
            headers = dict(body.headers) if body.headers else {}
        else:
            headers = body.headers if body.headers else (existing["headers"] if existing else {})
        row = {
            "server_id": sid,
            "slug": slug,
            "name": body.name,
            "url": body.url,
            "transport": body.transport,
            "description": body.description,
            "auth_header": body.auth_header,
            "auth_scheme": body.auth_scheme,
            "auth_token": token,
            "headers_json": json.dumps(headers, ensure_ascii=False),
            "enabled": 1 if body.enabled else 0,
            "timeout_seconds": float(body.timeout_seconds),
            "status": existing["status"] if existing else "idle",
            "last_error": existing["last_error"] if existing else "",
            "tools_json": json.dumps(existing["tools"], ensure_ascii=False) if existing else "[]",
            "last_synced_at": existing["last_synced_at"] if existing else None,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        if self.path is None:
            self._mem_servers[sid] = row
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO mcp_servers (
                        server_id, slug, name, url, transport, description,
                        auth_header, auth_scheme, auth_token, headers_json,
                        enabled, timeout_seconds, status, last_error, tools_json,
                        last_synced_at, created_at, updated_at
                    ) VALUES (
                        :server_id, :slug, :name, :url, :transport, :description,
                        :auth_header, :auth_scheme, :auth_token, :headers_json,
                        :enabled, :timeout_seconds, :status, :last_error, :tools_json,
                        :last_synced_at, :created_at, :updated_at
                    )
                    ON CONFLICT(server_id) DO UPDATE SET
                        name=excluded.name,
                        url=excluded.url,
                        transport=excluded.transport,
                        description=excluded.description,
                        auth_header=excluded.auth_header,
                        auth_scheme=excluded.auth_scheme,
                        auth_token=excluded.auth_token,
                        headers_json=excluded.headers_json,
                        enabled=excluded.enabled,
                        timeout_seconds=excluded.timeout_seconds,
                        updated_at=excluded.updated_at
                """, row)
        return self.get_server(sid)

    def _unique_slug(self, name: str) -> str:
        base = _slugify(name, "mcp")
        existing_slugs = {rec["slug"] for rec in self._raw_servers()}
        if base not in existing_slugs:
            return base
        for idx in range(2, 100):
            cand = f"{base[:20]}_{idx}"
            if cand not in existing_slugs:
                return cand
        return f"mcp_{uuid4().hex[:6]}"

    def set_enabled(self, server_id: str, enabled: bool) -> dict[str, Any]:
        rec = self._get_raw(server_id)
        if rec is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        now = _now_iso()
        if self.path is None:
            self._mem_servers[server_id]["enabled"] = 1 if enabled else 0
            self._mem_servers[server_id]["updated_at"] = now
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    "UPDATE mcp_servers SET enabled=?, updated_at=? WHERE server_id=?",
                    (1 if enabled else 0, now, server_id),
                )
        return self.get_server(server_id)

    def delete_server(self, server_id: str) -> None:
        if self._get_raw(server_id) is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        if self.path is None:
            self._mem_servers.pop(server_id, None)
            for key in [k for k in self._mem_policies if k[0] == server_id]:
                self._mem_policies.pop(key, None)
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM mcp_tool_policies WHERE server_id=?", (server_id,))
                conn.execute("DELETE FROM mcp_servers WHERE server_id=?", (server_id,))

    def set_tool_policy(self, server_id: str, remote_name: str, policy: str) -> dict[str, Any]:
        if self._get_raw(server_id) is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        now = _now_iso()
        if self.path is None:
            self._mem_policies[(server_id, remote_name)] = policy
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    INSERT INTO mcp_tool_policies (server_id, remote_name, policy, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(server_id, remote_name) DO UPDATE SET
                        policy=excluded.policy, updated_at=excluded.updated_at
                """, (server_id, remote_name, policy, now))
        return self.get_server(server_id)

    def update_sync_result(self, server_id: str, *, tools: list[dict[str, Any]] | None = None, error: str = "") -> dict[str, Any]:
        rec = self._get_raw(server_id)
        if rec is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        now = _now_iso()
        status = "error" if error else "connected"
        tools_json = json.dumps(tools if tools is not None else rec["tools"], ensure_ascii=False)
        if self.path is None:
            row = self._mem_servers[server_id]
            row["status"] = status
            row["last_error"] = error[:400]
            row["tools_json"] = tools_json
            row["last_synced_at"] = now
            row["updated_at"] = now
        else:
            with closing(self._connect()) as conn, conn:
                conn.execute("""
                    UPDATE mcp_servers
                    SET status=?, last_error=?, tools_json=?, last_synced_at=?, updated_at=?
                    WHERE server_id=?
                """, (status, error[:400], tools_json, now, now, server_id))
        return self.get_server(server_id)

    async def sync_server(self, server_id: str) -> dict[str, Any]:
        rec = self._get_raw(server_id)
        if rec is None:
            raise ProviderError(404, "mcp_server_not_found", "MCP 服务不存在。")
        client = RemoteMCPClient(rec["url"], self._effective_headers(rec), timeout=rec["timeout_seconds"])
        try:
            tools = await client.list_tools()
        except ProviderError as exc:
            self.update_sync_result(server_id, error=exc.message)
            raise
        return self.update_sync_result(server_id, tools=tools, error="")

    def build_tool_adapters(self) -> list[MCPToolAdapter]:
        adapters: list[MCPToolAdapter] = []
        seen_names: set[str] = set()
        for rec in self._raw_servers():
            if not rec["enabled"]:
                continue
            policies = self._load_policies(rec["server_id"])
            headers = self._effective_headers(rec)
            for item in rec["tools"]:
                rname = str(item.get("name") or "").strip()
                if not rname:
                    continue
                policy = policies.get(rname, "auto")
                if policy == "disabled":
                    continue
                permission = infer_mcp_permission(item) if policy == "auto" else policy
                if permission not in ("read", "write", "paid"):
                    permission = "write"
                qname = f"mcp__{rec['slug']}__{_safe_tool_segment(rname)}"
                if qname in seen_names:
                    continue
                seen_names.add(qname)
                adapters.append(
                    MCPToolAdapter(
                        server_id=rec["server_id"],
                        server_name=rec["name"],
                        server_url=rec["url"],
                        headers=headers,
                        timeout_seconds=rec["timeout_seconds"],
                        remote_name=rname,
                        qualified_name=qname,
                        description=str(item.get("description") or "").strip(),
                        parameters=_normalize_input_schema(item.get("inputSchema")),
                        permission=permission,
                    )
                )
        return adapters
