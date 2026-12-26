import asyncio
import base64
from collections import deque
from contextlib import suppress
import hashlib
import json
import logging
import re
from urllib.parse import urlencode
from uuid import UUID, uuid4
from time import monotonic
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from .ack_cache import pick_ack_pcm
from .audio_codec import resample_pcm16_mono
from .control_parser import (
    MUTATING_CONTROL_TOOLS,
    clarify_control_text,
    control_plan,
    execute_control_plan,
    is_pure_control_command,
)
from .desktop import build_desktop_planner_config, supports_native_vision
from .desktop_instant import DesktopInstantMatcher, InstantDesktopAction
from .llm import Completion, OpenAICompatibleProvider, ProviderError
from .schemas import TokenUsage
from .text_tool_selection import TextToolSelection, is_desktop_task_turn
from .tool_dialogue import (
    DESKTOP_TOOL_NAMES,
    ToolConversation,
    combine_usage,
    context_is_desktop_turn,
    desktop_unavailable_reason,
    is_readonly_tool,
    turn_limits,
)
from .speech_text import normalize_for_speech, function_call_output_payload
from .prompt_builder import build_system_prompt, build_turn_ephemeral_note
from .audio_fx import RealtimeAudio
from .audit_store import redact_value
from .tool_gateway import _CONFIRM_RE, _WAKE_PREFIX_RE


logger = logging.getLogger(__name__)
_INSTANT_DESKTOP_MATCHER = DesktopInstantMatcher()

_ACK_TRIGGER_TOOLS = frozenset({
    "web_search", "search_personal_knowledge", "search_m5stack", "desktop_inspect_screen",
    "desktop_open", "desktop_gui_action", "desktop_run_command",
})

_WAKE_PREFIX = re.compile(r"^(?:(?:小[圆元源]|xiaoyuan|小?(?:塔|太)[菲妃]|小?菲|taffy)[，,、\s]*)+", re.I)
_TRAILING_PUNCT = re.compile(r"[。！!？?~～，,、.\s]+$")
_POLITE_PREFIX = re.compile(r"^(?:(?:好[的啦呀了]?|行[的啦呀了]?|先去?|请|你|那|快去?|赶紧|麻烦|可以了?)[，,、\s]*)+")
_POLITE_SUFFIX = re.compile(r"(?:[吧啦呀啊哦嘛了]|一下|好了|行吗|好吗)+$")
_EXACT_STOP_COMMANDS = {
    "闭嘴", "关机", "关闭", "关闭对话", "关闭聊天", "关闭语音", "关闭连接",
    "退下", "先退下", "退下休息", "闭口", "别说了", "不要说了", "停止说话", "别讲了", "不讲了",
    "别念了", "停止播报", "停下", "先休息吧", "去休息吧", "你先休息",
    "退出", "退出对话", "退出聊天", "待机", "进入待机", "去待机", "先待机",
    "休息", "去休息", "先休息", "休眠", "结束",
}
_POLITE_GOODBYE_COMMANDS = {"再见", "拜拜", "不聊了", "不说了", "先这样", "结束对话", "结束聊天"}
_TASK_ABORT_COMMANDS = {
    "停", "停一停", "停止", "停止操作", "停下来", "别动", "别动了",
    "别操作", "别操作了", "不要动", "不要操作", "取消", "取消操作",
    "住手", "别点", "别点了", "stop", "cancel",
}
_QUESTION_MARKERS = re.compile(r"[吗？?]|怎么|什么|为什么|哪个|几|意思")


def _normalize_short_command(text: str) -> tuple[str, str] | None:
    if not text:
        return None
    raw = text.strip().lower()
    if _QUESTION_MARKERS.search(raw):
        return None
    cleaned = _TRAILING_PUNCT.sub("", raw)
    cleaned = _WAKE_PREFIX.sub("", cleaned).strip()
    cleaned = _POLITE_PREFIX.sub("", cleaned).strip()
    cleaned_no_suffix = _TRAILING_PUNCT.sub("", _POLITE_SUFFIX.sub("", cleaned)).strip()
    return cleaned, cleaned_no_suffix


def _is_end_intent(text: str) -> bool:
    """仅识别明确指向结束本轮对话的短指令，避免误伤包含“结束/不用”的正常句子。"""
    normalized = _normalize_short_command(text)
    if normalized is None:
        return False
    cleaned, cleaned_no_suffix = normalized
    if cleaned in _EXACT_STOP_COMMANDS or cleaned_no_suffix in _EXACT_STOP_COMMANDS:
        return True
    if len(cleaned_no_suffix) <= 8 and (cleaned in _POLITE_GOODBYE_COMMANDS or cleaned_no_suffix in _POLITE_GOODBYE_COMMANDS):
        return True
    return False


def _is_abort_task_intent(text: str) -> bool:
    """识别电脑/工具执行过程中的即时中止短指令（如“停止”“别动”“住手”）。"""
    normalized = _normalize_short_command(text)
    if normalized is None:
        return False
    cleaned, cleaned_no_suffix = normalized
    if len(cleaned_no_suffix) <= 10 and (cleaned in _TASK_ABORT_COMMANDS or cleaned_no_suffix in _TASK_ABORT_COMMANDS):
        return True
    parts = [part.strip() for part in re.split(r"[，,、\s]+", cleaned) if part.strip()]
    if 1 < len(parts) <= 3:
        matched_abort = False
        for part in parts:
            part_norm = _normalize_short_command(part)
            if part_norm is None:
                return False
            p_clean, p_no_suffix = part_norm
            if p_clean in _TASK_ABORT_COMMANDS or p_no_suffix in _TASK_ABORT_COMMANDS:
                matched_abort = True
            elif p_clean not in _EXACT_STOP_COMMANDS and p_no_suffix not in _EXACT_STOP_COMMANDS:
                return False
        return matched_abort
    return False


def _is_benign_upstream_error(event: dict) -> bool:
    raw_err = event.get("error")
    err: dict = raw_err if isinstance(raw_err, dict) else {}
    code = str(err.get("code") or "").strip().lower()
    msg = str(err.get("message") or "").strip().lower()
    if code in {"response_cancel_not_active", "conversation_already_has_active_response"}:
        return True
    return (
        "no active response" in msg
        or "cancellation failed" in msg
        or "manual response is already in progress" in msg
        or "already has an active response" in msg
        or "while another response is in progress" in msg
    )


def is_qwen_audio_realtime(model: str) -> bool:
    return (model or "").strip().lower().startswith("qwen-audio-")


def _build_steer_planner_question(goal: str, summaries: list[dict], supplement: str) -> str:
    completed_lines: list[str] = []
    for item in summaries or ():
        if not isinstance(item, dict) or item.get("status") != "ok":
            continue
        tname = str(item.get("tool_name") or "").strip()
        if not tname or tname == "desktop_task_scope":
            continue
        detail = str(item.get("detail") or "").strip()
        raw_resp = item.get("response")
        resp: dict = raw_resp if isinstance(raw_resp, dict) else {}
        raw_win = resp.get("active_window")
        win: dict = raw_win if isinstance(raw_win, dict) else {}
        win_app = str(win.get("app") or "").strip()
        win_title = str(win.get("title") or "").strip()
        extra = ""
        if win_app or win_title:
            win_label = " - ".join(part for part in (win_app, win_title) if part)[:48]
            extra = f" [窗口: {win_label}]"
        completed_lines.append(f"- {tname}" + (f"：{detail}" if detail else "") + extra)
    recent_steps = completed_lines[-6:]
    steps_text = "\n".join(recent_steps) if recent_steps else "（尚无已完成步骤）"
    goal_text = (goal or "").strip() or "（继续当前电脑任务）"
    return (
        f"【原任务】{goal_text}\n"
        f"【已完成步骤】\n{steps_text}\n"
        f"【用户中途补充】{(supplement or '').strip()}\n"
        "请先结合原任务与已完成步骤，通过 desktop_task_scope 声明 relation='continue' 或 'new'（可与下一步动作同批调用），再继续执行。"
    )


class DirectConnect(connect):
    def process_redirect(self, exc):
        return exc


