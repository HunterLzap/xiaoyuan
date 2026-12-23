import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field, replace
import hashlib
import json
import logging
import re
from time import monotonic
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from websockets.exceptions import ConnectionClosed, WebSocketException

from .audit_store import _redact_text, redact_value
from .llm import Completion, OpenAICompatibleProvider, ProviderError
from .prompt_builder import build_system_prompt, build_turn_ephemeral_note
from .realtime import DirectConnect, is_qwen_audio_realtime
from .schemas import TokenUsage
from .speech_text import function_call_output_payload
from .text_tool_selection import TextToolSelection
from .tool_dialogue import (
    DESKTOP_TOOL_NAMES,
    TOOL_LOADING_NAME,
    combine_usage,
    context_is_desktop_turn,
    is_readonly_tool,
    turn_limits,
)

logger = logging.getLogger(__name__)
_NATIVE_SEARCH_STUB_RE = re.compile(r"(?:这就|马上|立刻|帮你|给你|先去|去).{0,8}(?:查|搜|看)|稍等")
_IDLE_POOL_TTL_SECONDS = 75.0
_MAX_POOL_SIZE = 16


def _is_socket_closed(sock: Any) -> bool:
    if getattr(sock, "closed", False) is True:
        return True
    state = getattr(sock, "state", None)
    if state is not None:
        name = getattr(state, "name", str(state)).upper()
        if name in {"CLOSING", "CLOSED"}:
            return True
    return False


@dataclass
class _PooledRealtimeSocket:
    stack: AsyncExitStack
    socket: Any
    endpoint: str
    last_used: float
    config_hash: str | None = None
    synced_msgs: list[tuple[str, str]] = field(default_factory=list)


