import asyncio
import base64
from contextlib import suppress
import logging
import json
from array import array
from collections import deque
from math import ceil
from time import monotonic
from threading import Lock

from websockets.exceptions import ConnectionClosed

from .audio_codec import DeviceCodec
from .audio_metrics import PlaybackMetrics
from .community import AudioRateController
from .config import ROOT
from .llm import ProviderError
from .realtime import RealtimeTurn
from .silence_gate import SilenceGate

logger = logging.getLogger(__name__)


# Text markers that identify a blocked control turn (see tool_dialogue.control_error).
# realtime.py emits the control message as text followed by an error with the same text;
# matching those lets the device speak a truthful line instead of going silent.
CONTROL_FAILURE_HINTS = ("不能确认", "没有执行", "未能完成请求", "未完成本次回读", "工具执行失败")
CONNECTION_ERROR_HINTS = ("实时语音中断",)

# Playback smoothing: buffer a few 60 ms Opus frames before the first send so the device
# does not start on a single frame and then starve while the provider is still producing.
# Bounded wait: a short answer or a slow first chunk flushes after PREBUFFER_MAX_SECONDS,
# it never hangs waiting for the full buffer.
PREBUFFER_FRAMES = 3
PREBUFFER_MAX_SECONDS = 0.18
PREBUFFER_LIMIT_MS = 420
FRAME_MS = 60
# Unified end-to-end uplink audio age budget (including queue + rotation handoff).
MAX_AUDIO_AGE_SECONDS = 2.0
MAX_INPUT_QUEUE_FRAMES = 33
# A send-start gap over 1.5 frames is a pacing anomaly, not proof of speaker silence.
STARVE_GAP_MS = 90
AUDIO_METRICS_LOCK = Lock()