class RealtimeTurn:
    def __init__(self, service, session_id, source, emit, manual, *, config=None):
        self.service = service
        self.config = service.settings if config is None else config
        self.sid = session_id or service.new_session()
        self.session = service.get_session(self.sid)
        self.provider = "百炼" if self.config.rt_provider=="bailian" else "Omni 兼容接口"
        self.usage = None
        self.started = monotonic()
        self.first_audio_ms: int | None = None
        self.source = source
        self.emit = emit
        self.manual = manual
        self.ws_opened_at: float = monotonic()
        self.turns_in_ws: int = 0
        self._defer_response: bool = bool(getattr(self.config, "rt_defer_response_until_transcript", False)) and not self.manual
        self._voice_tool_selection: TextToolSelection | None = None
        self._awaiting_session_update_turn_id: UUID | None = None
        self._session_update_acks: deque[UUID | None] = deque()
        self.turn_id = uuid4()
        self.ws = None
        self.reader = None
        self.committed = False
        self.user = ""
        self.transcription_done = False
        self.transcription_ready = asyncio.Event()
        self.reply = ""            # 跨全部模型响应的完整转写（含工具续答），不覆盖已输出文本
        self._response_text = ""   # 当前这一次模型响应自身的转写
        self._transcript_seq = 0   # 响应分段序号：每个 response.created 自增，兼容无 response_id 的响应
        self.response_done = False
        self.saved = False
        self.continuous = False
        self.active_response = None
        self.ignore_responses = set()
        self.previous_item = None
        self.item = None
        self.begun = False
        self.audio_sent = False
        self.input_closed = False
        self.audio = RealtimeAudio(lambda: self.service.settings, self.emit_pcm)
        self.tool_task = None
        self.pending_tools = {}
        self.tool_rounds = 0
        self.model_results = []
        self.tool_context = service.tool_context(self.sid, self.turn_id, source)
        self.required_controls = set()
        self.pending_audio = []
        self.held_text = False
        self.control_failure = None
        self.control_plan_cache = None
        self.control_continuation = False
        self.control_notice = ""
        self._delegating_desktop = False
        self._delegated_cancelled_response = False
        self._delegation_goal = ""
        self._suppress_late_response = False
        self._compatible_ga = False
        self._last_session_config_hash: str | None = None

    def _start_response_segment(self):
        # 每个 response.created 都强制开新的一段（不依赖 response_id）：首答和每次工具续答
        # 各自从空文本累计，done 只校正本段，避免覆盖此前已说出的开场/正文。
        self._transcript_seq += 1
        self._response_text = ""

    def _append_transcript_delta(self, delta):
        if not delta:
            return
        self._response_text += delta
        self.reply += delta

    def _finalize_response_transcript(self, transcript):
        if not transcript:
            return
        if not self._response_text:
            # 没有收到逐字增量时，以本段完整转写为准并入。
            self._response_text = transcript
            self.reply += transcript
        else:
            # 已有逐字增量，结束事件只校正本段自身的文本，不重复累加，也不影响更早的段。
            self.reply = self.reply[: len(self.reply) - len(self._response_text)] + transcript
            self._response_text = transcript

    def _uses_native_web_search(self) -> bool:
        allowed = getattr(getattr(self, "tool_context", None), "allowed", None) or set()
        return (
            self.config.rt_provider == "bailian"
            and is_qwen_audio_realtime(self.config.rt_model)
            and "web_search" in allowed
        )

    def _realtime_tool_definitions(self, nested=False):
        if self._voice_tool_selection is not None:
            defs = self._voice_tool_selection.definitions(nested=nested)
        else:
            registry = getattr(self.tool_context, "registry", None)
            if registry is None:
                return []
            gateway = getattr(self.tool_context, "tool_gateway", None)
            defs = (gateway.definitions(registry, nested=nested, include_side_effects=True)
                    if gateway is not None else registry.definitions(nested=nested))
        excluded = set()
        if self._uses_native_web_search():
            excluded |= {"web_search", "get_weather"}
        if self._defer_response and self.user and not context_is_desktop_turn(self.tool_context):
            excluded |= DESKTOP_TOOL_NAMES
        if excluded:
            defs = [item for item in defs if item.get("function", item).get("name") not in excluded]
        return defs

    def tool_instructions(self):
        max_rounds, _ = turn_limits(getattr(self.tool_context, "allowed", None))
        tool_names = ([item.get("function", item)["name"] for item in self._realtime_tool_definitions()]
                      if getattr(self.tool_context, "registry", None)
                      and self.tool_rounds < max_rounds and not self.control_continuation else [])
        mem_store = getattr(self.tool_context, "memory_store", None)
        sk_store = getattr(self.tool_context, "skill_store", None)
        instructions = build_system_prompt(
            self.config, "voice", tool_names,
            native_search=self._uses_native_web_search(),
            memory_block=mem_store.format_stable_block() if mem_store is not None else "",
            skill_catalog_block=sk_store.catalog_prompt_block() if sk_store is not None else "",
        )
        if self._voice_tool_selection is not None:
            instructions += self._voice_tool_selection.instructions()
        return instructions

    @staticmethod
    def _session_config_hash(instructions: str, tools: list) -> str:
        canonical = json.dumps(
            {"instructions": instructions, "tools": tools},
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def refresh_tools(self, *, response_turn_id: UUID | None = None):
        max_rounds, _ = turn_limits(getattr(self.tool_context, "allowed", None))
        tools = (
            self._realtime_tool_definitions(nested=self.config.rt_provider == "bailian")
            if getattr(self.tool_context, "registry", None)
            and self.tool_rounds < max_rounds and not self.control_continuation
            else []
        )
        instructions = self.tool_instructions()
        cfg_hash = self._session_config_hash(instructions, tools)
        if cfg_hash == getattr(self, "_last_session_config_hash", None):
            if response_turn_id is not None:
                if self._session_update_acks:
                    self._session_update_acks[-1] = response_turn_id
                else:
                    self._awaiting_session_update_turn_id = None
                    if not self.saved and not self.response_done:
                        await self.send("response.create")
            return False
        self._last_session_config_hash = cfg_hash
        session_patch: dict = {"tools": tools, "instructions": instructions}
        if self._compatible_ga:
            session_patch["type"] = "realtime"
        await self.send("session.update", session=session_patch, response_turn_id=response_turn_id)
        return True

    def output_blocked(self):
        if self.control_continuation:
            return False
        return self.tool_context.control_error(self.required_controls, self.reply) is not None

    async def continue_in_session(self, honest_text):
        if self.control_continuation:
            return False
        self.control_continuation = True
        self._awaiting_session_update_turn_id = None
        self.control_notice = honest_text
        self.pending_audio.clear()
        self.held_text = False
        await self.audio.close()
        await self.emit("notice", honest_text)
        if self.ws is None:
            return False
        has_approval = bool(getattr(self.tool_context, "pending_approval", None))
        if has_approval:
            relay_instructions = (
                "你现在只负责口语播报：把接下来收到的待确认提示用自然亲切的中文口语直接念给用户听，向用户确认是否执行。"
                "严禁自行回答、严禁拒绝、严禁说不知道或让用户自己去终端操作，保持原意。"
            )
            note = (
                "请直接用当前声音向用户播报以下待确认提示（保持原意、不要拒绝、不要说不知道）：\n"
                + normalize_for_speech(honest_text)
            )
        else:
            relay_instructions = (
                "你现在只负责口语播报：把接下来收到的结果用自然简短的中文口语播报给用户听（限1句话）。"
                "严禁自行改写事实、严禁拒绝、严禁说不知道，不再调用工具。"
            )
            note = (
                "请直接用当前声音简短口语播报以下结果（限1句话、保持原意、不再调工具）：\n"
                + normalize_for_speech(honest_text)
            )
        session_patch: dict = {
            "tools": [],
            "instructions": relay_instructions,
        }
        if self._compatible_ga:
            session_patch["type"] = "realtime"
        self._last_session_config_hash = None
        await self.send("session.update", session=session_patch)
        await self.send("conversation.item.create", item={
            "type": "message", "role": "user",
            "content": [{"type": "input_text", "text": note}],
        })
        if self.active_response:
            self.ignore_responses.add(self.active_response)
            self.active_response = None
            with suppress(ConnectionClosed, OSError, RuntimeError):
                await self.send("response.cancel")
            await asyncio.sleep(0.08)
        self.tool_context.mark_sent([call["call_id"] for call in self.tool_context.calls])
        self.reply = ""
        self.response_done = False
        await self.send("response.create")
        return True

    async def finish_notice_as_text(self):
        self.pending_tools.clear()
        self.pending_audio.clear()
        self.reply = self.control_notice
        await self.audio.close()
        await self.persist("failed" if self.control_failure else "complete", audio_status="text_only")
        await self.emit("text", self.reply)
        await self.emit("done", {"reply": self.reply, "session_id": str(self.sid), "turn_id": str(self.turn_id),
            "model": self.config.rt_model, "provider": self.provider,
            "usage": self.usage.model_dump() if self.usage else None, "audio_status": "text_only",
            "elapsed_ms": int(max(0.0, monotonic() - self.started) * 1000) if getattr(self, "started", None) is not None else None,
            "first_response_ms": getattr(self, "first_audio_ms", None),
            "history_persisted": self.session.history_persisted,
            "sources": self.tool_context.sources(), "tool_calls": self.tool_context.summaries(),
            "pending_approval": getattr(self.tool_context, "pending_approval", None)})

    @staticmethod
    def _clarify_text(tool):
        return clarify_control_text(tool)

    async def server_execute_explicit(self):
        plan = self.control_plan_cache if self.control_plan_cache is not None else control_plan(self.user, self.session.messages)
        status, reply = await execute_control_plan(plan, self.tool_context, self.service.settings, self.turn_id)
        if reply:
            self.reply = reply
        return status

    async def release_output(self):
        if self.output_blocked():
            return
        if self.held_text:
            self.held_text = False
            await self.emit("text", self.reply)
        audio, self.pending_audio = self.pending_audio, []
        for pcm in audio:
            await self.audio.push(pcm)

    async def emit_pcm(self, pcm):
        if not self.output_blocked():
            await self.emit("audio", base64.b64encode(pcm).decode("ascii"))

    async def send(self, kind, *, response_turn_id: UUID | None = None, **fields):
        if self._defer_response and kind == "session.update":
            # Acknowledgments arrive in send order, including updates that do not start a response.
            self._session_update_acks.append(response_turn_id)
        await self.ws.send(json.dumps({"type": kind, "event_id": uuid4().hex, **fields}))

    def _build_session_config(self, created_session: dict | None = None) -> dict:
        cfg = self.config
        instructions = build_system_prompt(cfg, "voice", [], None)
        turn_detection: dict[str, str | bool] | None = None if self.manual else {"type": "server_vad"}
        if turn_detection is not None and self._defer_response:
            turn_detection.update({"create_response": False, "interrupt_response": True})
        if cfg.rt_provider == "bailian":
            asr_model = cfg.rt_asr_model.strip() if hasattr(cfg, "rt_asr_model") else ""
            if is_qwen_audio_realtime(cfg.rt_model):
                if not asr_model or asr_model in {"whisper-1", "qwen3-asr-flash-realtime"}:
                    asr_model = "fun-asr"
                session_config: dict = {
                    "modalities": ["text", "audio"],
                    "voice": (cfg.rt_voice or "").strip() or "longanqian_v3.1",
                    "input_audio_format": "pcm",
                    "output_audio_format": "pcm",
                    "instructions": instructions,
                    "input_audio_transcription": {"model": asr_model, "language": "zh"},
                    "turn_detection": turn_detection,
                }
                if self._uses_native_web_search():
                    session_config["enable_search"] = True
                    session_config["search_options"] = {"enable_source": True}
                return session_config
            if not asr_model or asr_model == "whisper-1":
                asr_model = "qwen3-asr-flash-realtime"
            session_config = {
                "modalities": ["text", "audio"],
                "voice": cfg.rt_voice,
                "instructions": instructions,
                "audio": {
                    "input": {"format": {"type": "pcm", "sample_rate": 16000}},
                    "output": {"format": {"type": "pcm", "sample_rate": 24000}},
                },
                "input_audio_transcription": {"model": asr_model},
                "turn_detection": turn_detection,
            }
            if cfg.rt_model == "qwen3.8-omni-flash-realtime":
                session_config["audio"]["output"]["voice"] = session_config.pop("voice")
            return session_config

        is_ga = isinstance(created_session, dict) and "audio" in created_session and "input_audio_format" not in created_session
        self._compatible_ga = is_ga
        asr_model = (getattr(cfg, "rt_asr_model", "") or "whisper-1").strip()
        if is_ga:
            input_cfg: dict = {
                "format": {"type": "audio/pcm", "rate": 24000},
                "turn_detection": turn_detection,
            }
            if asr_model:
                input_cfg["transcription"] = {"model": asr_model}
            return {
                "type": "realtime",
                "instructions": instructions,
                "audio": {
                    "input": input_cfg,
                    "output": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "voice": cfg.rt_voice,
                    },
                },
            }
        session_config = {
            "modalities": ["text", "audio"],
            "voice": cfg.rt_voice,
            "instructions": instructions,
            "input_audio_format": "pcm16",
            "output_audio_format": "pcm16",
            "turn_detection": turn_detection,
        }
        if asr_model:
            session_config["input_audio_transcription"] = {"model": asr_model}
        return session_config

    def should_rotate_ws(self) -> bool:
        if not self.continuous or self.manual:
            return False
        max_turns = int(getattr(self.config, "rt_max_continuous_turns", 0) or 0)
        max_secs = int(getattr(self.config, "rt_max_continuous_seconds", 0) or 0)
        return ((max_turns > 0 and self.turns_in_ws >= max_turns)
                or (max_secs > 0 and monotonic() - self.ws_opened_at >= max_secs))

    def _session_busy(self) -> bool:
        active = self.session.active_task
        return (self.session.lock.locked()
                or (active is not None and not active.done())
                or self.service.sessions.get(self.sid) is not self.session)

    async def open(self):
        cfg = self.config
        if cfg.rt_provider == "bailian":
            address = (f"wss://{cfg.rt_workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime"
                       if cfg.rt_workspace else "wss://dashscope.aliyuncs.com/api-ws/v1/realtime")
        else:
            address = cfg.rt_endpoint
        if not address or not cfg.rt_api_key.get_secret_value():
            msg = ("请在 API 接入 → 语音对话填写业务空间 ID 和 API Key。"
                   if cfg.rt_provider == "bailian" else "请在 API 接入 → 实时接口填写 WSS 地址和 API Key。")
            raise ProviderError(422, "realtime_config", msg)
        if "model=" in address:
            endpoint = address
        else:
            sep = "&" if "?" in address else "?"
            endpoint = address + sep + urlencode({"model": cfg.rt_model})
        if self._session_busy():
            raise ProviderError(409,"session_busy","该会话正在使用中。")
        try:
            for attempt in range(2):
                try:
                    async with asyncio.timeout(15):
                        self.ws = await DirectConnect(
                            endpoint,
                            additional_headers={"Authorization": "Bearer " + cfg.rt_api_key.get_secret_value()},
                            proxy=None, close_timeout=2, max_size=4 * 1024 * 1024,
                        )
                        created = json.loads(await self.ws.recv())
                        if created.get("type") != "session.created":
                            raise ValueError()
                        session_config = self._build_session_config(created.get("session"))
                        if self._defer_response:
                            session_config["tools"] = []
                        elif self.tool_context.allowed and self.tool_context.registry is not None:
                            session_config["tools"] = self._realtime_tool_definitions(nested=cfg.rt_provider == "bailian")
                            session_config["instructions"] = self.tool_instructions()
                        await self.send("session.update", session=session_config)
                        if json.loads(await self.ws.recv()).get("type") != "session.updated":
                            raise ValueError()
                        self._last_session_config_hash = self._session_config_hash(
                            session_config.get("instructions") or "",
                            session_config.get("tools") or [],
                        )
                        if self._defer_response:
                            self._session_update_acks.popleft()
                    break
                except (ConnectionClosed, TimeoutError, OSError):
                    if self.ws is not None:
                        with suppress(ConnectionClosed, TimeoutError, OSError):
                            await self.ws.close()
                        self.ws = None
                    self._session_update_acks.clear()
                    if attempt:
                        raise
                    await asyncio.sleep(0.4)
            self.ws_opened_at = monotonic()
            async with asyncio.timeout(15):
                self.service.rebuild_context(self.session, cfg.history_turns)
                assistant_content_type = (
                    "output_text"
                    if cfg.rt_provider == "bailian" and is_qwen_audio_realtime(cfg.rt_model)
                    else "text"
                )
                for message in self.session.messages:
                    role = message["role"]
                    await self.send("conversation.item.create", item={"type":"message","role":role,
                        "content":[{"type":"input_text" if role=="user" else assistant_content_type,"text":message["content"]}]})
        except Exception:
            await self.close()
            error_msg = ("百炼连接失败，请检查北京业务空间、密钥、模型和音色。"
                         if cfg.rt_provider == "bailian"
                         else "实时语音连接失败，请检查接口地址、密钥、模型和音色。")
            raise ProviderError(502, "realtime_connect", error_msg) from None
        if self._session_busy():
            await self.close()
            raise ProviderError(409,"session_busy","该会话正在使用中。")
        self.reader = asyncio.create_task(self.receive())
        self.session.active_task = self.reader
        self.session.active_turn_id = self.turn_id
        await self.emit("ready", {"session_id":str(self.sid),"turn_id":str(self.turn_id)})

    async def append(self, pcm):
        if self.ws and not self.input_closed and self.reader is not None and not self.reader.done():
            self.audio_sent = True
            payload = pcm if self.config.rt_provider == "bailian" else resample_pcm16_mono(pcm, 16000, 24000)
            await self.send("input_audio_buffer.append", audio=base64.b64encode(payload).decode())

    async def finish(self):
        if self.input_closed or not self.audio_sent or (self.reader is not None and self.reader.done()):
            return
        self.input_closed = True
        if self.manual:
            await self.send("input_audio_buffer.commit")
            await self.send("response.create")
        else:
            silence_bytes = 32000 if self.config.rt_provider == "bailian" else 48000
            await self.send("input_audio_buffer.append", audio=base64.b64encode(bytes(silence_bytes)).decode())

    async def _try_pure_control_fastpath(self) -> bool:
        pure_plan = is_pure_control_command(self.user, self.session.messages)
        if not pure_plan:
            return False
        allowed_tools = getattr(self.tool_context, "allowed", None) or set()
        needed_tools = {action["tool"] for action in pure_plan}
        if any(action["tool"] == "set_device_volume" and action["kind"] == "relative" for action in pure_plan):
            needed_tools.add("get_device_status")
        if not (needed_tools <= allowed_tools):
            return False
        if self.active_response:
            self.ignore_responses.add(self.active_response)
            self.active_response = None
            with suppress(ConnectionClosed, OSError, RuntimeError, AttributeError):
                await self.send("response.cancel")
        self.pending_tools.clear()
        self.pending_audio.clear()
        self.reply = ""
        self._response_text = ""
        self.held_text = False
        await self.audio.close()
        await self.emit("interrupt", {})
        await self.emit("user", self.user)
        status = await self.server_execute_explicit()
        self.tool_context.mark_sent([call["call_id"] for call in self.tool_context.calls])
        if self.source == "device_voice":
            await self.emit("activity", {"state": "success" if status == "ok" else "error", "turn_id": str(self.turn_id)})
        if status == "fail":
            err = self.tool_context.control_error(self.required_controls, self.reply)
            self.control_failure = err.code if err else "control_failed"
        self.control_notice = self.reply
        await self.emit("notice", self.control_notice)
        await self.finish_notice_as_text()
        return True

    async def _begin_new_turn(
        self,
        *,
        item_id: str | None = None,
        emit_next: bool = True,
        refresh: bool = True,
    ) -> None:
        self._awaiting_session_update_turn_id = None
        self._voice_tool_selection = None
        self._delegating_desktop = False
        self._delegated_cancelled_response = False
        self._delegation_goal = ""
        self._suppress_late_response = False
        self.pending_tools.clear()
        if self.active_response:
            self.ignore_responses.add(self.active_response)
        await self.persist("interrupted")
        self.turn_id = uuid4()
        self.tool_context = self.service.tool_context(self.sid, self.turn_id, self.source)
        self.required_controls.clear()
        self.pending_audio.clear()
        self.held_text = False
        self.control_failure = None
        self.control_plan_cache = None
        self.control_continuation = False
        self.control_notice = ""
        self.tool_rounds = 0
        self.model_results = []
        self.usage = None
        if refresh and not self._defer_response:
            await self.refresh_tools()
        self.started = monotonic()
        self.first_audio_ms = None
        self.session.active_turn_id = self.turn_id
        self.previous_item = self.item
        if item_id is not None:
            self.item = item_id
        self.reply = self.user = ""
        self.transcription_done = False
        self.transcription_ready.clear()
        self._response_text = ""
        self._transcript_seq = 0
        self.saved = self.response_done = False
        self.active_response = None
        if emit_next:
            await self.emit("next", {"session_id": str(self.sid), "turn_id": str(self.turn_id)})

    async def _handle_speech_started(self, event: dict) -> bool:
        if getattr(self, "_delegating_desktop", False) and self.tool_task is not None and not self.tool_task.done():
            # Keep desktop task running across raw VAD triggers; explicit abort/end cancels on transcript completion.
            return False
        self._awaiting_session_update_turn_id = None
        self._voice_tool_selection = None
        self._suppress_late_response = False
        if self.begun and self.continuous:
            await self.audio.close()
            self._delegating_desktop = False
            if self.tool_task:
                self.tool_task.cancel()
                await asyncio.gather(self.tool_task, return_exceptions=True)
                self.tool_task = None
                desktop = getattr(getattr(self, "service", None), "desktop", None)
                if desktop is not None and hasattr(desktop, "abort_all"):
                    await desktop.abort_all()
            await self._begin_new_turn()
        elif not self.begun:
            self.saved = False
        self.item = event.get("item_id")
        self.begun = True
        return True

    async def _handle_transcript_completed(self, event: dict) -> str:
        transcript = event.get("transcript", "")

        if _is_end_intent(transcript):
            self.user = transcript
            self.transcription_done = True
            self.transcription_ready.set()
            await self._abort_running_tasks()
            if self.active_response:
                self.ignore_responses.add(self.active_response)
                with suppress(ConnectionClosed, OSError, RuntimeError):
                    await self.send("response.cancel")
            self.pending_tools.clear()
            self.pending_audio.clear()
            self.reply = ""
            self.saved = True
            await self.audio.close()
            with suppress(ConnectionClosed, OSError, RuntimeError):
                await self.send("session.update", session={"turn_detection": None})
            await self.emit("notice", "好的，我先休息了")
            await self.emit("idle", {"reason": "end_intent"})
            return "return"

        if _is_abort_task_intent(transcript):
            self.user = transcript
            self.transcription_done = True
            self.transcription_ready.set()
            await self._abort_running_tasks()
            if self.active_response:
                self.ignore_responses.add(self.active_response)
                self.active_response = None
                with suppress(ConnectionClosed, OSError, RuntimeError):
                    await self.send("response.cancel")
            self.pending_tools.clear()
            self.pending_audio.clear()
            self.reply = ""
            self._response_text = ""
            self.saved = True
            self._suppress_late_response = True
            await self.audio.close()
            await self.emit("interrupt", {})
            await self.emit("notice", "好的，已停止操作")
            if self.continuous:
                return "continue"
            await self.emit("idle", {"reason": "abort_task"})
            return "return"

        interrupted_delegation = False
        had_cancelled_auto_resp = False
        steer_goal = ""
        steer_summaries: list[dict] = []
        if getattr(self, "_delegating_desktop", False) and self.tool_task is not None and not self.tool_task.done():
            if len(transcript.strip()) <= 2:
                return "continue"
            interrupted_delegation = True
            had_cancelled_auto_resp = bool(getattr(self, "_delegated_cancelled_response", False))
            prev_relation = getattr(self.tool_context, "steer_relation", None)
            steer_goal = (
                self.user
                if prev_relation == "new" and self.user
                else (getattr(self, "_delegation_goal", "") or self.user)
            )
            await self._abort_running_tasks(revoke_leases=False)
            summaries_getter = getattr(self.tool_context, "summaries", None)
            if callable(summaries_getter):
                raw_summaries = summaries_getter()
                if isinstance(raw_summaries, list):
                    steer_summaries = raw_summaries
            await self._begin_new_turn(item_id=event.get("item_id"), emit_next=True, refresh=False)
        elif self.saved and self.continuous:
            await self._begin_new_turn(item_id=event.get("item_id"), emit_next=True, refresh=False)

        gateway = getattr(self.tool_context, "tool_gateway", None)
        confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
        if confirmations is not None:
            if interrupted_delegation and hasattr(confirmations, "suspend_general_lease"):
                confirmations.suspend_general_lease(self.sid)
            elif not interrupted_delegation and hasattr(confirmations, "discard_steer_lease"):
                confirmations.discard_steer_lease(self.sid)

        self.user = transcript
        if (
            not transcript.strip()
            and self.continuous
            and not self.response_done
            and not self.reply.strip()
            and not self.active_response
            and not getattr(self, "_delegating_desktop", False)
        ):
            logger.info("realtime_empty_transcript_ignored turn_id=%s", self.turn_id)
            self.begun = False
            await self.emit("activity", {"state": "listening", "turn_id": str(self.turn_id)})
            return "continue"
        self.transcription_done = True
        self.tool_context.question = self.user
        gateway_pre = getattr(self.tool_context, "tool_gateway", None)
        confirmations_pre = getattr(gateway_pre, "confirmations", None) if gateway_pre is not None else None
        prev_pending_approval = None
        sessions_pre = getattr(confirmations_pre, "_sessions", None) if confirmations_pre is not None else None
        if isinstance(sessions_pre, dict):
            st_pre = sessions_pre.get(self.sid)
            pending_pre = getattr(st_pre, "pending", None)
            if pending_pre is not None and getattr(pending_pre, "status", "") == "pending":
                prev_pending_approval = (
                    str(getattr(pending_pre, "approval_id", "") or ""),
                    str(getattr(pending_pre, "canonical_node_id", "") or ""),
                )
        self.tool_context.begin_order_turn(self.user, self.session.history)
        if prev_pending_approval is not None and confirmations_pre is not None and prev_pending_approval[0]:
            prev_aid, prev_node = prev_pending_approval
            status_fn = getattr(confirmations_pre, "approval_status", None)
            if callable(status_fn) and status_fn(prev_aid) != "pending":
                desktop_hub_clr = getattr(self.service, "desktop", None)
                if desktop_hub_clr is not None and hasattr(desktop_hub_clr, "clear_bubble"):
                    with suppress(Exception):
                        await desktop_hub_clr.clear_bubble(approval_id=prev_aid, node_id=prev_node or None)
        if interrupted_delegation and hasattr(self.tool_context, "enable_desktop_steer"):
            steer_prompt = _build_steer_planner_question(steer_goal, steer_summaries, self.user)
            self.tool_context.enable_desktop_steer(goal=steer_goal, steer_prompt=steer_prompt)
        self.control_plan_cache = control_plan(self.user, self.session.messages)
        self.required_controls = {action["tool"] for action in self.control_plan_cache}
        self.transcription_ready.set()

        if self._should_delegate_desktop_turn():
            await self._start_desktop_delegation()
            return "continue"

        if await self._try_pure_control_fastpath():
            if not self.continuous or self.input_closed:
                return "return"
            return "continue"

        if self._defer_response:
            if getattr(self.tool_context, "registry", None) is not None:
                excluded = set() if context_is_desktop_turn(self.tool_context) else set(DESKTOP_TOOL_NAMES)
                eligible = [
                    item for item in self.tool_context.definitions()
                    if item.get("function", item)["name"] not in excluded
                ]
                if len(eligible) > 5:
                    self._voice_tool_selection = TextToolSelection(self.tool_context, exclude=excluded)
            self._awaiting_session_update_turn_id = self.turn_id
            await self.refresh_tools(response_turn_id=self.turn_id)
        else:
            await self.refresh_tools()
            if (
                interrupted_delegation
                and had_cancelled_auto_resp
                and self.active_response is None
                and not self.saved
                and not self.response_done
            ):
                with suppress(ConnectionClosed, OSError, RuntimeError):
                    await self.send("response.create")
        await self.emit("user", self.user)
        await self.release_output()
        return "proceed"

    async def receive(self):
        kind = "awaiting_event"
        try:
            while True:
                try:
                    kind = "awaiting_event"
                    event = json.loads(await asyncio.wait_for(self.ws.recv(), 30 if self.saved else 150))
                except TimeoutError:
                    if self.saved:
                        await self.emit("idle", {})
                        return
                    raise
                kind = event.get("type")
                if kind == "input_audio_buffer.speech_started":
                    if not await self._handle_speech_started(event):
                        continue
                rid = event.get("response_id") or (event.get("response") or {}).get("id")
                if (rid and rid in self.ignore_responses) or (self.previous_item and event.get("item_id")==self.previous_item):
                    continue
                if (getattr(self, "_delegating_desktop", False) or getattr(self, "_suppress_late_response", False)) and kind and (kind.startswith("response.") or kind == "rate_limits.updated"):
                    await self._discard_delegated_response(kind, rid)
                    continue
                if kind == "response.created":
                    self.active_response = rid
                    self._start_response_segment()
                if kind == "error":
                    if _is_benign_upstream_error(event):
                        err_obj = event.get("error") or {}
                        logger.debug(
                            "realtime_benign_upstream_error code=%s param=%s",
                            err_obj.get("code"), err_obj.get("param"),
                        )
                        continue
                    raise self.upstream_error(event)
                if kind in {"input_audio_buffer.speech_stopped","input_audio_buffer.committed"}:
                    if not self.continuous:
                        self.input_closed = True
                    await self.emit("thinking", {})
                elif kind == "conversation.item.input_audio_transcription.completed":
                    action = await self._handle_transcript_completed(event)
                    if action == "return":
                        return
                    if action == "continue":
                        continue
                elif kind == "session.updated":
                    if self._defer_response and self._session_update_acks:
                        acknowledged_turn = self._session_update_acks.popleft()
                        if acknowledged_turn == self._awaiting_session_update_turn_id == self.turn_id:
                            self._awaiting_session_update_turn_id = None
                            if not self.saved and not self.response_done:
                                await self.send("response.create")
                elif kind == "conversation.item.input_audio_transcription.failed":
                    raise self.upstream_error(event)
                elif kind in {
                    "response.audio_transcript.delta",
                    "response.output_audio_transcript.delta",
                    "response.text.delta",
                    "response.output_text.delta",
                }:
                    self._append_transcript_delta(event.get("delta", ""))
                    if self.output_blocked():
                        self.held_text = True
                    else:
                        await self.release_output()
                        await self.emit("text", self.reply)
                elif kind in {"response.audio_transcript.done", "response.output_audio_transcript.done"}:
                    self._finalize_response_transcript(event.get("transcript") or "")
                    if self.output_blocked():
                        self.held_text = True
                elif kind in {"response.audio.delta", "response.output_audio.delta"}:
                    if getattr(self, "first_audio_ms", None) is None and getattr(self, "started", None) is not None:
                        self.first_audio_ms = int(max(0.0, monotonic() - self.started) * 1000)
                    pcm = base64.b64decode(event["delta"])
                    if self.output_blocked():
                        self.pending_audio.append(pcm)
                    else:
                        await self.audio.push(pcm)
                elif kind == "response.output_item.done" and event.get("item", {}).get("type") == "function_call":
                    item = event["item"]
                    self.pending_tools[item["call_id"]] = item
                elif kind == "response.function_call_arguments.done":
                    self.pending_tools.setdefault(event["call_id"], {}).update(event)
                elif kind == "response.done":
                    logger.info("realtime_response_done %s", json.dumps({
                        "session_id": str(self.sid), "turn_id": str(self.turn_id),
                        "response_id": rid, "status": event["response"].get("status"),
                        "status_reason": (event["response"].get("status_details") or {}).get("reason"),
                        "transcript_chars": len(self._response_text),
                        "response_segments": self._transcript_seq,
                    }, ensure_ascii=False))
                    if self.continuous and event["response"].get("status") == "cancelled":
                        continue
                    if event["response"].get("status") != "completed":
                        raise self.upstream_error(event)
                    for item in event["response"].get("output", []):
                        if item.get("type") == "function_call":
                            self.pending_tools[item["call_id"]] = item
                    usage = event["response"].get("usage") or {}
                    counts = TokenUsage.from_provider(usage) if usage else None
                    result = Completion(self.reply or None, counts, "tool_calls" if self.pending_tools else "stop")
                    self.model_results.append(result)
                    self.usage = combine_usage(self.model_results)
                    cfg = self.config.model_copy(update={"model":self.config.rt_model,"provider":self.provider,"max_tokens":None})
                    self.service.record(self.session,self.sid,counts,None,True,None,monotonic()-self.started,cfg,result)
                    if self.pending_tools:
                        if self.control_continuation:
                            for call_id in self.pending_tools:
                                await self.send("conversation.item.create", item={"type": "function_call_output",
                                    "call_id": call_id, "output": json.dumps({"error": "control_continuation_no_tools",
                                    "message": "本次仅播报真实结果，未执行工具。", "executed": False}, ensure_ascii=False)})
                            await self.finish_notice_as_text()
                            if not self.continuous or self.input_closed:
                                return
                            continue
                        clarification = next((action for action in self.control_plan_cache or ()
                                              if action["kind"] == "clarify"), None)
                        if clarification:
                            honest = self._clarify_text(clarification["tool"])
                            for call_id in self.pending_tools:
                                await self.send("conversation.item.create", item={"type": "function_call_output",
                                    "call_id": call_id, "output": json.dumps({"error": "control_clarification_required",
                                    "message": honest, "executed": False}, ensure_ascii=False)})
                            self.pending_tools.clear()
                            if await self.continue_in_session(honest):
                                continue
                            await self.finish_notice_as_text()
                            if not self.continuous or self.input_closed:
                                return
                            continue
                        max_rounds, _ = turn_limits(getattr(self.tool_context, "allowed", None))
                        if self.tool_rounds >= max_rounds:
                            raise ValueError("tool_limit")
                        self.tool_rounds += 1
                        items = list(self.pending_tools.values())
                        self.pending_tools.clear()
                        self.tool_task = asyncio.create_task(self.run_tools(items, self.turn_id, self.tool_context))
                        continue
                    self.response_done = True
                if self.response_done and self.transcription_done and not self.saved:
                    error = None if self.control_continuation else self.tool_context.control_error(self.required_controls, self.reply)
                    if error:
                        status = None
                        if self.required_controls and error.code == "control_not_executed":
                            status = await self.server_execute_explicit()
                        if status == "clarify":
                            error = None
                            honest = self.reply
                        elif status == "fail":
                            honest = self.reply
                        elif status == "ok":
                            error = self.tool_context.control_error(self.required_controls, self.reply)
                            honest = error.message if error else self.reply
                        else:
                            honest = error.message
                        self.control_failure = error.code if error else None
                        if await self.continue_in_session(honest):
                            continue
                        await self.finish_notice_as_text()
                    else:
                        await self.release_output()
                        await self.audio.finish()
                        pending_approval = getattr(self.tool_context, "pending_approval", None)
                        if self.control_continuation and pending_approval and self.control_notice:
                            self.reply = self.control_notice
                        await self.persist("failed" if self.control_failure else "complete", audio_status="streamed")
                        await self.emit("done",{"reply":self.reply,"session_id":str(self.sid),"turn_id":str(self.turn_id),
                            "model":self.config.rt_model,"provider":self.provider,"usage":self.usage.model_dump() if self.usage else None,"audio_status":"streamed",
                            "elapsed_ms": int(max(0.0, monotonic() - self.started) * 1000) if getattr(self, "started", None) is not None else None,
                            "first_response_ms": getattr(self, "first_audio_ms", None),
                            "history_persisted":self.session.history_persisted,
                            "sources":self.tool_context.sources(),"tool_calls":self.tool_context.summaries(),
                            "pending_approval":pending_approval})
                        self.turns_in_ws += 1
                        if self.saved and not self.input_closed and self.should_rotate_ws():
                            self.input_closed = True
                            await self.emit("rotate_session", {"session_id": str(self.sid), "turns": self.turns_in_ws})
                            return
                    if not self.continuous or self.input_closed:
                        return
        except asyncio.CancelledError:
            logger.info("realtime_receive_cancelled event=%s turn_id=%s", kind, self.turn_id, exc_info=True)
            raise
        except Exception as error:
            idle_disconnect = (isinstance(error, (ConnectionClosed, OSError)) and self.source == "device_voice"
                               and self.continuous and self.saved and not self.input_closed)
            self.input_closed = True
            logger.exception("realtime_receive_failed event=%s error_type=%s turn_id=%s",
                             kind, type(error).__name__, self.turn_id)
            if idle_disconnect:
                await self.emit("upstream_closed", {})
            elif self.control_continuation and self.control_notice and not self.saved:
                await self.finish_notice_as_text()
            else:
                if isinstance(error, (ConnectionClosed, TimeoutError, OSError)):
                    message = "百炼实时连接中断，请重新发起对话。"
                elif "voice does not exist" in str(error).lower():
                    message = "当前选中的音色不被该实时模型支持，请在设置 → 助手中重新选择音色并保存。"
                else:
                    message = "服务端实时语音处理失败，请重新发起对话；具体原因已记录到后端日志。"
                await self.emit("error", message)
        finally:
            # Stop new appends before cleanup awaits: the device may still be streaming.
            self.input_closed = True
            if self.tool_task:
                self.tool_task.cancel()
                await asyncio.gather(self.tool_task, return_exceptions=True)
            self.pending_audio.clear()
            await self.audio.close()
            if self.session.active_task is asyncio.current_task():
                self.session.active_task = self.session.active_turn_id = None
            await self.ws.close()
            if not self.saved:
                await self.persist("interrupted")

    async def _abort_running_tasks(self, *, revoke_leases: bool = True) -> int:
        aborted = 0
        tool_task = getattr(self, "tool_task", None)
        if tool_task is not None:
            tool_task.cancel()
            await asyncio.gather(tool_task, return_exceptions=True)
            self.tool_task = None
            aborted += 1
        if getattr(self, "pending_tools", None):
            self.pending_tools.clear()
        service = getattr(self, "service", None)
        if service is not None:
            current = asyncio.current_task()
            sessions = getattr(service, "sessions", None) or {}
            cancelled_other = False
            if revoke_leases:
                for session in list(sessions.values()):
                    task = getattr(session, "active_task", None)
                    if task is not None and task is not current and not task.done() and not task.cancelling():
                        task.cancel("voice_abort")
                        cancelled_other = True
                        aborted += 1
                gateway = getattr(service, "tool_gateway", None)
                confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
                if confirmations is not None and hasattr(confirmations, "revoke_all_desktop_leases"):
                    confirmations.revoke_all_desktop_leases()
            desktop = getattr(service, "desktop", None)
            if desktop is not None and hasattr(desktop, "abort_all"):
                aborted += await desktop.abort_all()
            if cancelled_other:
                await asyncio.sleep(0)
        return aborted

    def upstream_error(self, event):
        response = event.get("response") or {}
        details = {
            "session_id": str(self.sid), "turn_id": str(self.turn_id),
            "event": event.get("type"), "event_id": event.get("event_id"),
            "request_id": event.get("request_id"), "response_id": event.get("response_id") or response.get("id"),
            "error": event.get("error"), "status": response.get("status"),
            "status_details": response.get("status_details"),
        }
        secrets = [self.config.rt_api_key.get_secret_value(),
                   self.config.api_key.get_secret_value(), self.config.tts_api_key.get_secret_value()]
        secrets.extend(getattr(self.tool_context, "secrets", ()))
        return ProviderError(502, "realtime_upstream_error",
                             json.dumps(redact_value(details, secrets), ensure_ascii=False))

    async def _discard_delegated_response(self, kind: str, rid: str | None) -> None:
        if kind == "response.created":
            if getattr(self, "_delegating_desktop", False):
                self._delegated_cancelled_response = True
            if rid:
                self.ignore_responses.add(rid)
            with suppress(ConnectionClosed, OSError, RuntimeError):
                await self.send("response.cancel")

    async def _start_desktop_delegation(self) -> None:
        if self.active_response:
            self.ignore_responses.add(self.active_response)
            self.active_response = None
            with suppress(ConnectionClosed, OSError, RuntimeError):
                await self.send("response.cancel")
        self.pending_tools.clear()
        self.pending_audio.clear()
        self.reply = ""
        self._response_text = ""
        self.held_text = False
        self.response_done = False
        await self.audio.close()
        await self.emit("interrupt", {})
        await self.emit("user", self.user)
        unavailable = desktop_unavailable_reason(getattr(self.service, "desktop", None), self.user)
        if unavailable is not None:
            err_code, offline_msg = unavailable
            self.control_failure = err_code
            if not await self.continue_in_session(offline_msg):
                await self.finish_notice_as_text()
            return
        gateway = getattr(self.tool_context, "tool_gateway", None)
        confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
        confirmed = confirmations.confirmed_action(self.sid, self.turn_id) if confirmations is not None else None
        if getattr(self.tool_context, "is_desktop_steer", False):
            steer_goal = str(getattr(self.tool_context, "steer_goal", "") or "").strip()
            combined = f"{steer_goal}；{self.user}".strip("；") if steer_goal and steer_goal != self.user else self.user
            self._delegation_goal = combined if len(combined) <= 500 else f"{steer_goal[:300]}…；{self.user}"
            planner_question = str(getattr(self.tool_context, "steer_prompt", "") or self.user)
        else:
            goal = self.user
            if confirmed and confirmed.get("tool_name") in DESKTOP_TOOL_NAMES:
                for msg in reversed(getattr(self.session, "history", ()) or ()):
                    role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", None)
                    content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "")
                    text = str(content or "").strip()
                    if role != "user" or not text:
                        continue
                    stripped = _WAKE_PREFIX_RE.sub("", text).strip()
                    if stripped and _CONFIRM_RE.match(stripped):
                        continue
                    goal = text
                    break
            self._delegation_goal = goal
            planner_question = self.user
        self._delegated_cancelled_response = False
        self._delegating_desktop = True
        self.session.desktop_active = True
        self.session.desktop_node_id = None
        self.tool_task = asyncio.create_task(
            self._run_desktop_planner_turn(planner_question, self.turn_id)
        )
        self.session.desktop_task = self.tool_task

    async def _push_tool_ack_if_ready(self, turn_id: UUID) -> None:
        if (self.turn_id == turn_id and self.config.rt_provider == "bailian"
                and getattr(self.config, "rt_ack_enabled", True)
                and not self.reply.strip() and self.first_audio_ms is None):
            ack_pcm = pick_ack_pcm(self.config.rt_voice)
            if ack_pcm:
                for offset in range(0, len(ack_pcm), 4800):
                    await self.audio.push(ack_pcm[offset:offset + 4800])
                await self.audio.finish()

    def _match_instant_desktop(self, text: str) -> InstantDesktopAction | None:
        desktop = getattr(self.service, "desktop", None)
        if desktop is None or not getattr(desktop, "active", None):
            return None
        ctx = desktop.action_context() if hasattr(desktop, "action_context") else {}
        return _INSTANT_DESKTOP_MATCHER.match(
            text,
            session_key=str(self.sid),
            os_name=str(ctx.get("os_name") or "macos"),
            active_window=ctx.get("active_window"),
        )

    def _should_delegate_desktop_turn(self) -> bool:
        allowed = getattr(self.tool_context, "allowed", None) or set()
        if not (allowed & DESKTOP_TOOL_NAMES):
            return False
        if not getattr(self.tool_context, "is_desktop_steer", False):
            instant = self._match_instant_desktop(self.user)
            if instant is not None and instant.tool_name in allowed:
                return True
        if build_desktop_planner_config(self.config) is None:
            return False
        if getattr(self.tool_context, "is_desktop_steer", False):
            return True
        gateway = getattr(self.tool_context, "tool_gateway", None)
        confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
        if confirmations is not None:
            confirmed = confirmations.confirmed_action(self.sid, self.turn_id)
            if confirmed and confirmed.get("tool_name") in DESKTOP_TOOL_NAMES:
                return True
            denied = confirmations.denied_action(self.sid, self.turn_id)
            if denied and denied.get("tool_name") in DESKTOP_TOOL_NAMES:
                return True
        return is_desktop_task_turn(self.user, self.session.history)

    async def _run_desktop_planner_turn(self, question: str, turn_id: UUID) -> None:
        planner_cfg = build_desktop_planner_config(self.config)
        instant_action: InstantDesktopAction | None = None
        if not getattr(self.tool_context, "is_desktop_steer", False):
            gateway = getattr(self.tool_context, "tool_gateway", None)
            confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
            has_preconfirmed = bool(
                confirmations is not None and confirmations.confirmed_action(self.sid, turn_id)
            )
            if not has_preconfirmed:
                candidate = self._match_instant_desktop(question)
                if candidate is not None and candidate.tool_name in (self.tool_context.allowed or set()):
                    instant_action = candidate
        if (planner_cfg is None and instant_action is None) or self.turn_id != turn_id:
            if self.turn_id == turn_id:
                self._delegating_desktop = False
            return
        turn_planner = None
        should_close_planner = True
        honest = ""
        try:
            if instant_action is not None:
                raw_out = await self.tool_context.execute(
                    instant_action.tool_name,
                    json.dumps(dict(instant_action.arguments), ensure_ascii=False),
                    f"instant-{turn_id.hex[:8]}",
                )
                if self.turn_id != turn_id:
                    return
                parsed_out = None
                with suppress(Exception):
                    parsed_out = json.loads(raw_out) if isinstance(raw_out, str) else raw_out
                if self.tool_context.pending_approval:
                    honest = "需要你确认一下才能执行这个电脑操作，同意请说确认或点卡片。"
                elif isinstance(parsed_out, dict) and parsed_out.get("error"):
                    honest = str(parsed_out.get("message") or parsed_out.get("error") or "电脑操作执行失败。")
                else:
                    honest = instant_action.reply_text
                if self.source == "device_voice":
                    activity = "clarification" if self.tool_context.pending_approval else "success"
                    await self.emit("activity", {"state": activity, "turn_id": str(turn_id)})
            elif planner_cfg is not None:
                gateway = getattr(self.tool_context, "tool_gateway", None)
                confirmations = getattr(gateway, "confirmations", None) if gateway is not None else None
                has_preconfirmed = bool(
                    confirmations is not None and confirmations.confirmed_action(self.sid, turn_id)
                )
                if not has_preconfirmed:
                    await self._push_tool_ack_if_ready(turn_id)
                    if self.turn_id != turn_id:
                        return
                if self.source == "device_voice":
                    await self.emit("activity", {"state": "searching", "turn_id": str(turn_id)})
                if (self.config.desktop_planner_base_url or "").strip():
                    from .api_requests import validate_outbound_url_async
                    await validate_outbound_url_async(
                        planner_cfg.base_url,
                        public_mode=bool(self.config.public_origin),
                        resolve_dns=bool(self.config.public_origin),
                    )
                if callable(getattr(self.service, "get_desktop_planner", None)):
                    planner_pair: Any = self.service.get_desktop_planner(planner_cfg)
                    turn_planner, should_close_planner = planner_pair
                    if (
                        not should_close_planner
                        and turn_planner is not None
                        and callable(getattr(self.service, "acquire_provider", None))
                    ):
                        self.service.acquire_provider(turn_planner)
                else:
                    planner_factory = getattr(self.service, "planner_factory", None)
                    turn_planner = (planner_factory or OpenAICompatibleProvider)(planner_cfg)
                    should_close_planner = True
                self.tool_context.direct_vision = supports_native_vision(planner_cfg.model)

                def _emit_tool_progress(ev: dict) -> None:
                    if self.turn_id != turn_id:
                        return

                    async def _send_progress() -> None:
                        with suppress(Exception):
                            await self.emit("tool", ev)

                    with suppress(RuntimeError):
                        asyncio.get_running_loop().create_task(_send_progress())

                self.tool_context.on_progress = _emit_tool_progress
                self.service.rebuild_context(self.session, planner_cfg.history_turns)
                defs = (
                    list(self.tool_context.definitions())
                    if self.tool_context.allowed and self.tool_context.registry is not None
                    else []
                )
                excluded_kb = set()
                if not re.search(r"知识库|我的资料|个人资料|上传的?文档|资料里|资料中", question, re.I):
                    excluded_kb.add("search_personal_knowledge")
                if not re.search(r"m5|atoms3|atom\s*s3|esp32|k147|gpio|引脚|接线|sdk|arduino", question, re.I):
                    excluded_kb.add("search_m5stack")
                tool_names = [item["name"] for item in defs if item["name"] not in excluded_kb]
                system_prompt = build_system_prompt(planner_cfg, "voice", tool_names)
                state_getter = (
                    getattr(self.tool_context, "turn_state_text", None)
                    or getattr(self.tool_context, "order_state_text", None)
                )
                turn_state = str(state_getter()) if callable(state_getter) else ""
                ephemeral = build_turn_ephemeral_note(turn_state or None)
                messages = [{"role": "system", "content": system_prompt}]
                messages.extend(self.session.messages)
                messages.append({"role": "user", "content": f"{question}\n\n{ephemeral}"})
                tool_conv = ToolConversation(turn_planner, self.tool_context)
                result = await tool_conv.complete(messages)
                if self.turn_id != turn_id:
                    return
                for res in tool_conv.results:
                    self.model_results.append(res)
                    self.service.record(
                        self.session, self.sid, res.usage, None, True, None,
                        max(0.0, monotonic() - self.started), planner_cfg, res,
                    )
                self.usage = combine_usage(self.model_results)
                honest = (result.reply or "").strip() or "电脑操作已处理完毕。"
                if self.source == "device_voice":
                    activity = "clarification" if self.tool_context.pending_approval else "success"
                    await self.emit("activity", {"state": activity, "turn_id": str(turn_id)})
        except asyncio.CancelledError as exc:
            if self.turn_id == turn_id and exc.args == ("desktop_mode_off",):
                cur = asyncio.current_task()
                if cur is not None and hasattr(cur, "uncancel"):
                    cur.uncancel()
                self.control_failure = "desktop_control_off"
                has_uncertain = any(
                    isinstance(c, dict) and c.get("execution_status") == "uncertain_outcome"
                    for c in getattr(self.tool_context, "calls", ())
                )
                honest = (
                    "电脑操控已关闭，部分在途操作结果未知，请先查看当前屏幕。"
                    if has_uncertain
                    else "电脑操控已关闭，当前桌面任务已停止。"
                )
                if self.source == "device_voice":
                    with suppress(Exception):
                        await self.emit("activity", {"state": "cancel", "turn_id": str(turn_id)})
            else:
                raise
        except ProviderError as error:
            if self.turn_id != turn_id:
                return
            logger.warning("realtime_desktop_planner_failed turn_id=%s code=%s", turn_id, error.code)
            self.control_failure = error.code
            if error.code == "outbound_url_blocked":
                honest = "云端桌面规划模型地址被安全策略拦截，请检查服务端模型地址与出站白名单配置。"
            else:
                honest = error.message or "电脑操控执行失败，请稍后重试。"
            if self.source == "device_voice":
                await self.emit("activity", {"state": "error", "turn_id": str(turn_id)})
        except Exception:
            if self.turn_id != turn_id:
                return
            logger.exception("realtime_desktop_planner_crashed turn_id=%s", turn_id)
            self.control_failure = "desktop_planner_error"
            honest = "电脑操控执行失败，具体原因已记录到后端日志。"
            if self.source == "device_voice":
                await self.emit("activity", {"state": "error", "turn_id": str(turn_id)})
        finally:
            if self.turn_id == turn_id:
                self._delegating_desktop = False
                self.session.desktop_active = False
                self.session.desktop_node_id = None
                if getattr(self.session, "desktop_task", None) is asyncio.current_task():
                    self.session.desktop_task = None
            if turn_planner is not None:
                if should_close_planner and hasattr(turn_planner, "close"):
                    with suppress(Exception):
                        await turn_planner.close()
                elif not should_close_planner and hasattr(self.service, "release_provider"):
                    with suppress(Exception):
                        await self.service.release_provider(turn_planner)
            if self.tool_task is asyncio.current_task():
                self.tool_task = None
        if self.turn_id != turn_id or not honest:
            return
        desktop_hub = getattr(self.service, "desktop", None)
        if desktop_hub is not None and hasattr(desktop_hub, "send_bubble"):
            pa = getattr(self.tool_context, "pending_approval", None)
            if isinstance(pa, dict) and pa.get("status") == "pending":
                with suppress(Exception):
                    await desktop_hub.send_bubble(
                        kind="confirm",
                        text=str(pa.get("summary") or "需要你确认一项电脑操作"),
                        approval_id=str(pa.get("approval_id") or ""),
                        ttl_ms=30000,
                        node_id=str(pa.get("canonical_node_id") or "") or None,
                    )
            else:
                reply_node_id = ""
                for c in reversed(getattr(self.tool_context, "calls", ()) or ()):
                    if not isinstance(c, dict):
                        continue
                    resp_obj = c.get("response")
                    if isinstance(resp_obj, dict) and resp_obj.get("node_id"):
                        reply_node_id = str(resp_obj["node_id"]).strip()
                        break
                if not reply_node_id and hasattr(desktop_hub, "active") and len(desktop_hub.active) == 1:
                    reply_node_id = next(iter(desktop_hub.active.keys()))
                if reply_node_id:
                    with suppress(Exception):
                        await desktop_hub.send_bubble(
                            kind="reply",
                            text=honest.strip()[:180],
                            ttl_ms=5500,
                            node_id=reply_node_id,
                        )
        self.control_notice = honest
        self.response_done = False
        self.reply = ""
        self._response_text = ""
        if await self.continue_in_session(honest):
            return
        await self.finish_notice_as_text()

    async def run_tools(self, items, turn_id, context):
        try:
            if self.control_continuation:
                return
            if self.required_controls or self.held_text:
                await self.audio.finish()
            if (self.tool_rounds == 1
                    and any(item.get("name") in _ACK_TRIGGER_TOOLS for item in items)
                    and not self.output_blocked()):
                await self._push_tool_ack_if_ready(turn_id)
            concurrent_readonly = (
                len(items) > 1
                and not any(item.get("name") in MUTATING_CONTROL_TOOLS for item in items)
                and all(is_readonly_tool(context, item.get("name", "")) for item in items)
            )
            if concurrent_readonly:
                if self.source == "device_voice":
                    await self.emit("activity", {"state": "searching", "turn_id": str(turn_id)})
                outputs = list(await asyncio.gather(*(
                    context.execute(item.get("name", ""), item.get("arguments", "{}"), item["call_id"])
                    for item in items
                )))
            else:
                outputs = []
                halted_reason: str | None = None
                for item in items:
                    name = item.get("name", "")
                    call_id = item["call_id"]
                    if halted_reason is not None and not is_readonly_tool(context, name):
                        skipped = {
                            "error": halted_reason,
                            "execution_status": "not_run",
                            "message": f"因前序操作触发 {halted_reason}，本步写操作未执行。",
                        }
                        if hasattr(context, "record_not_run"):
                            context.record_not_run(name, call_id, halted_reason, skipped)
                        outputs.append(skipped)
                        continue
                    if name in MUTATING_CONTROL_TOOLS:
                        await self.transcription_ready.wait()
                    if self.turn_id != turn_id:
                        return
                    if self.source == "device_voice":
                        await self.emit("activity", {"state": "searching", "turn_id": str(turn_id)})
                    out = await context.execute(name, item.get("arguments", "{}"), call_id)
                    outputs.append(out)
                    if isinstance(out, dict):
                        err_code = str(out.get("error") or "")
                        exec_status = str(out.get("execution_status") or "")
                        if err_code in {"confirmation_required", "screen_changed", "uncertain_outcome"} or exec_status == "uncertain_outcome":
                            halted_reason = err_code or "uncertain_outcome"
            if self.turn_id != turn_id:
                return
            calls_by_id = {call["call_id"]: call for call in getattr(context, "calls", ())}
            for item, output in zip(items, outputs, strict=True):
                if self.source == "device_voice":
                    call = calls_by_id.get(item["call_id"]) or (context.calls[-1] if getattr(context, "calls", None) else {})
                    if call.get("error_code") in {
                        "confirmation_required",
                        "confirmation_denied",
                    }:
                        activity = "clarification"
                    elif (call.get("status") == "ok" and (call.get("http_status") or 200) < 400
                          and not (isinstance(output, dict) and output.get("error"))
                          and (item.get("name") not in {"set_device_volume", "get_device_status"}
                               or isinstance(output, dict) and output.get("verified") is True)):
                        activity = "success"
                    else:
                        activity = "error"
                    await self.emit("activity", {"state": activity, "turn_id": str(turn_id)})
                await self.send("conversation.item.create", item={
                    "type": "function_call_output", "call_id": item["call_id"],
                    "output": function_call_output_payload(output),
                })
                context.mark_sent([item["call_id"]])
            if self.turn_id != turn_id:
                return
            await self.release_output()
            await self.refresh_tools()
            self.pending_audio.clear()
            if self.required_controls or self.held_text:
                self.reply = ""
                self.held_text = False
            await self.audio.finish()
            if self.turn_id != turn_id:
                return
            await self.send("response.create")
        except (ConnectionClosed, OSError, ValueError, RuntimeError):
            if self.reader and self.reader is not asyncio.current_task():
                self.reader.cancel()

    async def persist(self, status, audio_status=None):
        effective_reply = self.reply or self.control_notice
        if self.saved or not (self.user or effective_reply):
            return
        elapsed_ms = int(max(0.0, monotonic() - self.started) * 1000)
        first_ms = getattr(self, "first_audio_ms", None)
        resolved_audio = audio_status or ("streamed" if status == "complete" else "interrupted")
        saved = await self.service.commit_external_turn(
            session_id=self.sid,
            turn_id=self.turn_id,
            source=self.source,
            user_text=self.user,
            reply_text=effective_reply,
            provider=self.provider,
            model=self.config.rt_model,
            usage=self.usage,
            status=status,
            audio_status=resolved_audio,
            error_code=None if status == "complete" else "interrupted",
            elapsed_ms=elapsed_ms,
            first_audio_ms=first_ms,
            tool_context=self.tool_context,
            required_controls=self.required_controls,
            control_failure=self.control_failure,
            history_turns=self.config.history_turns,
            voice_mode="realtime",
            asr_provider=getattr(self.config, "rt_asr_model", None) or self.config.rt_provider,
            tts_provider=self.config.rt_provider,
        )
        if saved:
            self.saved = True

    async def close(self):
        if self.reader and self.reader is not asyncio.current_task():
            self.reader.cancel()
            await asyncio.gather(self.reader,return_exceptions=True)
        if self.ws:
            await self.ws.close()