def _config_hash(session_config: dict) -> str:
    canonical = json.dumps(session_config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unsynced_offset(synced: list[tuple[str, str]], non_sys: list[tuple[str, str]]) -> int | None:
    if not synced:
        return 0
    if len(non_sys) >= len(synced) and non_sys[: len(synced)] == synced:
        return len(synced)
    if len(non_sys) > 1 and len(non_sys) - 1 <= len(synced) and synced[-(len(non_sys) - 1) :] == non_sys[:-1]:
        return len(non_sys) - 1
    return None


def _upstream_error_detail(event: dict, secrets: tuple | list = ()) -> str:
    err = event.get("error") if isinstance(event.get("error"), dict) else None
    if err is None:
        status_details = (event.get("response") or {}).get("status_details")
        if isinstance(status_details, dict) and isinstance(status_details.get("error"), dict):
            err = status_details["error"]
    if not err:
        resp_status = (event.get("response") or {}).get("status")
        if resp_status and resp_status != "completed":
            return _redact_text(f"status={resp_status}", secrets)
        return ""
    code = str(err.get("code") or "").strip()
    message = str(err.get("message") or "").strip()
    parts = [part for part in (code, message) if part]
    detail = " - ".join(parts) if parts else json.dumps(err, ensure_ascii=False)
    return _redact_text(detail, secrets)[:260]


class RealtimeTextProvider:
    def __init__(self, settings, *, idle_ttl: float = _IDLE_POOL_TTL_SECONDS):
        self.settings = settings
        self.idle_ttl = float(idle_ttl)
        self._pool: dict[str, _PooledRealtimeSocket] = {}

    native_tool_continuation = True

    async def _close_entry(self, entry: _PooledRealtimeSocket | None) -> None:
        if entry is None:
            return
        with suppress(Exception):
            await entry.stack.aclose()

    async def _evict_expired(self) -> None:
        now = monotonic()
        expired_keys = [sid for sid, entry in self._pool.items() if now - entry.last_used > self.idle_ttl]
        for sid in expired_keys:
            await self._close_entry(self._pool.pop(sid, None))

    async def _checkout_entry(
        self, sid: str | None, endpoint: str, non_sys: list[tuple[str, str]],
    ) -> tuple[_PooledRealtimeSocket | None, int]:
        await self._evict_expired()
        if sid is None:
            return None, 0
        entry = self._pool.pop(sid, None)
        if entry is None:
            return None, 0
        if entry.endpoint != endpoint or _is_socket_closed(entry.socket):
            await self._close_entry(entry)
            return None, 0
        offset = _unsynced_offset(entry.synced_msgs, non_sys)
        if offset is None:
            await self._close_entry(entry)
            return None, 0
        return entry, offset

    async def evict_session(self, sid: str) -> None:
        entry = self._pool.pop(str(sid), None)
        if entry is not None:
            await self._close_entry(entry)

    async def complete_stream(self, messages, *, tool_context=None, results=None) -> AsyncGenerator[str | Completion, None]:
        settings = self.settings
        if settings.rt_provider == "compatible":
            address = settings.rt_endpoint
        elif settings.rt_workspace:
            address = f"wss://{settings.rt_workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime"
        else:
            address = "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"
        if "model=" in address:
            endpoint = address
        else:
            sep = "&" if "?" in address else "?"
            endpoint = address + sep + urlencode({"model": settings.rt_model})
        request_pending = False
        round_results = results if results is not None else []
        initial_results_len = len(round_results)

        allowed = getattr(tool_context, "allowed", set()) or set()
        use_native_search = (
            settings.rt_provider == "bailian"
            and is_qwen_audio_realtime(settings.rt_model)
            and "web_search" in allowed
        )
        is_desktop = context_is_desktop_turn(tool_context)
        excluded_tools = {"web_search", "get_weather"} if use_native_search else set()
        if not is_desktop:
            excluded_tools |= DESKTOP_TOOL_NAMES
        assistant_content_type = (
            "output_text"
            if settings.rt_provider == "bailian" and is_qwen_audio_realtime(settings.rt_model)
            else "text"
        )
        secrets = [settings.rt_api_key.get_secret_value(), *(getattr(tool_context, "secrets", None) or ())]

        def raise_upstream(event: dict):
            detail = _upstream_error_detail(event, secrets)
            logger.warning(
                "realtime_text upstream error event=%s detail=%s",
                event.get("type"),
                detail or json.dumps(redact_value(event, secrets), ensure_ascii=False)[:400],
            )
            raise ProviderError(
                502,
                "realtime_text_failed",
                f"实时模型文字请求失败：{detail}" if detail else "实时模型文字请求失败，请检查接入配置。",
            )

        allowed_for_turn = allowed if is_desktop else (set(allowed) - DESKTOP_TOOL_NAMES)
        max_rounds, _ = turn_limits(allowed_for_turn)
        timeout_budget = (
            max(float(settings.timeout_seconds), 120.0)
            if (is_desktop and (allowed & DESKTOP_TOOL_NAMES))
            else float(settings.timeout_seconds)
        )
        raw_sid = getattr(tool_context, "session_id", None) if tool_context is not None else None
        sid = str(raw_sid) if raw_sid is not None else None

        joined = "\n".join(message["content"] for message in messages if message["role"] == "system")
        non_sys: list[tuple[str, str]] = [
            (message["role"], str(message.get("content") or ""))
            for message in messages
            if message["role"] != "system" and str(message.get("content") or "")
        ]
        state_getter = (
            getattr(tool_context, "turn_state_text", None)
            or getattr(tool_context, "order_state_text", None)
        )
        turn_state = str(state_getter()) if callable(state_getter) else ""
        ephemeral_note = build_turn_ephemeral_note(turn_state or None)

        eligible_defs = (
            [
                item for item in tool_context.definitions(compact=True)
                if item.get("function", item).get("name") not in excluded_tools
            ]
            if tool_context is not None else []
        )
        selection = (
            TextToolSelection(tool_context, exclude=excluded_tools)
            if (
                tool_context is not None
                and getattr(tool_context, "registry", None) is not None
                and getattr(settings, "rt_lazy_tools", True)
                and len(eligible_defs) > 5
            )
            else None
        )

        def selected_config():
            nested = settings.rt_provider == "bailian"
            if selection is not None:
                active_names = [n for n in selection.active_names() if n not in excluded_tools]
                defs = selection.definitions(nested=nested)
            elif tool_context is not None:
                defs = tool_context.definitions(nested=nested, compact=True)
                active_names = [
                    item.get("function", item).get("name")
                    for item in defs
                    if item.get("function", item).get("name")
                    and item.get("function", item).get("name") not in excluded_tools
                ]
            else:
                active_names, defs = [], []
            if excluded_tools:
                defs = [item for item in defs if item.get("function", item).get("name") not in excluded_tools]
            mem_store = getattr(tool_context, "memory_store", None) if tool_context is not None else None
            sk_store = getattr(tool_context, "skill_store", None) if tool_context is not None else None
            instructions = build_system_prompt(
                settings, "text", active_names, assistant_prompt=joined,
                compact=True, native_search=use_native_search,
                memory_block=mem_store.format_stable_block() if mem_store is not None else "",
                skill_catalog_block=sk_store.catalog_prompt_block() if sk_store is not None else "",
            )
            if selection is not None:
                instructions += selection.instructions()
            return {"instructions": instructions, "tools": defs}

        entry: _PooledRealtimeSocket | None = None
        completed = False
        try:
            async with asyncio.timeout(timeout_budget):
                entry, offset = await self._checkout_entry(sid, endpoint, non_sys)
                for attempt in range(2):
                    reused = entry is not None
                    emitted_any = False
                    executed_any = False
                    try:
                        if entry is None:
                            stack = AsyncExitStack()
                            try:
                                socket = await stack.enter_async_context(
                                    DirectConnect(
                                        endpoint, proxy=None, close_timeout=2, max_size=4 * 1024 * 1024,
                                        additional_headers={"Authorization": "Bearer " + settings.rt_api_key.get_secret_value()},
                                    )
                                )
                                entry = _PooledRealtimeSocket(
                                    stack=stack, socket=socket, endpoint=endpoint, last_used=monotonic(),
                                )
                                created = json.loads(await entry.socket.recv())
                                if created.get("type") != "session.created":
                                    raise_upstream(created)
                            except BaseException:
                                await stack.aclose()
                                entry = None
                                raise
                            offset = 0

                        socket = entry.socket

                        async def send(kind, *, _sock=socket, **fields):
                            await _sock.send(json.dumps({"type": kind, "event_id": uuid4().hex, **fields}))

                        session_config: dict = {"modalities": ["text"], "turn_detection": None, **selected_config()}
                        if use_native_search:
                            session_config["enable_search"] = True
                            session_config["search_options"] = {"enable_source": True}
                        cfg_hash = _config_hash(session_config)
                        if cfg_hash != entry.config_hash:
                            await send("session.update", session=session_config)
                            while True:
                                event = json.loads(await socket.recv())
                                if event.get("type") == "session.updated":
                                    break
                                if event.get("type") == "error":
                                    raise_upstream(event)
                            entry.config_hash = cfg_hash

                        to_send = non_sys[offset:]
                        last_user_idx = max(
                            (idx for idx, (role, _) in enumerate(to_send) if role == "user"),
                            default=-1,
                        )
                        for idx, (role, content_text) in enumerate(to_send):
                            send_text = (
                                f"{content_text}\n\n{ephemeral_note}"
                                if idx == last_user_idx and ephemeral_note
                                else content_text
                            )
                            await send("conversation.item.create", item={
                                "type": "message",
                                "role": role,
                                "content": [{
                                    "type": "input_text" if role == "user" else assistant_content_type,
                                    "text": send_text,
                                }],
                            })

                        request_pending = True
                        await send("response.create")
                        function_calls, round_index = {}, 0
                        response_text, full_reply, native_search_nudged = "", "", False
                        while True:
                            event = json.loads(await socket.recv())
                            kind = event.get("type")
                            if kind == "response.created" and tool_context is not None:
                                tool_context.mark_sent(list(tool_context.outputs))
                            if kind in ("response.text.delta", "response.output_text.delta"):
                                delta = event.get("delta") or ""
                                if delta:
                                    emitted_any = True
                                    response_text += delta
                                    full_reply += delta
                                    yield delta
                            elif kind == "error":
                                raise_upstream(event)
                            elif kind == "response.output_item.done" and event.get("item", {}).get("type") == "function_call":
                                item = event["item"]
                                function_calls[item["call_id"]] = item
                            elif kind == "response.function_call_arguments.done":
                                function_calls.setdefault(event["call_id"], {}).update(event)
                            elif kind == "response.done":
                                response = event["response"]
                                if response.get("status") != "completed":
                                    raise_upstream(event)
                                usage = response.get("usage") or {}
                                search_results = (response.get("search_info") or {}).get("search_results") or []
                                search_count = ((usage.get("plugins") or {}).get("search") or {}).get("count") or 0
                                for item in response.get("output", []):
                                    if item.get("type") == "function_call":
                                        function_calls[item["call_id"]] = item
                                result = Completion(
                                    None,
                                    TokenUsage.from_provider(usage) if usage else None,
                                    "tool_calls" if function_calls else "stop",
                                )
                                round_results.append(result)
                                request_pending = False
                                if not function_calls:
                                    stub_text = response_text.strip()
                                    if (
                                        use_native_search and not native_search_nudged
                                        and search_count == 0 and not search_results
                                        and 0 < len(stub_text) <= 32
                                        and _NATIVE_SEARCH_STUB_RE.search(stub_text)
                                    ):
                                        native_search_nudged = True
                                        logger.info("realtime_text native_search stub detected, nudging once")
                                        emitted_any = True
                                        full_reply += "\n\n"
                                        yield "\n\n"
                                        response_text = ""
                                        await send("conversation.item.create", item={
                                            "type": "message",
                                            "role": "user",
                                            "content": [{"type": "input_text", "text": "请直接联网搜索并一次性给出具体查询结果与数据时间，不要只说正在查询。"}],
                                        })
                                        request_pending = True
                                        await send("response.create")
                                        continue
                                    completed = True
                                    if sid is not None:
                                        entry.synced_msgs = [*non_sys, ("assistant", full_reply)]
                                        entry.last_used = monotonic()
                                        self._pool[sid] = entry
                                        while len(self._pool) > _MAX_POOL_SIZE:
                                            oldest_sid = min(self._pool, key=lambda k: self._pool[k].last_used)
                                            if oldest_sid == sid:
                                                break
                                            await self._close_entry(self._pool.pop(oldest_sid, None))
                                    yield replace(result, usage=combine_usage(round_results))
                                    return
                                if tool_context is None:
                                    raise ProviderError(502, "tool_not_configured", "模型请求了未配置的工具。")
                                if round_index >= max_rounds:
                                    raise ProviderError(502, "tool_limit", "本轮工具调用已达上限，未继续执行。")
                                executed_any = True
                                loading_only = True
                                active_before = selection.active_names() if selection is not None else ()
                                call_items = list(function_calls.items())
                                if len(call_items) > 1 and all(
                                    is_readonly_tool(tool_context, call.get("name", ""))
                                    for _, call in call_items
                                ):
                                    outputs = list(await asyncio.gather(*(
                                        tool_context.execute(call.get("name", ""), call.get("arguments", "{}"), call_id)
                                        for call_id, call in call_items
                                    )))
                                else:
                                    outputs = []
                                    halted_reason = ""
                                    for call_id, call in call_items:
                                        cname = str(call.get("name") or "")
                                        if halted_reason and not is_readonly_tool(tool_context, cname):
                                            outputs.append({
                                                "error": "batch_halted",
                                                "execution_status": "not_run",
                                                "executed": False,
                                                "message": f"前序工具触发 {halted_reason}，已中止后续写工具 {cname}。",
                                            })
                                            continue
                                        out = await tool_context.execute(cname, call.get("arguments", "{}"), call_id)
                                        outputs.append(out)
                                        if isinstance(out, dict):
                                            err_code = str(out.get("error") or "")
                                            if err_code in {"confirmation_required", "screen_changed", "uncertain_outcome", "desktop_aborted"}:
                                                halted_reason = err_code
                                for (call_id, call), output in zip(call_items, outputs, strict=True):
                                    if call.get("name") != TOOL_LOADING_NAME or (isinstance(output, dict) and output.get("error")):
                                        loading_only = False
                                    await send("conversation.item.create", item={
                                        "type": "function_call_output",
                                        "call_id": call_id,
                                        "output": function_call_output_payload(output),
                                    })
                                    tool_context.mark_sent([call_id])
                                function_calls = {}
                                if not loading_only:
                                    round_index += 1
                                if round_index == max_rounds or (selection is not None and selection.active_names() != active_before):
                                    if round_index == max_rounds:
                                        await send("session.update", session={"tools": []})
                                        entry.config_hash = None
                                    else:
                                        next_cfg = {"modalities": ["text"], "turn_detection": None, **selected_config()}
                                        if use_native_search:
                                            next_cfg["enable_search"] = True
                                            next_cfg["search_options"] = {"enable_source": True}
                                        await send("session.update", session=next_cfg)
                                        entry.config_hash = _config_hash(next_cfg)
                                    while True:
                                        update = json.loads(await socket.recv())
                                        if update.get("type") == "error":
                                            raise_upstream(update)
                                        if update.get("type") == "session.updated":
                                            break
                                response_text = ""
                                request_pending = True
                                await send("response.create")
                    except ConnectionClosed:
                        await self._close_entry(entry)
                        entry = None
                        if reused and attempt == 0 and not emitted_any and not executed_any:
                            del round_results[initial_results_len:]
                            request_pending = False
                            logger.info("realtime_text pooled WSS closed, reconnecting once")
                            continue
                        raise
        except ProviderError:
            raise
        except TimeoutError:
            raise ProviderError(504, "realtime_text_timeout", "实时模型文字回答超时。") from None
        except (WebSocketException, OSError, ValueError, KeyError) as exc:
            logger.warning("realtime_text connection/protocol error: %s", type(exc).__name__)
            raise ProviderError(502, "realtime_text_failed", f"实时模型文字请求失败：{type(exc).__name__}") from None
        finally:
            if request_pending:
                round_results.append(Completion(None, None, None))
            if not completed or sid is None or self._pool.get(sid) is not entry:
                if entry is not None:
                    await self._close_entry(entry)

    async def complete(self, messages):
        reply = ""
        result = None
        async for item in self.complete_stream(messages):
            if isinstance(item, str):
                reply += item
            else:
                result = item
        result = result or Completion(None, None, None)
        result.reply = reply
        return result

    async def close(self):
        entries = list(self._pool.values())
        self._pool.clear()
        for entry in entries:
            await self._close_entry(entry)


def build_chat_provider(settings):
    mode = getattr(settings, "effective_text_mode", None)
    if mode is None:
        raw_mode = getattr(settings, "text_provider_mode", "auto")
        mode = ("realtime" if getattr(settings, "voice_mode", "realtime") == "realtime" else "chat") if raw_mode == "auto" else raw_mode
    return RealtimeTextProvider(settings) if mode == "realtime" else OpenAICompatibleProvider(settings)