class DeviceRealtime:
    def __init__(self,hub,conn,manual):
        self.hub,self.conn = hub,conn
        self.codec = DeviceCodec()
        self.controller = AudioRateController(frame_duration=60)
        self.speaking = False
        self.drain = None
        self.last_voice_at = None
        self.speech_stopped_at = None
        self.first_audio_at = None
        self.tts_started_at = None
        self.first_packet_at = None
        self.done_at = None
        # Diagnostics only: device firmware reports its own AEC capability in hello.
        # Recorded so the next real run can say whether server-side barge-in is even
        # possible instead of guessing.
        self.client_aec = bool(getattr(conn, "client_aec", False))
        self.frames_dropped_after_turn = 0
        # Last assistant text line seen from the provider. A control failure is emitted as
        # a text line followed by an error carrying the SAME line, which lets the device
        # tell it apart from a plain connection error without changing realtime.py.
        self._last_text = None
        # Playback smoothing / outbound diagnostics (per DeviceRealtime turn).
        self.prebuffer_frames = []
        self.prebuffer_started_at = None
        self.prebuffer_timer = None
        self.prebuffer_flush_lock = asyncio.Lock()
        self.sender_started = False
        self.last_send_at = None
        self.outbound_starvations = 0
        self.max_send_gap_ms = 0
        self.max_send_gap_at = None
        # Opening-greeting cache is retired: the first sound is the answer's first sentence.
        # Kept ack-phase measurements so a reloaded build still reports an empty ack segment.
        self.ack_last_error = None
        self.ack_cache_hits = 0
        self.ack_cache_misses = 0
        self.ack_first_packet_at = None
        self.stream_epoch = 0
        self.buffer_target_ms = 180
        self.buffer_state = None
        self.answer_started = False
        self.producer_done = False
        self.metrics_finalized = False
        self.starvation_total_ms = 0
        self.gap_phases = {"ack": 0, "answer": 0, "ack_to_answer": 0}
        self.last_packet_phase = None
        self.ack_end_at = None
        self.answer_first_packet_at = None
        self.answer_first_audio_at = None
        self.max_send_duration_ms = 0
        self.queue_exhaustions = 0
        self.playback_metrics = PlaybackMetrics()
        self._rx_diag_frames = 0
        self._rx_diag_max_rms = 0.0
        self._rx_diag_last_log = monotonic()
        self.turn = RealtimeTurn(hub.voice.service,conn.voice_session_id,"device_voice",self.emit,manual)
        self.turn.continuous = self.client_aec and not manual
        self._rotate_pending: bool = False
        self._rotating: bool = False
        self._rotate_lock = asyncio.Lock()
        self._rotate_task: asyncio.Task | None = None
        self._idle_reconnect_used: bool = False
        self._closed = False
        settings = hub.voice.service.settings
        self.silence_gate = SilenceGate(
            enabled=bool(getattr(settings, "rt_silence_gate_enabled", True)) and not manual,
            rms_threshold=float(getattr(settings, "rt_silence_gate_rms", 120.0)),
        )
        self.metrics_turn_id = str(self.turn.turn_id)
        self.metrics_session_id = str(self.turn.sid)
        self.metrics_started_at = self.hub.now()
        self.metrics_recorded = False
        self.uplink_frames = 0
        self.uplink_stalls = 0
        self.max_uplink_send_ms = 0
        self.input_queue = asyncio.Queue(maxsize=MAX_INPUT_QUEUE_FRAMES)
        self.input_task = None
        self.uplink_queue_dropped = 0
        self.uplink_stale_dropped = 0
        self.max_uplink_queue_ms = 0
        self._handoff_queue: deque[tuple[float, bytes]] = deque()
        self._rotate_done = asyncio.Event()
        self._pending_finish = False
        self._finish_queued = False

    def _get_handoff_queue(self) -> deque[tuple[float, bytes]]:
        queue = getattr(self, "_handoff_queue", None)
        if queue is None:
            queue = deque()
            self._handoff_queue = queue
        return queue

    def _get_rotate_done(self) -> asyncio.Event:
        event = getattr(self, "_rotate_done", None)
        if event is None:
            event = asyncio.Event()
            self._rotate_done = event
        return event

    def _is_frame_expired(self, captured_at: float, now: float | None = None) -> bool:
        current = monotonic() if now is None else now
        return (current - captured_at) > MAX_AUDIO_AGE_SECONDS

    def _record_stale_drop(self) -> None:
        self.conn.frames_dropped += 1
        self.uplink_queue_dropped = getattr(self, "uplink_queue_dropped", 0) + 1
        self.uplink_stale_dropped = getattr(self, "uplink_stale_dropped", 0) + 1
        if self.uplink_stale_dropped == 1 or self.uplink_stale_dropped % 16 == 0:
            logger.warning(
                "device_upstream_audio_stale_dropped turn_id=%s stale_dropped=%s max_age_s=%.1f",
                self.metrics_turn_id,
                self.uplink_stale_dropped,
                MAX_AUDIO_AGE_SECONDS,
            )

    def _prune_handoff(self, now: float | None = None) -> int:
        handoff = self._get_handoff_queue()
        if not handoff:
            return 0
        current = monotonic() if now is None else now
        dropped = 0
        while handoff and self._is_frame_expired(handoff[0][0], current):
            handoff.popleft()
            self._record_stale_drop()
            dropped += 1
        return dropped

    def _buffer_for_handoff(self, captured_at: float, packet: bytes) -> None:
        now = monotonic()
        self._prune_handoff(now)
        if self._is_frame_expired(captured_at, now):
            self._record_stale_drop()
            return
        handoff = self._get_handoff_queue()
        handoff.append((captured_at, packet))
        while len(handoff) > MAX_INPUT_QUEUE_FRAMES:
            handoff.popleft()
            self.conn.frames_dropped += 1
            self.uplink_queue_dropped = getattr(self, "uplink_queue_dropped", 0) + 1

    def clear_uplink_buffer(self) -> int:
        """Clear all queued and handoff-buffered uplink audio on cancel/interrupt."""
        cleared = 0
        queue = getattr(self, "input_queue", None)
        if queue is not None:
            while True:
                try:
                    _, item = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if item is not None:
                    cleared += 1
        handoff = getattr(self, "_handoff_queue", None)
        if handoff:
            cleared += len(handoff)
            handoff.clear()
        self._pending_finish = False
        self._finish_queued = False
        gate = getattr(self, "silence_gate", None)
        if gate is not None:
            gate.reset()
        return cleared

    def start(self):
        self.input_task = asyncio.create_task(self._receive_audio())

    def queue_audio(self, packet, *, captured_at: float | None = None):
        ts = monotonic() if captured_at is None else captured_at
        if self._closed or self.input_task is None or self.input_task.done():
            if packet is not None:
                self.frames_dropped_after_turn = getattr(self, "frames_dropped_after_turn", 0) + 1
                self.conn.frames_dropped += 1
            return
        if packet is None:
            if getattr(self, "_finish_queued", False):
                return
            if self.input_queue.full():
                _, evicted = self.input_queue.get_nowait()
                if evicted is not None:
                    self.conn.frames_dropped += 1
                    self.uplink_queue_dropped = getattr(self, "uplink_queue_dropped", 0) + 1
            self._finish_queued = True
            self.input_queue.put_nowait((ts, None))
            return
        if getattr(self, "_finish_queued", False):
            self.frames_dropped_after_turn = getattr(self, "frames_dropped_after_turn", 0) + 1
            self.conn.frames_dropped += 1
            return
        if self._is_frame_expired(ts):
            self._record_stale_drop()
            return
        if self.input_queue.full():
            self.input_queue.get_nowait()
            self.conn.frames_dropped += 1
            self.uplink_queue_dropped = getattr(self, "uplink_queue_dropped", 0) + 1
            if self.uplink_queue_dropped == 1 or self.uplink_queue_dropped % 16 == 0:
                logger.warning("device_upstream_queue_congested turn_id=%s dropped_frames=%s",
                               self.metrics_turn_id, self.uplink_queue_dropped)
        self.input_queue.put_nowait((ts, packet))

    async def _flush_handoff(self) -> bool:
        handoff = self._get_handoff_queue()
        while handoff:
            if self._closed or self._rotate_pending or self._rotating:
                return False
            if not self.accepting_audio():
                return False
            captured_at, packet = handoff.popleft()
            if self._is_frame_expired(captured_at):
                self._record_stale_drop()
                continue
            await self._send_decoded_packet(packet, captured_at=captured_at)
        return True

    async def _next_input_item(self):
        handoff = self._get_handoff_queue()
        waiting_rotation = (self._rotate_pending or self._rotating) and (
            bool(handoff) or getattr(self, "_pending_finish", False)
        )
        if not waiting_rotation:
            return await self.input_queue.get()
        rotate_event = self._get_rotate_done()
        if rotate_event.is_set() and not (self._rotate_pending or self._rotating):
            return None
        get_task = asyncio.create_task(self.input_queue.get())
        rotate_task = asyncio.create_task(rotate_event.wait())
        try:
            done, pending = await asyncio.wait(
                {get_task, rotate_task},
                timeout=0.05,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if get_task in done:
                return get_task.result()
            return None
        except BaseException:
            for task in (get_task, rotate_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(get_task, rotate_task, return_exceptions=True)
            raise

    async def _receive_audio(self):
        try:
            await self.turn.open()
            while not self._closed:
                if not (self._rotate_pending or self._rotating):
                    handoff = self._get_handoff_queue()
                    if handoff:
                        flushed = await self._flush_handoff()
                        if not flushed and not (self._rotate_pending or self._rotating):
                            return
                    if getattr(self, "_pending_finish", False) and not handoff and not (
                        self._rotate_pending or self._rotating
                    ):
                        self._pending_finish = False
                        await self.finish()
                        return
                else:
                    self._prune_handoff()

                item = await self._next_input_item()
                if item is None:
                    continue
                received_at, packet = item
                if packet is None:
                    if self._rotate_pending or self._rotating:
                        self._pending_finish = True
                        continue
                    handoff = self._get_handoff_queue()
                    if handoff and self.accepting_audio():
                        await self._flush_handoff()
                    if self._rotate_pending or self._rotating:
                        self._pending_finish = True
                        continue
                    await self.finish()
                    return
                age = monotonic() - received_at
                if age > MAX_AUDIO_AGE_SECONDS:
                    self._record_stale_drop()
                    continue
                self.max_uplink_queue_ms = max(self.max_uplink_queue_ms, round(age * 1000))
                await self.append(packet, captured_at=received_at)
                if not self.accepting_audio():
                    if self._rotate_pending or self._rotating:
                        await asyncio.sleep(0.02)
                        continue
                    return
        except Exception:
            logger.exception("device_realtime_input_failed turn_id=%s", self.metrics_turn_id)
            self.turn.input_closed = True
            await self.turn.close()
            await self.emit("error", "实时语音输入连接失败，请重新发起对话；具体原因已记录到后端日志。")

    def accepting_audio(self) -> bool:
        """True while the provider turn is still live (reader running).

        Frames after a reply finished (reader done) or with no connection would be
        appended to a dead turn and silently vanish; those are counted as dropped.
        A short window while the turn is closing (input already committed) is left to
        RealtimeTurn.append's own guard and is not labelled dropped.
        """
        turn = self.turn
        return bool(turn.ws and turn.reader is not None and not turn.reader.done())

    async def append(self, packet, *, captured_at: float | None = None):
        ts = monotonic() if captured_at is None else captured_at
        if self._rotate_pending or self._rotating:
            self._buffer_for_handoff(ts, packet)
            return
        if self._get_handoff_queue():
            await self._flush_handoff()
            if self._rotate_pending or self._rotating:
                self._buffer_for_handoff(ts, packet)
                return
        await self._send_decoded_packet(packet, captured_at=ts)

    async def _send_decoded_packet(self, packet: bytes, *, captured_at: float):
        if self._is_frame_expired(captured_at):
            self._record_stale_drop()
            return
        if not self.accepting_audio():
            # The turn reader is already gone (a reply finished, or open failed), yet the
            # device may keep streaming before the next listen start. Those frames used to
            # be appended to a dead turn and silently vanish while still counted as
            # received; count them as dropped so lost audio is visible.
            self.frames_dropped_after_turn = getattr(self, "frames_dropped_after_turn", 0) + 1
            self.conn.frames_dropped += 1
            return
        pcm = self.codec.decode(packet)
        samples = array("h")
        samples.frombytes(pcm)
        rms = (sum(sample * sample for sample in samples) / len(samples)) ** 0.5 if samples else 0.0
        self._rx_diag_frames += 1
        if rms > self._rx_diag_max_rms:
            self._rx_diag_max_rms = rms
        now = monotonic()
        if self._rx_diag_frames == 1 or now - self._rx_diag_last_log >= 1.0:
            logger.info("device_audio_rx frames=%s bytes=%s rms=%.1f max_rms=%.1f",
                        self._rx_diag_frames, len(packet), rms, self._rx_diag_max_rms)
            self._rx_diag_last_log = now
        if rms > 100:
            self.last_voice_at = now
            self.publish_metrics()
        frames_to_send = self.silence_gate.process_timed(pcm, rms, captured_at)
        turn = self.turn
        turn_id = self.metrics_turn_id
        try:
            for frame_pcm, frame_captured_at in frames_to_send:
                if (
                    self._rotate_pending
                    or self._rotating
                    or turn is not self.turn
                    or turn_id != self.metrics_turn_id
                ):
                    return
                if self._is_frame_expired(frame_captured_at):
                    self._record_stale_drop()
                    continue
                started = monotonic()
                try:
                    await turn.append(frame_pcm)
                finally:
                    if turn_id == self.metrics_turn_id:
                        elapsed_ms = (monotonic() - started) * 1000
                        self.uplink_frames += 1
                        self.max_uplink_send_ms = max(self.max_uplink_send_ms, round(elapsed_ms))
                        if elapsed_ms > FRAME_MS:
                            self.uplink_stalls += 1
                            logger.warning("device_upstream_send_slow turn_id=%s duration_ms=%s",
                                           turn_id, round(elapsed_ms))
        except ConnectionClosed:
            if turn is self.turn and not (self._rotate_pending or self._rotating):
                await self._upstream_closed()

    async def finish(self):
        try:
            await self.turn.finish()
        except ConnectionClosed:
            await self._upstream_closed()

    async def _upstream_closed(self):
        turn = self.turn
        logger.exception("device_realtime_upstream_closed turn_id=%s", turn.turn_id)
        if self._closed or self._rotate_pending or self._rotating:
            return
        if turn.continuous and turn.saved and not self.speaking and not self._idle_reconnect_used:
            self._idle_reconnect_used = True
            self._rotate_pending = True
            self._get_rotate_done().clear()
            if self.drain is not None and not self.drain.done():
                return
            if turn.reader is asyncio.current_task():
                self._schedule_rotate()
            else:
                await self._rotate_turn()
            return
        turn.input_closed = True
        await turn.close()
        await self.emit("error", "百炼实时连接已关闭，请重新发起对话。")

    def _schedule_rotate(self) -> None:
        if self._rotate_task is None or self._rotate_task.done():
            self._rotate_task = asyncio.create_task(self._rotate_turn())

    async def _rotate_turn(self) -> None:
        async with self._rotate_lock:
            if not self._rotate_pending or self._closed:
                return
            self._rotate_pending = False
            self._rotating = True
            old_turn = self.turn
            new_turn = None
            try:
                if old_turn.input_closed and old_turn.reader is not None:
                    # Let receive() release the conversation before opening its replacement.
                    await asyncio.shield(old_turn.reader)
                await old_turn.close()
                new_turn = RealtimeTurn(
                    self.hub.voice.service, self.conn.voice_session_id, "device_voice", self.emit, False,
                    config=old_turn.config,
                )
                new_turn.continuous = self.client_aec
                new_turn.saved = True  # The resumed connection starts between completed turns.
                await new_turn.open()
                if not self._closed:
                    self.turn = new_turn
                    self._reset_turn_metrics()
                    self.silence_gate.reset()
            except (ProviderError, ConnectionClosed, OSError, TimeoutError, RuntimeError):
                logger.warning("device_realtime_rotate_failed", exc_info=True)
                if not self._closed:
                    await self.emit("error", "百炼实时会话续接失败，请重新发起对话。")
            finally:
                self._rotating = False
                if new_turn is not None and self.turn is not new_turn:
                    await new_turn.close()
                self._get_rotate_done().set()

    def publish_metrics(self, force=False):
        # A turn that never heard speech and produced no audio must not overwrite the last
        # real measurement (the earlier all-null snapshot came from exactly that).
        if not force and self.first_audio_at is None and self.last_voice_at is None and self.speech_stopped_at is None:
            return

        def since(base, later):
            if base is None or later is None:
                return None
            return round((later - base) * 1000)

        def elapsed(later):
            return since(self.last_voice_at, later)

        # Two bases on purpose:
        # * from_last_voice keeps the historical "last loud frame" reference;
        # * from_speech_stopped uses the provider's speech-end event; audio/packet times
        #   are gateway observations and do not establish when the device speaker played.
        snapshot = {
            "at": self.hub.now(),
            "started_at": self.metrics_started_at,
            "session_id": self.metrics_session_id,
            "turn_id": self.metrics_turn_id,
            "aec": self.client_aec,
            "continuous": self.turn.continuous,
            "frames_dropped_after_turn": self.frames_dropped_after_turn,
            "uplink_frames": self.uplink_frames,
            "uplink_silence_dropped": self.silence_gate.dropped_frames,
            "uplink_silence_passed": self.silence_gate.passed_frames,
            "uplink_stalls": self.uplink_stalls,
            "max_uplink_send_ms": self.max_uplink_send_ms,
            "uplink_queue_dropped": self.uplink_queue_dropped,
            "uplink_stale_dropped": getattr(self, "uplink_stale_dropped", 0),
            "max_uplink_queue_ms": self.max_uplink_queue_ms,
            "reply_chars": len(self._last_text or ""),
            "outbound_starvations": self.outbound_starvations,
            "max_send_gap_ms": self.max_send_gap_ms,
            "max_send_gap_at_ms": since(self.speech_stopped_at or self.turn.started, self.max_send_gap_at),
            "starvation_total_ms": round(self.starvation_total_ms),
            "gap_phases": dict(self.gap_phases),
            "queue_exhaustions": self.queue_exhaustions,
            "max_send_duration_ms": self.max_send_duration_ms,
            "buffer_target_ms": self.buffer_target_ms,
            "next_buffer_target_ms": self.buffer_state["target_ms"] if self.buffer_state else 180,
            "ack_to_answer_gap_ms": (max(0, since(self.ack_end_at, self.answer_first_packet_at))
                                     if self.ack_end_at is not None and self.answer_first_packet_at is not None else None),
            "answer_first_audio_ms": since(self.speech_stopped_at, self.answer_first_audio_at),
            "answer_first_packet_ms": since(self.speech_stopped_at, self.answer_first_packet_at),
            "ack_first_packet_ms": since(self.speech_stopped_at, self.ack_first_packet_at),
            "ack_cache_hits": self.ack_cache_hits,
            "ack_cache_misses": self.ack_cache_misses,
            "ack_last_error": self.ack_last_error,
            "playback_complete": self.metrics_finalized,
            "prebuffer_audio_ms": len(self.prebuffer_frames) * FRAME_MS,
            "controller_queued_audio_ms": len(self.controller.queue) * FRAME_MS,
            "audio_fx": self.turn.audio.metrics.snapshot(self.speech_stopped_at or self.turn.started),
            "gateway_audio": self.playback_metrics.snapshot(
                self.speech_stopped_at or self.turn.started, len(self.codec.pending)),
            "from_last_voice": {
                "speech_stopped_ms": elapsed(self.speech_stopped_at),
                "first_audio_ms": elapsed(self.first_audio_at),
                "tts_start_ms": elapsed(self.tts_started_at),
                "first_packet_ms": elapsed(self.first_packet_at),
                "response_done_ms": elapsed(self.done_at),
            },
            "from_speech_stopped": {
                "first_audio_ms": since(self.speech_stopped_at, self.first_audio_at),
                "tts_start_ms": since(self.speech_stopped_at, self.tts_started_at),
                "first_packet_ms": since(self.speech_stopped_at, self.first_packet_at),
                "response_done_ms": since(self.speech_stopped_at, self.done_at),
            },
        }
        # Keep the newest audio-bearing measurement; a later no-audio turn cannot erase it.
        previous = self.hub.last_realtime_latency
        if (self.first_audio_at is None and isinstance(previous, dict)
                and (previous.get("from_speech_stopped") or {}).get("first_audio_ms") is not None):
            return snapshot
        self.hub.last_realtime_latency = snapshot
        return snapshot

    @staticmethod
    def _write_metrics(snapshot):
        directory = ROOT / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        with AUDIO_METRICS_LOCK, (directory / "device-audio-turns.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(snapshot, ensure_ascii=False) + "\n")

    async def _archive_metrics(self, reason):
        if self.metrics_recorded:
            return
        snapshot = self.publish_metrics(force=True)
        if snapshot is None:
            return
        self.metrics_recorded = True
        snapshot["end_reason"] = reason
        try:
            await asyncio.to_thread(self._write_metrics, snapshot)
        except OSError:
            logger.exception("device_audio_metrics_write_failed turn_id=%s", snapshot["turn_id"])
        logger.info("device_audio_turn turn_id=%s end_reason=%s sent_packets=%s max_send_gap_ms=%s",
                    snapshot["turn_id"], reason,
                    snapshot["gateway_audio"]["phases"]["answer"]["sent_packets"],
                    snapshot["max_send_gap_ms"])

    def _is_control_failure(self, data) -> bool:
        if not isinstance(data, str) or not data.strip():
            return False
        if any(hint in data for hint in CONNECTION_ERROR_HINTS):
            return False
        if data == self._last_text:
            return True
        return any(hint in data for hint in CONTROL_FAILURE_HINTS)

    async def show_text(self, text):
        """Show a truthful line on the device screen.

        Realtime mode's only valid voice is the 百炼 session's own configured voice
        (e.g. Taffy). Never synthesise the notice with the legacy MiMo TTS factory: that
        is a different provider/voice and would be an implicit mix. Spoken audio for the
        continued answer must come from the same realtime session (realtime.py继续
        response.create), arriving here as normal "audio" events. Until that lands, text
        display is the honest capability; this method stays silent on the speaker.
        """
        text = (text or "").strip()
        if not text:
            return
        with suppress(ProviderError):
            await self.conn.send({"type": "tts", "state": "sentence_start", "text": text})

    def _session_buffer(self):
        state = getattr(self.conn, "_realtime_buffer_state", None)
        if state is None or state["sid"] != self.conn.voice_session_id:
            state = {"sid": self.conn.voice_session_id, "target_ms": 180, "clean_turns": 0}
            self.conn._realtime_buffer_state = state
        self.buffer_state = state
        self.buffer_target_ms = state["target_ms"]

    def _adapt_buffer(self, gap_ms):
        if self.buffer_state is not None:
            target = min(PREBUFFER_LIMIT_MS, max(180, ceil((gap_ms + 120) / FRAME_MS) * FRAME_MS))
            self.buffer_state["target_ms"] = max(self.buffer_state["target_ms"], target)
            self.buffer_state["clean_turns"] = 0

    def _finish_metrics(self):
        if self.metrics_finalized:
            return
        self.metrics_finalized = True
        if self.buffer_state is not None and self.answer_first_packet_at is not None:
            if self.outbound_starvations:
                self.buffer_state["clean_turns"] = 0
            else:
                self.buffer_state["clean_turns"] += 1
                if self.buffer_state["clean_turns"] >= 3:
                    self.buffer_state["target_ms"] = 180
                    self.buffer_state["clean_turns"] = 0
        self.publish_metrics()

    def _cancel_prebuffer_timer(self):
        timer = self.prebuffer_timer
        if timer is asyncio.current_task():
            return
        self.prebuffer_timer = None
        if timer is not None and not timer.done():
            timer.cancel()

    def _reset_stream_state(self):
        self.playback_metrics.discard()
        self.stream_epoch += 1
        self._cancel_prebuffer_timer()
        self.prebuffer_frames.clear()
        self.prebuffer_started_at = None
        self.sender_started = False
        self.last_send_at = None
        self.last_packet_phase = None
        self.answer_started = False
        self.producer_done = False

    async def _queue_frames(self, frames, phase):
        if not frames:
            return
        self.playback_metrics.encoded(phase, frames)
        now = monotonic()
        if self.buffer_state is not None and (not self.sender_started or not self.answer_started):
            self.buffer_target_ms = self.buffer_state["target_ms"]
        exhausted = (self.sender_started and not self.controller.queue
                     and self.last_send_at is not None
                     and (now - self.last_send_at) * 1000 > STARVE_GAP_MS)
        if exhausted:
            self._adapt_buffer((now - self.last_send_at) * 1000)
            if self.buffer_state is not None:
                self.buffer_target_ms = self.buffer_state["target_ms"]
        buffering = (not self.sender_started or self.prebuffer_frames
                     or (phase == "answer" and not self.answer_started) or exhausted)
        if buffering:
            self.prebuffer_frames.extend((frame, phase) for frame in frames)
            await self._arm_prebuffer()
        else:
            for frame in frames:
                self.controller.add_audio((frame, phase))

    async def _arm_prebuffer(self):
        if not self.prebuffer_frames:
            return
        if self.prebuffer_started_at is None:
            self.prebuffer_started_at = monotonic()
        target_frames = ceil(self.buffer_target_ms / FRAME_MS)
        queued = len(self.controller.queue)
        if len(self.prebuffer_frames) + queued >= target_frames:
            await self._flush_prebuffer(force=True)
            return
        if self.prebuffer_timer is None or self.prebuffer_timer.done():
            self.prebuffer_timer = asyncio.create_task(self._prebuffer_timeout(self.stream_epoch))

    async def _prebuffer_timeout(self, epoch):
        try:
            remaining = self.buffer_target_ms / 1000 - (monotonic() - self.prebuffer_started_at)
            if remaining > 0:
                await asyncio.sleep(remaining)
            if epoch == self.stream_epoch and self.prebuffer_frames:
                await self._flush_prebuffer(force=True)
        except asyncio.CancelledError:
            return
        finally:
            if self.prebuffer_timer is asyncio.current_task():
                self.prebuffer_timer = None

    async def _send_packet(self, item):
        packet, phase = item
        now = monotonic()
        if self.last_send_at is not None:
            gap_ms = (now - self.last_send_at) * 1000
            if round(gap_ms) > self.max_send_gap_ms:
                self.max_send_gap_ms = round(gap_ms)
                self.max_send_gap_at = now
            if gap_ms > STARVE_GAP_MS:
                self.outbound_starvations += 1
                self.starvation_total_ms += max(0, gap_ms - FRAME_MS)
                location = "ack_to_answer" if self.last_packet_phase == "ack" and phase == "answer" else phase
                self.gap_phases[location] += 1
                self._adapt_buffer(gap_ms)
        self.last_send_at = now
        self.last_packet_phase = phase
        if phase == "ack":
            if self.ack_first_packet_at is None:
                self.ack_first_packet_at = now
            self.ack_end_at = now + FRAME_MS / 1000
        elif self.answer_first_packet_at is None:
            self.answer_first_packet_at = now
        if self.first_packet_at is None:
            self.first_packet_at = now
        metrics = self.playback_metrics
        started = metrics.send_start(phase)
        completed = False
        try:
            await self.conn.send_audio(packet)
            completed = True
        finally:
            metrics.send_end(phase, started, packet, completed)
        self.max_send_duration_ms = max(self.max_send_duration_ms, round((monotonic() - now) * 1000))
        if not self.controller.queue and not self.producer_done:
            self.queue_exhaustions += 1
        self.publish_metrics()

    async def _flush_prebuffer(self, force=False):
        async with self.prebuffer_flush_lock:
            await self._flush_locked(force)

    async def _flush_locked(self, force=False):
        if not self.prebuffer_frames:
            return
        if not force and len(self.prebuffer_frames) < ceil(self.buffer_target_ms / FRAME_MS):
            return
        self._cancel_prebuffer_timer()
        epoch = self.stream_epoch
        controller = self.controller
        if not self.speaking:
            self.speaking = True
            await self.conn.send({"type": "tts", "state": "start", "turn_id": self.metrics_turn_id})
            if epoch != self.stream_epoch:
                return
            if self.tts_started_at is None:
                self.tts_started_at = monotonic()
            controller.start_sending(self._send_packet)
        self.sender_started = True
        frames, self.prebuffer_frames = self.prebuffer_frames, []
        self.prebuffer_started_at = None
        for frame, phase in frames:
            controller.add_audio((frame, phase))
            if phase == "answer":
                self.answer_started = True

    async def prepare_playback(self, interrupt: bool = True):
        await self.stop_audio(interrupt=interrupt)
        self.controller = AudioRateController(frame_duration=60)

    def _reset_turn_metrics(self):
        self.first_audio_at = None
        self.first_packet_at = None
        self.tts_started_at = None
        self.done_at = None
        self.outbound_starvations = 0
        self.max_send_gap_ms = 0
        self.max_send_gap_at = None
        self.last_voice_at = None
        self.speech_stopped_at = None
        self.starvation_total_ms = 0
        self.gap_phases = {"ack": 0, "answer": 0, "ack_to_answer": 0}
        self.ack_end_at = None
        self.answer_first_packet_at = None
        self.answer_first_audio_at = None
        self.ack_first_packet_at = None
        self.ack_cache_hits = 0
        self.ack_cache_misses = 0
        self.max_send_duration_ms = 0
        self.queue_exhaustions = 0
        self.playback_metrics = PlaybackMetrics()
        self.turn.audio.metrics.reset()
        self.metrics_finalized = False
        self._last_text = None
        self.metrics_turn_id = str(self.turn.turn_id)
        self.metrics_session_id = str(self.turn.sid)
        self.metrics_started_at = self.hub.now()
        self.metrics_recorded = False
        self.frames_dropped_after_turn = 0
        self.uplink_frames = 0
        self.uplink_stalls = 0
        self.max_uplink_send_ms = 0
        self.uplink_queue_dropped = 0
        self.uplink_stale_dropped = 0
        self.max_uplink_queue_ms = 0

    async def emit(self,kind,data):
        conn = self.conn
        if kind in {"notice", "interrupt", "done", "next", "error"}:
            self.playback_metrics.mark(kind)
        if kind == "ready":
            conn.voice_session_id = self.turn.sid
        elif kind == "next":
            interrupted_playback = self.speaking
            await self.prepare_playback(interrupt=True)
            await conn.send({"type": "ui", "state": "cancel" if interrupted_playback else "listening"})
            await self._archive_metrics("interrupted" if not self.metrics_finalized else "complete")
            self._reset_turn_metrics()
        elif kind == "idle":
            reason = data.get("reason") if isinstance(data, dict) else None
            self.clear_uplink_buffer()
            if reason == "abort_task":
                await self.stop_audio(interrupt=True)
                await self._archive_metrics("abort_task")
                with suppress(Exception):
                    await conn.send({"type": "ui", "state": "listening"})
                return
            conn.voice_session_id = None
            conn.close_after_chat = True
            conn.listening = False
            is_end_intent = reason == "end_intent"
            await self.stop_audio(interrupt=is_end_intent)
            await self._archive_metrics("end_intent" if is_end_intent else "idle")
            with suppress(Exception):
                await conn.send({"type": "ui", "state": "sleep"})
            with suppress(Exception):
                await conn.send({"type": "tts", "state": "stop"})
            with suppress(Exception):
                await conn.ws.close()
        elif kind=="user":
            self.hub.last_utterance = {"at":self.hub.now(),"state":"recognized","text":data}
            await conn.send({"type":"stt","text":data})
        elif kind=="thinking":
            # First sound is the first sentence of the real answer, produced by the same
            # TTS/audio path as the rest of it. Nothing is played here.
            self._session_buffer()
            self.speech_stopped_at = monotonic()
            self.publish_metrics()
            if not self.speaking:
                await conn.send({"type": "ui", "state": "thinking"})
        elif kind == "activity":
            if data["turn_id"] == str(self.turn.turn_id) and not self.speaking:
                await conn.send({"type": "ui", "state": data["state"]})
        elif kind=="notice":
            if self.answer_first_audio_at is not None:
                await self.prepare_playback()
            await self.show_text(data)
        elif kind=="interrupt":
            self.clear_uplink_buffer()
            await self.prepare_playback()
        elif kind=="text":
            # Keep the last assistant line so a following error can be recognised as the
            # control-failure pattern (same line). Normal streaming display stays as before.
            self._last_text = data
        elif kind=="audio":
            if self.first_audio_at is None:
                self.first_audio_at = monotonic()
            if self.answer_first_audio_at is None:
                self.answer_first_audio_at = monotonic()
            pcm = base64.b64decode(data)
            self.playback_metrics.arrival("answer", len(pcm))
            chunk = list(self.codec.encode(pcm))
            await self._queue_frames(chunk, "answer")
        elif kind == "rotate_session":
            self._rotate_pending = True
            self._get_rotate_done().clear()
            if not self.speaking and (self.drain is None or self.drain.done()):
                self._schedule_rotate()
        elif kind == "upstream_closed":
            await self._upstream_closed()
        elif kind=="done":
            self._idle_reconnect_used = False
            self.done_at = monotonic()
            self.publish_metrics()
            text_only = isinstance(data, dict) and data.get("audio_status") == "text_only"
            if text_only:
                reply = data.get("reply")
                if self.answer_first_audio_at is not None:
                    await self.prepare_playback()
                if reply:
                    await self.show_text(reply)
            self.producer_done = True
            tail = list(self.codec.encode(b"", True))
            self.playback_metrics.encoded("answer", tail)
            self.prebuffer_frames.extend((frame, "answer") for frame in tail)
            if self.prebuffer_frames:
                await self._flush_prebuffer(force=True)
            else:
                self._cancel_prebuffer_timer()
            if self.speaking:
                controller = self.controller
                epoch = self.stream_epoch

                async def drain():
                    await controller.wait_finished()
                    remaining = (self.last_send_at or monotonic()) + FRAME_MS / 1000 - monotonic()
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                    if epoch == self.stream_epoch:
                        self._finish_metrics()
                        await self.stop_audio()
                        await self._archive_metrics("complete")
                        if self._rotate_pending and epoch + 1 == self.stream_epoch:
                            await self._rotate_turn()
                if self.turn.continuous:
                    self.drain = asyncio.create_task(drain())
                else:
                    await drain()
            else:
                await self._archive_metrics("text_only" if text_only else "no_audio")
                await conn.send({"type": "ui", "state": "listening"})
        elif kind=="error":
            self.clear_uplink_buffer()
            self.hub.last_error = data
            if hasattr(self.hub, "record_error"):
                self.hub.record_error(
                    "device_voice_error",
                    str(data or "设备实时语音报错"),
                    detail={"turn_id": self.metrics_turn_id, "session_id": self.metrics_session_id},
                )
            if self._is_control_failure(data):
                # Control turn blocked: realtime.py already dropped the fake-success audio.
                # Show the truthful reason on screen and reset playback resources; spoken
                # audio (if the session continues) comes from realtime.py, not local TTS.
                await self.prepare_playback()
                await self.show_text(data)
            else:
                await self.stop_audio(interrupt=True)
                await self.show_text(data)
            await self._archive_metrics("error")
            await conn.send({"type": "ui", "state": "error"})

    async def stop_audio(self, interrupt: bool = False):
        self.playback_metrics.mark("stop_audio")
        timer = self.prebuffer_timer
        self._reset_stream_state()
        speaking, self.speaking = self.speaking, False
        controller = self.controller
        sender = controller.pending_send_task
        controller.reset()
        self.codec.pending.clear()
        drain = self.drain
        if drain is not asyncio.current_task():
            self.drain = None
        tasks = [task for task in (timer, drain, sender)
                 if task is not None and task is not asyncio.current_task()]
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.publish_metrics()
        if speaking:
            payload = {"type": "tts", "state": "stop"}
            if interrupt:
                payload["interrupt"] = True
            await self.conn.send(payload)

    async def close(self):
        self._closed = True
        self.clear_uplink_buffer()
        self._get_rotate_done().set()
        if self._rotate_task is not None and not self._rotate_task.done():
            self._rotate_task.cancel()
            await asyncio.gather(self._rotate_task, return_exceptions=True)
        if self.input_task is not None:
            self.input_task.cancel()
            await asyncio.gather(self.input_task, return_exceptions=True)
        try:
            await self.turn.close()
        finally:
            try:
                await self.stop_audio(interrupt=True)
                await self._archive_metrics("closed")
            finally:
                self.codec.close()
