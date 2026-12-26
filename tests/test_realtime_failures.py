"""Event-handler regressions; no provider calls, audio hardware or server startup."""
import asyncio
import base64
from contextlib import asynccontextmanager
import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
from pydantic import SecretStr

from websockets.exceptions import ConnectionClosedOK

from backend.app import ack_cache
from backend.app.config import Settings
from backend.app.device_realtime import DeviceRealtime
from backend.app.history_store import HistoryStore
from backend.app.llm import ProviderError
from backend.app.realtime import RealtimeTurn
from backend.app.service import ChatService
from backend.app.silence_gate import SilenceGate
from backend.app.tools import PERSONAL_KB_SPEC, WEATHER_SPEC, ToolRegistry, ToolSpec


class RealtimeFailures(unittest.IsolatedAsyncioTestCase):
    def make_turn(self):
        turn = RealtimeTurn.__new__(RealtimeTurn)
        turn.turn_id = uuid4()
        turn.turns_in_ws = 0
        turn.continuous = False
        turn.manual = False
        turn.source = "device_voice"
        turn._defer_response = False
        turn.ws = SimpleNamespace(
            recv=AsyncMock(side_effect=[json.dumps({
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "今天几号",
            }), asyncio.CancelledError()]),
            close=AsyncMock(),
        )
        turn.session = SimpleNamespace(history=[], messages=[], active_task=None)
        turn.tool_context = SimpleNamespace(question="", allowed=set(), begin_order_turn=Mock())
        turn.audio = SimpleNamespace(close=AsyncMock())
        turn.emit = AsyncMock()
        turn.refresh_tools = AsyncMock()
        turn.release_output = AsyncMock()
        turn.persist = AsyncMock()
        turn.tool_task = None
        turn.pending_audio = []
        turn.ignore_responses = set()
        turn.previous_item = None
        turn.active_response = None
        turn.response_done = False
        turn.transcription_done = False
        turn.transcription_ready = asyncio.Event()
        turn.saved = False
        turn.input_closed = False
        turn.control_continuation = False
        turn.control_notice = ""
        return turn

    async def test_transcription_reaches_user_event(self):
        turn = self.make_turn()
        with self.assertLogs("backend.app.realtime", level="INFO"):
            with self.assertRaises(asyncio.CancelledError):
                await turn.receive()
        turn.emit.assert_any_await("user", "今天几号")
        turn.release_output.assert_awaited_once()
        self.assertTrue(turn.input_closed)

    async def test_empty_transcript_noise_in_continuous_mode_returns_listening(self):
        turn = self.make_turn()
        turn.continuous = True
        turn.saved = False
        turn.response_done = False
        turn.reply = ""
        turn.active_response = None
        turn._delegating_desktop = False
        turn.ws.recv.side_effect = [
            json.dumps({"type": "input_audio_buffer.speech_stopped"}),
            json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "   "}),
            asyncio.CancelledError(),
        ]
        with self.assertLogs("backend.app.realtime", level="INFO"):
            with self.assertRaises(asyncio.CancelledError):
                await turn.receive()
        turn.refresh_tools.assert_not_awaited()
        turn.emit.assert_any_await("activity", {"state": "listening", "turn_id": str(turn.turn_id)})
        emitted_kinds = [call.args[0] for call in turn.emit.await_args_list]
        self.assertNotIn("user", emitted_kinds)

    async def test_desktop_mode_off_cancels_planner_without_crashing_ws(self):
        turn = self.make_turn()
        turn.sid = uuid4()
        turn.continuous = True
        turn.config = SimpleNamespace(
            desktop_planner_base_url="",
            desktop_planner_api_key=SecretStr(""),
            desktop_planner_model="",
            voice_mode="pipeline",
            provider="tokendance",
            base_url="https://example.invalid/v1",
            api_key=SecretStr("test-key"),
            model="gpt-test",
            history_turns=6,
            rt_provider="bailian",
            rt_api_key=SecretStr(""),
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_voice="longanqian_v3.1",
            rt_ack_enabled=False,
        )
        turn.session = SimpleNamespace(
            history=[], messages=[], active_task=None,
            desktop_active=True, desktop_node_id="mac-1", desktop_task=None,
        )
        turn.service = SimpleNamespace(desktop=None, planner_factory=lambda _cfg: None, rebuild_context=Mock())
        turn.tool_context = SimpleNamespace(
            allowed={"desktop_open"},
            registry=SimpleNamespace(),
            calls=[],
            tool_gateway=None,
            is_desktop_steer=False,
            pending_approval=None,
            definitions=Mock(return_value=[]),
            execute=AsyncMock(side_effect=asyncio.CancelledError("desktop_mode_off")),
        )
        turn.continue_in_session = AsyncMock(return_value=True)
        turn.finish_notice_as_text = AsyncMock()
        turn._match_instant_desktop = Mock(return_value=SimpleNamespace(
            tool_name="desktop_open",
            arguments={"target": "Notes"},
            reply_text="已打开备忘录。",
        ))
        task = asyncio.create_task(turn._run_desktop_planner_turn("打开备忘录", turn.turn_id))
        turn.session.desktop_task = task
        await task
        self.assertFalse(turn.session.desktop_active)
        self.assertIsNone(turn.session.desktop_node_id)
        self.assertIsNone(turn.session.desktop_task)
        turn.continue_in_session.assert_awaited_once_with("电脑操控已关闭，当前桌面任务已停止。")

    def test_is_desktop_task_turn_ignores_casual_chat_after_completed_desktop(self):
        from backend.app.text_tool_selection import is_desktop_task_turn

        completed_desktop_hist = [
            {"role": "user", "content": "打开推特"},
            {"role": "assistant", "content": "好了", "tool_calls": [{"tool_name": "desktop_gui_action", "status": "ok"}]},
        ]
        # Pure casual chat after a completed desktop task must NOT route to desktop planner
        self.assertFalse(is_desktop_task_turn("2点15了，等会要准备出发了。", completed_desktop_hist))
        self.assertFalse(is_desktop_task_turn("今天天气真不错", completed_desktop_hist))
        # Explicit follow-up / correction / ASR remote app / confirmation MUST route
        self.assertTrue(is_desktop_task_turn("再帮我打开一下，悠悠园程。", completed_desktop_hist))
        self.assertTrue(is_desktop_task_turn("继续", completed_desktop_hist))
        self.assertTrue(is_desktop_task_turn("点左边第二个", completed_desktop_hist))
        # Pending approval MUST route even for short replies
        pending_hist = [
            {"role": "user", "content": "打开记事本"},
            {"role": "assistant", "content": "需要确认", "pending_approval": {"tool_name": "desktop_open", "status": "pending"}},
        ]
        self.assertTrue(is_desktop_task_turn("嗯", pending_hist))
        self.assertTrue(is_desktop_task_turn("确认", pending_hist))

    async def test_local_transcription_exception_is_logged_and_reported(self):
        turn = self.make_turn()
        turn.tool_context.begin_order_turn.side_effect = AttributeError("transcription handler failed")
        with self.assertLogs("backend.app.realtime", level="ERROR") as logs:
            await turn.receive()
        text = "\n".join(logs.output)
        self.assertIn("event=conversation.item.input_audio_transcription.completed", text)
        self.assertIn("AttributeError: transcription handler failed", text)
        self.assertIn("Traceback", text)
        kind, message = turn.emit.await_args.args
        self.assertEqual(kind, "error")
        self.assertIn("服务端实时语音处理失败", message)
        self.assertNotIn("额度", message)
        self.assertTrue(turn.input_closed)
        turn.ws.close.assert_awaited_once()

    async def test_cleanup_blocks_audio_before_closing_provider(self):
        turn = self.make_turn()
        turn.ws.recv.side_effect = ConnectionClosedOK(None, None)

        async def close():
            self.assertTrue(turn.input_closed)
            await turn.append(b"late audio")

        turn.ws.close.side_effect = close
        turn.ws.send = AsyncMock()
        with self.assertLogs("backend.app.realtime", level="ERROR"):
            await turn.receive()
        turn.ws.send.assert_not_awaited()
        self.assertIn("百炼实时连接中断", turn.emit.await_args.args[1])

    async def test_empty_transcription_finishes_answer_after_transcription_event(self):
        turn = self.make_turn()
        turn.sid = uuid4()
        turn.reply = "在呢，喊我有什么事？"
        turn.response_done = True
        turn.required_controls = set()
        turn.control_failure = None
        turn.config = SimpleNamespace(rt_model="qwen3.8-omni-flash-realtime")
        turn.provider = "百炼"
        turn.usage = None
        turn.session.history_persisted = False
        turn.tool_context.control_error = Mock(return_value=None)
        turn.tool_context.sources = Mock(return_value=[])
        turn.tool_context.summaries = Mock(return_value=[])
        turn.audio.finish = AsyncMock()
        turn.continuous = True
        turn.ws.recv.side_effect = [
            json.dumps({"type": "input_audio_buffer.speech_stopped"}),
            json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": ""}),
            asyncio.CancelledError(),
        ]

        async def persist(*args, **kwargs):
            turn.saved = True

        turn.persist.side_effect = persist
        with self.assertLogs("backend.app.realtime", level="INFO"):
            with self.assertRaises(asyncio.CancelledError):
                await turn.receive()
        turn.audio.finish.assert_awaited_once()
        turn.persist.assert_awaited_once_with("complete", audio_status="streamed")
        kinds = [call.args[0] for call in turn.emit.await_args_list]
        self.assertEqual(kinds, ["thinking", "user", "done"])
        self.assertTrue(turn.saved)

    async def test_provider_error_retains_details_without_credentials(self):
        turn = self.make_turn()
        turn.sid = uuid4()
        credential = "provider-credential-for-redaction-check"
        turn.config = SimpleNamespace(
            rt_api_key=SecretStr(credential), api_key=SecretStr(""), tts_api_key=SecretStr(""),
        )
        turn.ws.recv.side_effect = [json.dumps({
            "type": "error", "event_id": "event-volume-failure", "request_id": "request-volume-failure",
            "error": {"type": "invalid_request_error", "code": "invalid_value", "param": "session.tools",
                      "message": f"Invalid tools; credential={credential}", "Authorization": f"Bearer {credential}"},
        })]
        with self.assertLogs("backend.app.realtime", level="ERROR") as logs:
            await turn.receive()
        text = "\n".join(logs.output)
        self.assertIn("invalid_value", text)
        self.assertIn("session.tools", text)
        self.assertIn("request-volume-failure", text)
        self.assertIn("event-volume-failure", text)
        self.assertIn("Traceback", text)
        self.assertNotIn(credential, text)
        self.assertNotIn("Bearer ", text)
        turn.ws.close.assert_awaited_once()

    def make_bridge(self):
        bridge = DeviceRealtime.__new__(DeviceRealtime)
        bridge.conn = SimpleNamespace(frames_dropped=0, send=AsyncMock(), ws=SimpleNamespace(close=AsyncMock()))
        bridge._closed = False
        bridge._rotate_pending = bridge._rotating = bridge._idle_reconnect_used = False
        bridge.silence_gate = SilenceGate(enabled=False)
        bridge.turn = SimpleNamespace(
            continuous=False, saved=False,
            ws=object(), reader=SimpleNamespace(done=lambda: False),
            turn_id=uuid4(), input_closed=False,
            append=AsyncMock(side_effect=ConnectionClosedOK(None, None)),
            finish=AsyncMock(side_effect=ConnectionClosedOK(None, None)), close=AsyncMock(),
        )
        bridge.codec = SimpleNamespace(decode=lambda packet: bytes(32))
        bridge._rx_diag_frames = 0
        bridge._rx_diag_max_rms = 0.0
        bridge._rx_diag_last_log = monotonic()
        bridge.metrics_turn_id = str(bridge.turn.turn_id)
        bridge.uplink_frames = 0
        bridge.uplink_stalls = 0
        bridge.max_uplink_send_ms = 0
        bridge.input_queue = asyncio.Queue(maxsize=40)
        bridge.input_task = None
        bridge.uplink_queue_dropped = 0
        bridge.max_uplink_queue_ms = 0
        bridge._archive_metrics = AsyncMock()
        bridge.hub = SimpleNamespace(last_error=None)
        bridge.playback_metrics = SimpleNamespace(mark=Mock())
        bridge._last_text = None
        bridge.stop_audio = AsyncMock()
        bridge.show_text = AsyncMock()
        return bridge

    async def test_device_input_queues_during_provider_open_and_finishes_in_order(self):
        bridge = self.make_bridge()
        opening = asyncio.Event()

        async def open_provider():
            await opening.wait()

        bridge.turn.open = open_provider
        bridge.turn.append = AsyncMock()
        bridge.turn.finish = AsyncMock()
        bridge.codec.decode = lambda packet: packet
        first_packet, second_packet = bytes([1, 0]), bytes([2, 0])
        bridge.start()
        try:
            bridge.queue_audio(first_packet)
            bridge.queue_audio(second_packet)
            bridge.queue_audio(None)
            await asyncio.sleep(0)
            self.assertEqual(bridge.input_queue.qsize(), 3)
            bridge.turn.append.assert_not_awaited()
            opening.set()
            await asyncio.wait_for(bridge.input_task, 1)
            self.assertEqual([call.args[0] for call in bridge.turn.append.await_args_list],
                             [first_packet, second_packet])
            bridge.turn.finish.assert_awaited_once()
            self.assertEqual(bridge.conn.frames_dropped, 0)
        finally:
            bridge.input_task.cancel()
            await asyncio.gather(bridge.input_task, return_exceptions=True)

    async def test_provider_append_close_does_not_close_device(self):
        bridge = self.make_bridge()
        with self.assertLogs("backend.app.device_realtime", level="ERROR"):
            await bridge.append(b"packet")
        bridge.turn.close.assert_awaited_once()
        bridge.conn.ws.close.assert_not_awaited()
        self.assertTrue(bridge.turn.input_closed)
        bridge.stop_audio.assert_awaited_once_with(interrupt=True)
        bridge.show_text.assert_awaited_once_with(bridge.hub.last_error)

    async def test_end_intent_cancels_active_response_and_sends_device_to_sleep(self):
        turn = self.make_turn()
        bridge = self.make_bridge()
        bridge.turn = turn
        bridge.conn.listening = True
        bridge.conn.voice_session_id = uuid4()
        bridge.hub.now = monotonic
        bridge.answer_first_audio_at = None
        turn.emit.side_effect = bridge.emit
        turn.active_response = "resp_1"
        turn.pending_tools = {}
        turn.reply = "好的"
        turn.ws.send = AsyncMock()
        turn.ws.recv = AsyncMock(side_effect=[json.dumps({
            "type": "conversation.item.input_audio_transcription.completed",
            "transcript": "塔菲，退下吧。",
        })])
        await turn.receive()
        self.assertIn("resp_1", turn.ignore_responses)
        sent_types = [json.loads(call.args[0])["type"] for call in turn.ws.send.await_args_list]
        self.assertIn("response.cancel", sent_types)
        self.assertIn("session.update", sent_types)
        turn.emit.assert_any_await("idle", {"reason": "end_intent"})
        self.assertTrue(turn.saved)
        self.assertFalse(bridge.conn.listening)
        self.assertIsNone(bridge.conn.voice_session_id)
        self.assertTrue(bridge.conn.close_after_chat)
        bridge.stop_audio.assert_awaited_once_with(interrupt=True)
        self.assertEqual([item.args[0] for item in bridge.conn.send.await_args_list][-2:], [
            {"type": "ui", "state": "sleep"},
            {"type": "tts", "state": "stop"},
        ])
        bridge.conn.ws.close.assert_awaited_once()

    async def test_voice_abort_task_intent_stops_desktop_and_cross_session_tasks(self):
        from backend.app.realtime import _is_abort_task_intent

        for phrase in ("停止", "别动了", "塔菲，停止操作吧！", "stop", "别操作了", "住手"):
            self.assertTrue(_is_abort_task_intent(phrase), phrase)
        for safe_phrase in ("怎么停止服务", "帮我取消明天的日程", "停止说话是什么意思"):
            self.assertFalse(_is_abort_task_intent(safe_phrase), safe_phrase)

        turn = self.make_turn()
        turn.continuous = True
        turn.active_response = "resp_abort"
        turn.pending_tools = {"c1": {"name": "desktop_gui_action"}}
        turn.ws.send = AsyncMock()
        turn.tool_task = asyncio.create_task(asyncio.sleep(10))
        web_desktop_task = asyncio.create_task(asyncio.sleep(10))
        confirmations = SimpleNamespace(revoke_all_desktop_leases=Mock())
        desktop = SimpleNamespace(abort_all=AsyncMock(return_value=1))
        turn.service = SimpleNamespace(
            sessions={"web-1": SimpleNamespace(active_task=web_desktop_task)},
            tool_gateway=SimpleNamespace(confirmations=confirmations),
            desktop=desktop,
        )
        turn.ws.recv = AsyncMock(side_effect=[
            json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "别动了，停止操作"}),
            asyncio.CancelledError(),
        ])
        with self.assertRaises(asyncio.CancelledError):
            await turn.receive()
        self.assertTrue(web_desktop_task.cancelled() or web_desktop_task.done())
        self.assertIsNone(turn.tool_task)
        confirmations.revoke_all_desktop_leases.assert_called_once()
        desktop.abort_all.assert_awaited_once()
        turn.emit.assert_any_await("notice", "好的，已停止操作")
        for call in turn.emit.await_args_list:
            self.assertNotEqual(call.args[0], "idle")

        # "关闭" triggers both _abort_running_tasks and idle sleep
        turn2 = self.make_turn()
        turn2.continuous = False
        turn2.pending_tools = {}
        turn2.ws.send = AsyncMock()
        desktop2 = SimpleNamespace(abort_all=AsyncMock(return_value=1))
        turn2.service = SimpleNamespace(sessions={}, tool_gateway=None, desktop=desktop2)
        turn2.ws.recv = AsyncMock(side_effect=[
            json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "关闭"}),
        ])
        await turn2.receive()
        desktop2.abort_all.assert_awaited_once()
        turn2.emit.assert_any_await("idle", {"reason": "end_intent"})

    async def test_provider_finish_close_does_not_close_device(self):
        bridge = self.make_bridge()
        with self.assertLogs("backend.app.device_realtime", level="ERROR"):
            await bridge.finish()
        bridge.turn.close.assert_awaited_once()
        bridge.conn.ws.close.assert_not_awaited()
        bridge.stop_audio.assert_awaited_once_with(interrupt=True)
        bridge.show_text.assert_awaited_once_with(bridge.hub.last_error)


class _RealtimeSocket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.sent = []
        self.close = AsyncMock()
        self.feed("session.created")
        self.feed("session.updated")

    def feed(self, kind, **fields):
        self.incoming.put_nowait(json.dumps({"type": kind, **fields}))

    async def recv(self):
        event = await self.incoming.get()
        if isinstance(event, Exception):
            raise event
        return event

    async def send(self, raw):
        event = json.loads(raw)
        self.sent.append(event)
        self.outgoing.put_nowait(event)

    async def wait_for_send(self, kind):
        async with asyncio.timeout(1):
            while True:
                event = await self.outgoing.get()
                if event["type"] == kind:
                    return event

    def finish_turn(self, item_id, reply):
        self.feed("input_audio_buffer.speech_started", item_id=item_id)
        self.feed("conversation.item.input_audio_transcription.completed", item_id=item_id, transcript=f"问题 {item_id}")
        self.feed("response.text.delta", delta=reply)
        self.feed("response.done", response={"id": f"reply-{item_id}", "status": "completed"})


class RealtimeBatch2(unittest.IsolatedAsyncioTestCase):
    def make_service(self, history=None, **settings):
        cfg = Settings(_env_file=None, rt_api_key="test-key", usage_log_path=None, **settings)
        return ChatService(cfg, None, history_store=history)

    def make_bridge(self, service, manual=False):
        conn = SimpleNamespace(
            voice_session_id=None, client_aec=True, frames_dropped=0,
            send=AsyncMock(), ws=SimpleNamespace(close=AsyncMock()),
        )
        hub = SimpleNamespace(voice=SimpleNamespace(service=service), now=monotonic, last_realtime_latency=None)
        codec = SimpleNamespace(decode=lambda packet: packet, encode=Mock(return_value=[]), pending=[], close=Mock())
        with patch("backend.app.device_realtime.DeviceCodec", return_value=codec):
            bridge = DeviceRealtime(hub, conn, manual)
        bridge._write_metrics = Mock()
        return bridge

    def make_tool_turn(self, **settings):
        service = self.make_service(**settings)
        names = {"get_weather", "search_m5stack", "search_personal_knowledge", "get_device_status",
                 "search_conversation_history", "extra_non_desktop_tool", "desktop_list_nodes"}
        service.tools = ToolRegistry([
            SimpleNamespace(spec=spec) for spec in (WEATHER_SPEC, PERSONAL_KB_SPEC)
        ] + [
            SimpleNamespace(spec=ToolSpec(name, name, {"type": "object", "properties": {}}))
            for name in sorted(names - {WEATHER_SPEC.name, PERSONAL_KB_SPEC.name})
        ])
        turn = RealtimeTurn(service, None, "web_voice", AsyncMock(), False)
        return turn, names

    def test_silence_gate_preroll_hangover_reset_and_bypass(self):
        gate = SilenceGate(hangover_frames=2, preroll_frames=2)
        for packet in (b"noise 1", b"noise 2", b"noise 3"):
            self.assertEqual(gate.process(packet, 20), [])
        self.assertEqual(gate.process(b"voice", 120), [b"noise 2", b"noise 3", b"voice"])
        self.assertEqual(gate.process(b"tail 1", 20), [b"tail 1"])
        self.assertEqual(gate.process(b"tail 2", 20), [b"tail 2"])
        self.assertEqual(gate.process(b"noise 4", 20), [])
        gate.reset()
        self.assertEqual(gate.process(b"new voice", 130), [b"new voice"])
        self.assertEqual((gate.dropped_frames, gate.passed_frames), (4, 6))
        bypass = SilenceGate(enabled=False)
        self.assertEqual(bypass.process(b"quiet", 0), [b"quiet"])
        self.assertEqual((bypass.dropped_frames, bypass.passed_frames), (0, 1))

    async def test_device_silence_gate_counts_drops_and_manual_is_passthrough(self):
        service = self.make_service()
        packet = bytes(32)
        for manual in (False, True):
            with self.subTest(manual=manual):
                bridge = self.make_bridge(service, manual=manual)
                bridge.turn.ws = object()
                bridge.turn.reader = SimpleNamespace(done=lambda: False)
                bridge.turn.append = AsyncMock()
                await bridge.append(packet)
                metrics = bridge.publish_metrics(force=True)
                self.assertEqual(metrics["uplink_silence_dropped"], int(not manual))
                self.assertEqual(metrics["uplink_silence_passed"], int(manual))
                if manual:
                    bridge.turn.append.assert_awaited_once_with(packet)
                else:
                    bridge.turn.append.assert_not_awaited()

    async def test_continuous_rotation_persists_then_drains_and_recovers_idle_socket(self):
        with TemporaryDirectory() as directory:
            history = HistoryStore(Path(directory) / "history.sqlite3")
            service = self.make_service(history, rt_max_continuous_turns=2, rt_max_continuous_seconds=0)
            bridge = self.make_bridge(service)
            old_turn = bridge.turn
            old_socket, rotated_socket, recovered_socket = (_RealtimeSocket() for _ in range(3))
            initial_ready, rotate_requested, release_playback = (asyncio.Event() for _ in range(3))
            completed = []
            emit = bridge.emit

            async def observe_old_events(kind, data):
                if kind == "done":
                    completed.append(data)
                    if len(completed) == 2:
                        bridge.speaking = True
                        bridge.controller.wait_finished = AsyncMock(side_effect=release_playback.wait)
                await emit(kind, data)
                if kind == "ready":
                    initial_ready.set()
                elif kind == "rotate_session":
                    self.assertEqual(data["turns"], 2)
                    rotate_requested.set()

            old_turn.emit = observe_old_events
            connect = AsyncMock(side_effect=[old_socket, rotated_socket, recovered_socket])
            disconnect = ConnectionClosedOK(None, None)
            with patch("backend.app.realtime.DirectConnect", connect):
                bridge.start()
                try:
                    await asyncio.wait_for(initial_ready.wait(), 1)
                    old_socket.finish_turn("one", "第一轮")
                    old_socket.finish_turn("two", "第二轮")
                    await asyncio.wait_for(rotate_requested.wait(), 1)
                    await asyncio.wait_for(old_turn.reader, 1)
                    self.assertEqual(connect.await_count, 1)
                    snapshot = history.get(old_turn.sid)
                    self.assertEqual([msg.content for msg in snapshot.messages],
                                     ["问题 one", "第一轮", "问题 two", "第二轮"])
                    self.assertTrue(snapshot.history_persisted)
                    bridge.conn.send.assert_any_await({"type": "ui", "state": "listening"})
                    self.assertNotIn({"type": "tts", "state": "stop"}, [c.args[0] for c in bridge.conn.send.await_args_list])
                    bridge.queue_audio(b"\x40\x01" * 16)
                    await asyncio.sleep(0.03)
                    self.assertFalse(bridge.input_task.done())
                    release_playback.set()
                    await asyncio.wait_for(bridge.drain, 1)
                    self.assertIsNot(bridge.turn, old_turn)
                    self.assertEqual([c.args[0] for c in bridge.conn.send.await_args_list].count(
                        {"type": "tts", "state": "stop"}), 1)
                    self.assertEqual(bridge.turn.sid, old_turn.sid)
                    self.assertTrue(bridge.turn.saved)
                    self.assertEqual(bridge.metrics_turn_id, str(bridge.turn.turn_id))
                    self.assertEqual([x["item"]["content"][0]["text"] for x in rotated_socket.sent
                                      if x["type"] == "conversation.item.create"],
                                     ["问题 one", "第一轮", "问题 two", "第二轮"])
                    self.assertFalse(bridge.input_task.done())
                    bridge.queue_audio(b"\x40\x01" * 16)
                    await rotated_socket.wait_for_send("input_audio_buffer.append")
                    rotated_socket.finish_turn("three", "第三轮")
                    rotated_socket.incoming.put_nowait(disconnect)
                    await asyncio.wait_for(bridge.turn.reader, 1)
                    await asyncio.wait_for(bridge._rotate_task, 1)
                    self.assertEqual(connect.await_count, 3)
                    self.assertTrue(bridge._idle_reconnect_used)
                    self.assertEqual(bridge.turn.sid, old_turn.sid)
                    self.assertTrue(bridge.turn.saved)
                    self.assertTrue(all(call.args == connect.await_args_list[0].args
                                        and call.kwargs == connect.await_args_list[0].kwargs
                                        for call in connect.await_args_list))
                    bridge.conn.ws.close.assert_not_awaited()
                    self.assertNotIn({"type": "ui", "state": "sleep"}, [c.args[0] for c in bridge.conn.send.await_args_list])
                finally:
                    await bridge.close()

    async def test_deferred_voice_tools_wait_for_the_matching_turn_update(self):
        turn, _ = self.make_tool_turn(rt_defer_response_until_transcript=True)
        turn.continuous = True
        ws = _RealtimeSocket()
        with patch("backend.app.realtime.DirectConnect", AsyncMock(return_value=ws)):
            await turn.open()
        try:
            initial = (await ws.wait_for_send("session.update"))["session"]
            self.assertEqual(initial["turn_detection"],
                             {"type": "server_vad", "create_response": False, "interrupt_response": True})
            self.assertEqual(initial["tools"], [])
            ws.feed("input_audio_buffer.speech_started", item_id="first")
            ws.feed("conversation.item.input_audio_transcription.completed", item_id="first", transcript="明天天气")
            update = (await ws.wait_for_send("session.update"))["session"]
            self.assertEqual({tool["function"]["name"] for tool in update["tools"]},
                             {"get_weather", "_load_task_tools"})
            self.assertIn("未加载不等于没有能力", update["instructions"])
            self.assertNotIn("response.create", [msg["type"] for msg in ws.sent])
            ws.feed("session.updated")
            await ws.wait_for_send("response.create")

            for item_id, transcript in (("old", "查引脚"), ("new", "帮我查个人资料")):
                ws.feed("input_audio_buffer.speech_started", item_id=item_id)
                ws.feed("conversation.item.input_audio_transcription.completed", item_id=item_id, transcript=transcript)
                await ws.wait_for_send("session.update")
            ws.feed("session.updated")
            handled_old_ack = asyncio.Event()

            async def mark_thinking(kind, _):
                if kind == "thinking":
                    handled_old_ack.set()

            turn.emit.side_effect = mark_thinking
            ws.feed("input_audio_buffer.speech_stopped")
            await asyncio.wait_for(handled_old_ack.wait(), 1)
            self.assertEqual(sum(msg["type"] == "response.create" for msg in ws.sent), 1)
            ws.feed("session.updated")
            await ws.wait_for_send("response.create")
            self.assertEqual(sum(msg["type"] == "response.create" for msg in ws.sent), 2)
        finally:
            await turn.close()

    async def test_default_vad_still_sends_all_tools_in_handshake(self):
        turn, names = self.make_tool_turn()
        ws = _RealtimeSocket()
        with patch("backend.app.realtime.DirectConnect", AsyncMock(return_value=ws)):
            await turn.open()
        try:
            initial = (await ws.wait_for_send("session.update"))["session"]
            self.assertEqual(initial["turn_detection"], {"type": "server_vad"})
            self.assertEqual({tool["function"]["name"] for tool in initial["tools"]}, names)
        finally:
            await turn.close()

    async def test_handshake_retries_once_and_exposes_final_provider_error(self):
        service = self.make_service()
        first = _RealtimeSocket()
        first.incoming = asyncio.Queue()
        first.feed("session.created")
        first.incoming.put_nowait(OSError("handshake interrupted"))
        good = _RealtimeSocket()
        connect = AsyncMock(side_effect=[first, good])
        turn = RealtimeTurn(service, None, "device_voice", AsyncMock(), False)
        with patch("backend.app.realtime.DirectConnect", connect):
            await turn.open()
        try:
            self.assertEqual(connect.await_count, 2)
            self.assertIs(turn.ws, good)
            first.close.assert_awaited_once()
        finally:
            await turn.close()

        turn = RealtimeTurn(service, None, "device_voice", AsyncMock(), False)
        connect = AsyncMock(side_effect=OSError("unreachable"))
        with patch("backend.app.realtime.DirectConnect", connect), self.assertRaises(ProviderError) as error:
            await turn.open()
        self.assertEqual((error.exception.status, error.exception.code), (502, "realtime_connect"))
        self.assertEqual(connect.await_count, 2)


class RealtimeAcknowledgements(unittest.IsolatedAsyncioTestCase):
    async def test_ack_cache_generates_pcm_manifest_for_exact_bailian_voice(self):
        cfg = Settings(_env_file=None, rt_api_key="fixture-bailian-key", rt_model="qwen3.8-omni-flash-realtime", rt_voice="test-voice")
        socket = _RealtimeSocket()
        pcm = bytes([1, 0]) * 240
        phrases = ["我帮你看看喵。", "稍等一下喵。"]
        for _ in phrases:
            socket.feed("response.audio.delta", delta=base64.b64encode(pcm).decode())
            socket.feed("response.done", response={"status": "completed"})

        connections = []

        @asynccontextmanager
        async def connect(url, **kwargs):
            connections.append((url, kwargs))
            yield socket

        with TemporaryDirectory() as directory, patch("backend.app.realtime.DirectConnect", connect):
            cache_dir = Path(directory)
            result = await ack_cache.synthesize_ack_phrases(cfg, phrases, cache_dir=cache_dir)
            self.assertEqual(result, {"voice": "test-voice", "count": 2, "phrases": phrases})
            self.assertEqual(len(connections), 1)
            self.assertTrue(connections[0][0].startswith("wss://dashscope.aliyuncs.com/"))
            self.assertEqual(socket.sent[0]["session"]["audio"]["output"],
                             {"format": {"type": "pcm", "sample_rate": 24000}, "voice": "test-voice"})
            self.assertEqual([item["type"] for item in socket.sent], [
                "session.update", "conversation.item.create", "response.create",
                "conversation.item.create", "response.create",
            ])
            manifest = json.loads((cache_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["model"], cfg.rt_model)
            self.assertEqual([entry["text"] for entry in manifest["phrases"]], phrases)
            for entry in manifest["phrases"]:
                self.assertEqual(entry["bytes"], len(pcm))
                self.assertEqual((cache_dir / entry["file"]).read_bytes(), pcm)
            self.assertEqual(ack_cache.pick_ack_pcm("test-voice", cache_dir=cache_dir), pcm)
            self.assertIsNone(ack_cache.pick_ack_pcm("other-voice", cache_dir=cache_dir))

    async def test_tool_ack_uses_matching_cache_before_first_slow_tool(self):
        cfg = Settings(_env_file=None, rt_voice="test-voice", rt_ack_enabled=True)
        service = ChatService(cfg, None)
        turn = RealtimeTurn(service, None, "web_voice", AsyncMock(), False)
        turn.send = AsyncMock()
        turn.refresh_tools = AsyncMock()
        context = turn.tool_context
        execution_order = []

        async def push(chunk):
            execution_order.append(("audio", chunk))

        async def execute(*args):
            execution_order.append(("tool", args[0]))
            return {"result": "ok"}

        turn.audio = SimpleNamespace(push=push, finish=AsyncMock())
        context.execute = execute
        pcm = b"\x01\x00" * 2600

        with TemporaryDirectory() as directory, patch.object(ack_cache, "_CACHE_DIR", Path(directory)):
            cache_dir = Path(directory)
            items = [{"name": "web_search", "arguments": "{}", "call_id": "search"}]
            turn.tool_rounds = 1
            await turn.run_tools(items, turn.turn_id, context)
            self.assertEqual(execution_order, [("tool", "web_search")])

            ack_cache._save_cache(cache_dir, cfg.rt_voice, cfg.rt_model, ["测试首响"], [pcm])
            execution_order.clear()
            await turn.run_tools(items, turn.turn_id, context)
            self.assertEqual(execution_order, [
                ("audio", pcm[:4800]), ("audio", pcm[4800:]), ("tool", "web_search"),
            ])

            for rounds, name, options, reply in (
                (2, "web_search", {}, ""),
                (1, "get_weather", {}, ""),
                (1, "web_search", {"rt_ack_enabled": False}, ""),
                (1, "web_search", {"rt_provider": "compatible"}, ""),
                (1, "web_search", {"rt_voice": "other-voice"}, ""),
                (1, "web_search", {}, "我已经开口了"),
            ):
                with self.subTest(rounds=rounds, name=name, options=options, reply=reply):
                    execution_order.clear()
                    turn.config = cfg.model_copy(update=options)
                    turn.tool_rounds = rounds
                    turn.reply = reply
                    await turn.run_tools([{**items[0], "name": name}], turn.turn_id, context)
                    self.assertEqual(execution_order, [("tool", name)])

            for audio_ms, blocked in ((0, False), (None, True)):
                execution_order.clear()
                turn.config = cfg
                turn.reply = ""
                turn.first_audio_ms = audio_ms
                turn.output_blocked = Mock(return_value=blocked)
                await turn.run_tools(items, turn.turn_id, context)
                self.assertEqual(execution_order, [("tool", "web_search")])

    async def test_qwen_audio_realtime_session_native_search_and_voice_support(self):
        from backend.app import qwen_voices
        from backend.app.tools import ToolRegistry, ToolSpec

        self.assertTrue(qwen_voices.is_supported_target_model("qwen-audio-3.1-realtime-flash"))
        cfg = Settings(_env_file=None, rt_provider="bailian", rt_model="qwen-audio-3.1-realtime-flash",
                       rt_voice="longanqian_v3.1", rt_api_key="fixture-bailian-key")
        service = ChatService(cfg, None)
        turn = RealtimeTurn(service, None, "web_voice", AsyncMock(), False)
        registry = ToolRegistry([
            SimpleNamespace(spec=ToolSpec("get_weather", "weather", {"type": "object", "properties": {}})),
            SimpleNamespace(spec=ToolSpec("web_search", "search", {"type": "object", "properties": {}})),
            SimpleNamespace(spec=ToolSpec("search_m5stack", "m5", {"type": "object", "properties": {}})),
        ])
        turn.tool_context = SimpleNamespace(
            registry=registry, tool_gateway=None,
            allowed={"get_weather", "web_search", "search_m5stack"}, order_state_text=lambda: "",
        )
        session = turn._build_session_config()
        self.assertEqual(session["voice"], "longanqian_v3.1")
        self.assertEqual(session["input_audio_format"], "pcm")
        self.assertEqual(session["output_audio_format"], "pcm")
        self.assertEqual(session["input_audio_transcription"], {"model": "fun-asr", "language": "zh"})
        self.assertTrue(session["enable_search"])
        self.assertEqual(session["search_options"], {"enable_source": True})
        self.assertNotIn("audio", session)
        tool_names = [item["function"]["name"] for item in turn._realtime_tool_definitions(nested=True)]
        self.assertEqual(tool_names, ["search_m5stack"])

        socket = _RealtimeSocket()
        pcm = bytes([1, 0]) * 120
        socket.feed("response.audio.delta", delta=base64.b64encode(pcm).decode())
        socket.feed("response.done", response={"status": "completed"})

        @asynccontextmanager
        async def connect(url, **kwargs):
            yield socket

        with TemporaryDirectory() as directory, patch("backend.app.realtime.DirectConnect", connect):
            result = await ack_cache.synthesize_ack_phrases(cfg, ["稍等一下。"], cache_dir=Path(directory))
            self.assertEqual(result["count"], 1)
            self.assertEqual(socket.sent[0]["session"]["voice"], "longanqian_v3.1")
            self.assertEqual(socket.sent[0]["session"]["output_audio_format"], "pcm")

        requests = []

        async def fake_request(settings, payload):
            requests.append(payload)
            action = payload["input"]["action"]
            if action == "create_voice":
                return {"output": {"voice_id": "qwen-audio-3.1-realtime-flash-v1234-taffy"}}
            if action == "list_voice":
                return {"output": {"voice_list": [{"voice_id": "qwen-audio-3.1-realtime-flash-v1234-taffy"}]}}
            return {"output": {}}

        with TemporaryDirectory() as directory:
            index_path = Path(directory) / "qwen_voices.json"
            sample_path = Path(directory) / "taffy.mp3"
            sample_path.write_bytes(b"mp3-bytes")
            with (
                patch.object(qwen_voices, "INDEX", index_path),
                patch.object(qwen_voices.voices, "process_upload", return_value={"id": "tmp1", "name": "塔菲", "sample": "tmp.mp3"}),
                patch.object(qwen_voices.voices, "resolve", return_value=sample_path),
                patch.object(qwen_voices.voices, "delete"),
                patch.object(qwen_voices, "_request", side_effect=fake_request),
            ):
                created = await qwen_voices.create(cfg, b"wav-bytes", "taffy.wav", "塔菲", target_model="qwen-audio-3.1-realtime-flash")
                self.assertEqual(created["voice"], "qwen-audio-3.1-realtime-flash-v1234-taffy")
                listed = await qwen_voices.list_public(cfg, target_model="qwen-audio-3.1-realtime-flash")
                self.assertEqual(listed[0]["name"], "塔菲")
                await qwen_voices.delete(cfg, created["voice"])

        self.assertEqual(requests[0]["model"], "voice-enrollment")
        self.assertEqual(requests[0]["input"]["action"], "create_voice")
        self.assertEqual(requests[0]["input"]["target_model"], "qwen-audio-3.1-realtime-flash")
        self.assertLessEqual(len(requests[0]["input"]["prefix"]), 10)
        self.assertTrue(requests[0]["input"]["audio"].startswith("data:audio/mpeg;base64,"))
        self.assertEqual(requests[0]["input"]["language_hints"], ["zh"])
        self.assertEqual(requests[1]["input"]["action"], "list_voice")
        self.assertEqual(requests[2]["input"], {"action": "delete_voice", "voice_id": "qwen-audio-3.1-realtime-flash-v1234-taffy"})

    async def test_realtime_text_skips_loader_under_six_tools_uses_output_text_and_reports_error(self):
        from backend.app.realtime_text import RealtimeTextProvider

        cfg = Settings(
            _env_file=None,

            rt_api_key="fixture-secret-key",
        )
        registry = ToolRegistry([
            SimpleNamespace(spec=ToolSpec("get_weather", "weather", {"type": "object", "properties": {}})),
            SimpleNamespace(spec=ToolSpec("web_search", "search", {"type": "object", "properties": {}})),
            SimpleNamespace(spec=ToolSpec("search_m5stack", "m5", {"type": "object", "properties": {}})),
        ])
        ctx = SimpleNamespace(
            session_id="s1", turn_id="t1", question="今日金价", history=(),
            registry=registry, current_registry=lambda: registry, tool_gateway=None,
            allowed={"get_weather", "web_search", "search_m5stack"}, outputs=[], secrets=["fixture-secret-key"],
            order_state_text=lambda: "", mark_sent=lambda *_: None,
            definitions=lambda **kw: registry.definitions(nested=kw.get("nested", False)),
        )
        socket = _RealtimeSocket()
        socket.feed("response.output_text.delta", delta="今天黄金大约760元一克喵。")
        socket.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}})

        @asynccontextmanager
        async def connect(*args, **kwargs):
            yield socket

        provider = RealtimeTextProvider(cfg)
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "今天北京天气"},
            {"role": "assistant", "content": "今天北京晴喵。"},
            {"role": "user", "content": "今日金价"},
        ]
        chunks = []
        with patch("backend.app.realtime_text.DirectConnect", connect):
            async for item in provider.complete_stream(messages, tool_context=ctx):
                chunks.append(item)

        self.assertEqual(chunks[0], "今天黄金大约760元一克喵。")
        session_cfg = socket.sent[0]["session"]
        tool_names = [t["function"]["name"] for t in session_cfg["tools"]]
        self.assertEqual(tool_names, ["search_m5stack"])
        self.assertNotIn("_load_task_tools", tool_names)
        created_items = [x["item"] for x in socket.sent if x["type"] == "conversation.item.create"]
        self.assertEqual(created_items[1]["role"], "assistant")
        self.assertEqual(created_items[1]["content"][0]["type"], "output_text")

        err_socket = _RealtimeSocket()
        err_socket.feed("error", error={"code": "InvalidParameter", "message": "bad item with fixture-secret-key"})

        @asynccontextmanager
        async def connect_err(*args, **kwargs):
            yield err_socket

        with patch("backend.app.realtime_text.DirectConnect", connect_err), self.assertRaises(ProviderError) as err:
            async for _ in provider.complete_stream(messages, tool_context=ctx):
                pass
        self.assertIn("InvalidParameter", err.exception.message)
        self.assertNotIn("fixture-secret-key", err.exception.message)
        self.assertIn("[已隐藏]", err.exception.message)

    async def test_native_search_prompt_and_stub_nudge(self):
        from backend.app.prompt_builder import build_system_prompt
        from backend.app.realtime_text import RealtimeTextProvider

        cfg = Settings(
            _env_file=None,
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
        )
        prompt = build_system_prompt(cfg, "text", ["search_m5stack"], compact=True, native_search=True)
        self.assertIn("内置联网搜索", prompt)
        self.assertIn("问天气未说明城市时直接反问城市", prompt)
        self.assertIn("禁止只说“这就去查/稍等”就结束回复", prompt)

        registry = ToolRegistry([
            SimpleNamespace(spec=ToolSpec("get_weather", "weather", {"type": "object", "properties": {}})),
            SimpleNamespace(spec=ToolSpec("web_search", "search", {"type": "object", "properties": {}})),
        ])
        ctx = SimpleNamespace(
            session_id="s1", turn_id="t2", question="今日金价", history=(),
            registry=registry, current_registry=lambda: registry, tool_gateway=None,
            allowed={"get_weather", "web_search"}, outputs=[], secrets=[],
            order_state_text=lambda: "", mark_sent=lambda *_: None,
            definitions=lambda **kw: registry.definitions(nested=kw.get("nested", False)),
        )
        socket = _RealtimeSocket()
        socket.feed("response.output_text.delta", delta="小菲这就去查今日金价喵。")
        socket.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 100, "output_tokens": 10}})
        socket.feed("response.output_text.delta", delta="今天国内金价大约762元/克喵。")
        socket.feed("response.done", response={
            "status": "completed",
            "search_info": {"search_results": [{"title": "今日金价", "url": "https://example.com"}]},
            "usage": {"input_tokens": 120, "output_tokens": 12, "plugins": {"search": {"count": 1}}},
        })

        @asynccontextmanager
        async def connect(*args, **kwargs):
            yield socket

        provider = RealtimeTextProvider(cfg)
        chunks = []
        with patch("backend.app.realtime_text.DirectConnect", connect):
            async for item in provider.complete_stream([{"role": "user", "content": "今日金价"}], tool_context=ctx):
                chunks.append(item)

        text = "".join(c for c in chunks if isinstance(c, str))
        self.assertIn("小菲这就去查今日金价喵。", text)
        self.assertIn("今天国内金价大约762元/克喵。", text)
        self.assertEqual([x["type"] for x in socket.sent].count("response.create"), 2)
        self.assertEqual(chunks[-1].usage.prompt_tokens, 220)
        self.assertEqual(chunks[-1].usage.completion_tokens, 22)

    async def test_realtime_voice_delegates_desktop_turn_and_voice_confirm_grants_lease(self):
        from backend.app.desktop import DesktopHub
        from backend.app.desktop_tools import build_desktop_tools
        from backend.app.llm import Completion
        from backend.app.realtime import RealtimeTurn
        from backend.app.schemas import TokenUsage
        from backend.app.service import ChatService

        planner_calls = []
        opened_targets = []
        clicked_actions = []

        class _PlannerProvider:
            def __init__(self, cfg):
                self.cfg = cfg

            async def complete_stream(self, messages, tools=None):
                planner_calls.append({"model": self.cfg.model, "tool_names": [t.get("function", t)["name"] for t in (tools or [])]})
                # Turn 1 step 1 -> requests desktop_open -> confirmation_required short-circuits asking user.
                if len(planner_calls) == 1:
                    yield Completion(None, TokenUsage(prompt_tokens=20, completion_tokens=5, total_tokens=25), "tool_calls", tool_calls=[
                        {"id": "c1", "function": {"name": "desktop_open", "arguments": json.dumps({"target": "Google Chrome", "kind": "app"})}},
                    ])
                    return
                # Turn 2 after voice confirmation -> desktop_open already executed server-side -> planner proceeds to click!
                if len(planner_calls) == 2:
                    yield Completion(None, TokenUsage(prompt_tokens=35, completion_tokens=6, total_tokens=41), "tool_calls", tool_calls=[
                        {"id": "c3", "function": {"name": "desktop_gui_action", "arguments": json.dumps({"action": "click", "x": 100, "y": 200, "observation_id": "obs_rt_chrome_1"})}},
                    ])
                    return
                done_msg = "已经帮你打开谷歌浏览器并点击完毕啦！"
                yield done_msg
                yield Completion(done_msg, TokenUsage(prompt_tokens=40, completion_tokens=8, total_tokens=48), "stop")

            async def close(self):
                return None

        import tempfile
        from pathlib import Path

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        hub = DesktopHub(path=Path(tmp_dir.name) / "desktop_nodes.json")

        lease_active_at_gui_action = []

        async def fake_rpc(method, params=None, **kwargs):
            if method == "open":
                opened_targets.append(params)
                return {
                    "ok": True,
                    "opened": params,
                    "after_screenshot": {
                        "observation_id": "obs_rt_chrome_1",
                        "image_base64": "",
                        "mime_type": "image/jpeg",
                        "image_width": 1280,
                        "image_height": 720,
                        "screen_width": 1920,
                        "screen_height": 1080,
                        "ui_elements": [],
                    },
                }
            if method == "gui_action":
                lease_active_at_gui_action.append(service.tool_gateway.confirmations.has_desktop_lease(sid))
                clicked_actions.append(params)
                return {"ok": True, "action": params}
            return {"ok": True}

        from backend.app.desktop import DesktopNodeConnection

        class _VoiceDummyWS:
            async def send_json(self, _data):
                return None

            async def close(self, code=1000):
                return None

        fake_conn = DesktopNodeConnection(
            ws=_VoiceDummyWS(), hub=hub, node_id="win-1", name="win-1", os_name="windows",  # type: ignore[arg-type]
            screen={"width": 1920, "height": 1080}, control_mode="confirm",
        )
        fake_conn.rpc = fake_rpc  # type: ignore[method-assign]
        hub.active["win-1"] = fake_conn
        hub.default_node_id = "win-1"
        hub.list_nodes = lambda: [{"node_id": "win-1", "display_name": "win-1", "platform": "windows", "online": True, "screen": {"width": 1920, "height": 1080}}]
        hub.resolve_node = lambda node_id=None: fake_conn

        cfg = Settings(
            _env_file=None,
            voice_mode="realtime",
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            desktop_planner_model="qwen3.8-max-0902",
            desktop_control_enabled=True,
            history_db_path=None,
            usage_log_path=None,
        )
        service = ChatService(cfg, None, planner_factory=_PlannerProvider)
        service.desktop = hub
        service.tools = ToolRegistry(build_desktop_tools(hub))

        sid = service.new_session()
        events = []

        async def emit(kind, data):
            events.append((kind, data))

        socket = _RealtimeSocket()
        # Drain initial session.created / session.updated added by _RealtimeSocket.__init__.
        await socket.recv()
        await socket.recv()
        turn = RealtimeTurn(service, sid, "device_voice", emit, manual=False, config=cfg)
        turn.continuous = True
        turn.ws = socket
        turn.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())

        receiver = asyncio.create_task(turn.receive())
        # Turn 1: user asks to open Chrome -> upstream starts an eager empty promise ("resp-eager") before transcription completes.
        socket.feed("input_audio_buffer.speech_started", item_id="item-1")
        socket.feed("response.created", response={"id": "resp-eager"})
        socket.feed("response.output_audio_transcript.delta", response_id="resp-eager", delta="好嘞这就")
        socket.feed("conversation.item.input_audio_transcription.completed", transcript="帮我打开谷歌浏览器，然后搜索百度")
        await socket.wait_for_send("response.cancel")
        # Upstream emits late done from cancelled eager promise (must be ignored)
        socket.feed("response.done", response_id="resp-eager", response={"id": "resp-eager", "status": "cancelled"})
        # Wait for planner -> continue_in_session sends response.create to speak confirmation question.
        await socket.wait_for_send("response.create")
        socket.feed("response.created", response={"id": "resp-confirm-ask"})
        socket.feed("response.output_audio_transcript.delta", response_id="resp-confirm-ask", delta="塔菲准备打开谷歌浏览器，确认可以执行吗？")
        socket.feed("response.done", response_id="resp-confirm-ask", response={"id": "resp-confirm-ask", "status": "completed", "usage": {"input_tokens": 50, "output_tokens": 10}})
        # Turn 2: continuous speech -> user speaks "确认执行"
        socket.feed("input_audio_buffer.speech_started", item_id="item-2")
        socket.feed("conversation.item.input_audio_transcription.completed", transcript="确认执行")
        await socket.wait_for_send("response.create")
        socket.feed("response.created", response={"id": "resp-final"})
        socket.feed("response.output_audio_transcript.delta", response_id="resp-final", delta="已经帮你打开谷歌浏览器并点击完毕啦！")
        socket.feed("response.done", response_id="resp-final", response={"id": "resp-final", "status": "completed", "usage": {"input_tokens": 60, "output_tokens": 12}})
        socket.feed("input_audio_buffer.speech_started", item_id="item-3")
        socket.feed("conversation.item.input_audio_transcription.completed", transcript="退下")
        await asyncio.wait_for(receiver, timeout=3.0)

        self.assertEqual(len(planner_calls), 3)
        self.assertEqual(planner_calls[0]["model"], "qwen3.8-max-0902")
        self.assertEqual(len(opened_targets), 1)
        self.assertEqual(opened_targets[0]["target"], "Google Chrome")
        self.assertEqual(len(clicked_actions), 1)
        self.assertEqual(clicked_actions[0]["action"], "click")
        self.assertEqual(lease_active_at_gui_action, [True])
        # Saying "退下" revokes active desktop leases cleanly.
        self.assertFalse(service.tool_gateway.confirmations.has_desktop_lease(sid))
        sent_types = [item["type"] for item in socket.sent]
        self.assertIn("response.cancel", sent_types)
        notice_texts = [data for kind, data in events if kind == "notice"]
        self.assertTrue(any("确认" in text for text in notice_texts))
        self.assertTrue(any("打开谷歌浏览器" in text for text in notice_texts))
        done_replies = [data["reply"] for kind, data in events if kind == "done"]
        self.assertTrue(any("点击完毕" in r for r in done_replies))

    async def test_realtime_text_wss_pool_dedupe_eviction_reconnect_and_close(self):
        from backend.app.realtime_text import RealtimeTextProvider

        cfg = Settings(
            _env_file=None,
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
        )
        registry = ToolRegistry([
            SimpleNamespace(spec=ToolSpec("search_m5stack", "m5", {"type": "object", "properties": {}})),
        ])
        ctx = SimpleNamespace(
            session_id="pool-s1", turn_id="t1", question="你好", history=(),
            registry=registry, current_registry=lambda: registry, tool_gateway=None,
            allowed={"search_m5stack"}, outputs=[], secrets=[],
            turn_state_text=lambda: "", mark_sent=lambda *_: None,
            definitions=lambda **kw: registry.definitions(nested=kw.get("nested", False)),
        )

        # 1. Reuse pooled WSS across turns: only 1 connect, 1 session.update, unsynced user delta only.
        sock1 = _RealtimeSocket()
        sock1.feed("response.output_text.delta", delta="第一轮回复")
        sock1.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}})
        sock1.feed("response.output_text.delta", delta="第二轮回复")
        sock1.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 12, "output_tokens": 6}})
        sock2 = _RealtimeSocket()
        sock2.feed("response.output_text.delta", delta="重连回复")
        sock2.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 15, "output_tokens": 7}})
        sock3 = _RealtimeSocket()
        sock3.feed("response.output_text.delta", delta="过期重连回复")
        sock3.feed("response.done", response={"status": "completed", "usage": {"input_tokens": 15, "output_tokens": 7}})

        opened_sockets = [sock1, sock2, sock3]
        connect_calls = []
        clock = [100.0]

        @asynccontextmanager
        async def connect(*args, **kwargs):
            s = opened_sockets.pop(0)
            connect_calls.append(s)
            yield s

        provider = RealtimeTextProvider(cfg, idle_ttl=75.0)
        with (
            patch("backend.app.realtime_text.DirectConnect", connect),
            patch("backend.app.realtime_text.monotonic", side_effect=lambda: clock[0]),
        ):
            r1 = [c async for c in provider.complete_stream([{"role": "user", "content": "问题一"}], tool_context=ctx)]
            self.assertEqual("".join(x for x in r1 if isinstance(x, str)), "第一轮回复")
            self.assertEqual(len(connect_calls), 1)
            self.assertEqual(sum(x["type"] == "session.update" for x in sock1.sent), 1)
            created1 = [x["item"] for x in sock1.sent if x["type"] == "conversation.item.create"]
            self.assertEqual(len(created1), 1)
            self.assertIn("问题一", created1[0]["content"][0]["text"])
            self.assertIn("北京时间", created1[0]["content"][0]["text"])

            # Turn 2 within TTL: reuses sock1, no session.update, sends ONLY "问题二"
            clock[0] = 120.0
            msgs2 = [
                {"role": "user", "content": "问题一"},
                {"role": "assistant", "content": "第一轮回复"},
                {"role": "user", "content": "问题二"},
            ]
            r2 = [c async for c in provider.complete_stream(msgs2, tool_context=ctx)]
            self.assertEqual("".join(x for x in r2 if isinstance(x, str)), "第二轮回复")
            self.assertEqual(len(connect_calls), 1)
            self.assertEqual(sum(x["type"] == "session.update" for x in sock1.sent), 1)
            created2 = [x["item"] for x in sock1.sent if x["type"] == "conversation.item.create"]
            self.assertEqual(len(created2), 2)
            self.assertIn("问题二", created2[1]["content"][0]["text"])

            # 2. Transparent 1-time reconnect when reused socket raises ConnectionClosed before output.
            sock1.incoming.put_nowait(ConnectionClosedOK(None, None))
            msgs3 = [*msgs2, {"role": "assistant", "content": "第二轮回复"}, {"role": "user", "content": "问题三"}]
            r3 = [c async for c in provider.complete_stream(msgs3, tool_context=ctx)]
            self.assertEqual("".join(x for x in r3 if isinstance(x, str)), "重连回复")
            self.assertEqual(len(connect_calls), 2)
            self.assertEqual(sum(x["type"] == "session.update" for x in sock2.sent), 1)
            created3 = [x["item"] for x in sock2.sent if x["type"] == "conversation.item.create"]
            self.assertEqual(len(created3), 5)

            # 3. Idle eviction > 75s forces a new connection on the next turn.
            clock[0] = 200.0
            msgs4 = [*msgs3, {"role": "assistant", "content": "重连回复"}, {"role": "user", "content": "问题四"}]
            r4 = [c async for c in provider.complete_stream(msgs4, tool_context=ctx)]
            self.assertEqual("".join(x for x in r4 if isinstance(x, str)), "过期重连回复")
            self.assertEqual(len(connect_calls), 3)

            await provider.close()
            self.assertEqual(provider._pool, {})

    async def test_realtime_turn_open_output_text_refresh_dedupe_and_pure_control_fastpath(self):
        # 1. RealtimeTurn.open uses output_text for assistant history on qwen-audio-realtime
        cfg = Settings(
            _env_file=None,
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            usage_log_path=None,
            history_db_path=None,
            assistant_db_path=None,
        )
        service = ChatService(cfg, None)
        sid = service.new_session()
        sess = service.get_session(sid)
        from backend.app.schemas import TranscriptMessage
        sess.history = [
            TranscriptMessage(role="user", content="你好", source="device_voice", turn_id=uuid4(), status="complete"),
            TranscriptMessage(role="assistant", content="你好呀", source="device_voice", turn_id=uuid4(), status="complete"),
        ]
        turn = RealtimeTurn(service, sid, "device_voice", AsyncMock(), False)
        ws = _RealtimeSocket()
        with patch("backend.app.realtime.DirectConnect", AsyncMock(return_value=ws)):
            await turn.open()
        try:
            history_items = [x["item"] for x in ws.sent if x["type"] == "conversation.item.create"]
            self.assertEqual(history_items[0]["content"][0]["type"], "input_text")
            self.assertEqual(history_items[1]["content"][0]["type"], "output_text")

            # 2. refresh_tools deduplicates identical (instructions, tools)
            before_count = sum(x["type"] == "session.update" for x in ws.sent)
            sent_update = await turn.refresh_tools()
            self.assertFalse(sent_update)
            self.assertEqual(sum(x["type"] == "session.update" for x in ws.sent), before_count)
        finally:
            await turn.close()

        # 3. Pure-control fast-path in RealtimeTurn executes server-side with 0 response.create
        class _RateTool:
            spec = ToolSpec("set_speech_rate", "rate", {"type": "object", "properties": {"rate": {"type": "number"}}}, permission="local")

            async def run(self, args, *, trace=None):
                return {"tts_rate": args["rate"]}

        service.tools = ToolRegistry([_RateTool()])
        turn2 = RealtimeTurn(service, sid, "device_voice", AsyncMock(), False)
        turn2.audio = SimpleNamespace(close=AsyncMock(), push=AsyncMock(), finish=AsyncMock())
        turn2.ws = SimpleNamespace(
            send=AsyncMock(),
            close=AsyncMock(),
            recv=AsyncMock(side_effect=[json.dumps({
                "type": "conversation.item.input_audio_transcription.completed",
                "transcript": "把语速调到1.2",
            })]),
        )
        await turn2.receive()
        self.assertEqual(len(turn2.tool_context.calls), 1)
        self.assertEqual(turn2.tool_context.calls[0]["tool_name"], "set_speech_rate")
        turn2.emit.assert_any_await("notice", "已把语速调到1.2。")
        done_payload = [c.args[1] for c in turn2.emit.await_args_list if c.args[0] == "done"][0]
        self.assertEqual(done_payload["audio_status"], "text_only")
        self.assertIsNone(done_payload["usage"])
        sent_types = [json.loads(c.args[0])["type"] for c in turn2.ws.send.await_args_list]
        self.assertNotIn("response.create", sent_types)

    async def test_realtime_turn_parallel_readonly_tools_preserve_order(self):
        cfg = Settings(_env_file=None, rt_api_key="fixture-secret-key", usage_log_path=None, history_db_path=None, assistant_db_path=None)
        svc = ChatService(cfg, None)
        turn = RealtimeTurn(svc, None, "web_voice", AsyncMock(), False)
        turn.send = AsyncMock()
        turn.refresh_tools = AsyncMock()
        turn.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock())

        class _SlowReadTool:
            def __init__(self, name, delay):
                self.spec = ToolSpec(name, name, {"type": "object", "properties": {}}, permission="read")
                self.delay = delay

            async def run(self, arguments, *, trace=None):
                await asyncio.sleep(self.delay)
                return {"tool": self.spec.name}

        registry = ToolRegistry([_SlowReadTool("read_a", 0.05), _SlowReadTool("read_b", 0.01)])
        events_order = []

        async def exec_tool(name, args, call_id):
            events_order.append(("start", name))
            await asyncio.sleep(0.05 if name == "read_a" else 0.01)
            events_order.append(("end", name))
            return {"tool": name}

        ctx = SimpleNamespace(
            registry=registry, calls=[
                {"call_id": "c1", "status": "ok"},
                {"call_id": "c2", "status": "ok"},
            ],
            execute=exec_tool, mark_sent=Mock(),
        )
        items = [
            {"name": "read_a", "arguments": "{}", "call_id": "c1"},
            {"name": "read_b", "arguments": "{}", "call_id": "c2"},
        ]
        await turn.run_tools(items, turn.turn_id, ctx)
        # Concurrent: read_b finishes before read_a even though read_a started first
        self.assertEqual(events_order[:2], [("start", "read_a"), ("start", "read_b")])
        self.assertEqual(events_order[2:], [("end", "read_b"), ("end", "read_a")])
        # function_call_output sent in original [c1, c2] order
        sent_outputs = [
            c.kwargs["item"]["call_id"]
            for c in turn.send.await_args_list
            if c.args and c.args[0] == "conversation.item.create"
        ]
        self.assertEqual(sent_outputs, ["c1", "c2"])

    async def test_realtime_desktop_planner_acquires_and_releases_shared_provider(self):
        from backend.app.llm import Completion

        cfg = Settings(
            _env_file=None,
            voice_mode="realtime",
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            desktop_planner_model="qwen3.5-plus",
            usage_log_path=None,
            history_db_path=None,
            assistant_db_path=None,
        )
        service = ChatService(cfg, None)
        sid = service.new_session()
        turn = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn.continue_in_session = AsyncMock(return_value=False)
        turn.finish_notice_as_text = AsyncMock()

        entered = asyncio.Event()
        proceed = asyncio.Event()

        class _CachedPlanner:
            def __init__(self, _cfg):
                self.closed = False

            async def complete_stream(self, messages, tools=None):
                entered.set()
                await proceed.wait()
                yield "已处理"
                yield Completion("已处理", None, "stop")

            async def close(self):
                self.closed = True

        created = []

        def make_planner(planner_cfg):
            p = _CachedPlanner(planner_cfg)
            created.append(p)
            return p

        with patch("backend.app.service.OpenAICompatibleProvider", side_effect=make_planner):
            task = asyncio.create_task(turn._run_desktop_planner_turn("打开电脑", turn.turn_id))
            await asyncio.wait_for(entered.wait(), timeout=2.0)
            planner = created[0]
            self.assertEqual(service.provider_users.get(id(planner)), 1)

            # Mid-turn apply_settings retires the planner into retired_providers without closing it prematurely
            service.apply_settings(cfg, None)
            self.assertFalse(planner.closed)
            self.assertIn(id(planner), service.retired_providers)

            proceed.set()
            await asyncio.wait_for(task, timeout=2.0)
            self.assertTrue(planner.closed)
            self.assertNotIn(id(planner), service.provider_users)
            self.assertNotIn(id(planner), service.retired_providers)

    async def test_realtime_desktop_antinoise_progress_and_offline_fastfail(self):
        from backend.app.desktop import DesktopHub
        from backend.app.realtime import RealtimeTurn
        from backend.app.service import ChatService
        import tempfile
        from pathlib import Path

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        hub = DesktopHub(path=Path(tmp_dir.name) / "desktop_nodes.json")

        cfg = Settings(
            _env_file=None,
            voice_mode="realtime",
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            desktop_planner_model="qwen3.8-max-0902",
            desktop_control_enabled=True,
            history_db_path=None,
            usage_log_path=None,
        )
        service = ChatService(cfg, None)
        service.desktop = hub
        sid = service.new_session()

        # 1. Offline desktop fast-fail skips planner completely
        turn_off = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn_off.user = "帮我打开计算器"
        turn_off.continue_in_session = AsyncMock(return_value=True)
        await turn_off._start_desktop_delegation()
        self.assertIsNone(turn_off.tool_task)
        self.assertEqual(turn_off.control_failure, "desktop_offline")
        turn_off.continue_in_session.assert_awaited_once_with("当前没有在线的电脑节点，请先在电脑上启动连接端。")

        # 2. Anti-noise VAD guard keeps active desktop tool_task alive on raw speech_started & filler transcript
        turn_noise = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn_noise.continuous = True
        turn_noise._delegating_desktop = True
        turn_noise.tool_task = asyncio.create_task(asyncio.sleep(10))
        desktop_mock = SimpleNamespace(abort_all=AsyncMock(return_value=0))
        turn_noise.service = SimpleNamespace(sessions={}, tool_gateway=None, desktop=desktop_mock, commit_external_turn=AsyncMock(return_value=True))
        turn_noise.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())
        turn_noise.ws = SimpleNamespace(
            send=AsyncMock(),
            close=AsyncMock(),
            recv=AsyncMock(side_effect=[
                json.dumps({"type": "input_audio_buffer.speech_started", "item_id": "noise-1"}),
                json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "嗯"}),
                json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "停止"}),
            ]),
        )
        await turn_noise.receive()
        self.assertIsNone(turn_noise.tool_task)
        desktop_mock.abort_all.assert_awaited_once()
        turn_noise.emit.assert_any_await("notice", "好的，已停止操作")

    async def test_realtime_turn_atomic_reset_guaranteed_persist_and_concise_continuation(self):
        from backend.app.realtime import RealtimeTurn
        from backend.app.service import ChatService

        cfg = Settings(
            _env_file=None,
            voice_mode="realtime",
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            history_db_path=None,
            usage_log_path=None,
        )
        service = ChatService(cfg, None)
        sid = service.new_session()

        # 1. Interrupted continue_in_session still persists control_notice and sends concise note without calls JSON
        turn = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn.ws = SimpleNamespace(send=AsyncMock(), close=AsyncMock())
        turn.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())
        turn.user = "帮我打开计算器"
        turn.tool_context.calls.append({"call_id": "c1", "tool_name": "desktop_open", "status": "ok"})
        await turn.continue_in_session("计算器已经打开啦。")
        sent_items = [json.loads(c.args[0]) for c in turn.ws.send.await_args_list]
        item_create = next(ev for ev in sent_items if ev.get("type") == "conversation.item.create")
        note_text = item_create["item"]["content"][0]["text"]
        self.assertIn("限1句话", note_text)
        self.assertNotIn("desktop_open", note_text)

        # Simulate interruption before response.done -> persist still saves control_notice!
        first_turn_id = turn.turn_id
        turn.reply = ""
        await turn._begin_new_turn(item_id="item-next", emit_next=True, refresh=False)
        self.assertNotEqual(turn.turn_id, first_turn_id)
        self.assertFalse(turn.saved)
        self.assertFalse(turn.control_continuation)
        self.assertEqual(turn.control_notice, "")
        history = service.get_session(sid).history
        self.assertEqual([m.content for m in history], ["帮我打开计算器", "计算器已经打开啦。"])

        # 2. Benign response.cancel & server_vad manual-response collision errors do NOT crash receive()
        turn_err = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn_err.continuous = True
        turn_err._delegating_desktop = True
        turn_err.tool_task = asyncio.create_task(asyncio.sleep(10))
        turn_err.ws = SimpleNamespace(
            send=AsyncMock(),
            close=AsyncMock(),
            recv=AsyncMock(side_effect=[
                json.dumps({"type": "error", "error": {"code": "response_cancel_not_active", "message": "Cancellation failed: no active response found"}}),
                json.dumps({"type": "error", "error": {
                    "type": "invalid_request_error",
                    "code": "invalid_value",
                    "message": "Server VAD turn committed but no response was created because a manual response is already in progress.",
                    "param": "input_audio_buffer.speech_stopped",
                }}),
                json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "退下"}),
            ]),
        )
        turn_err.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())
        await turn_err.receive()
        turn_err.emit.assert_any_await("idle", {"reason": "end_intent"})
        for call in turn_err.emit.await_args_list:
            self.assertNotEqual(call.args[0], "error")

        # 3. Pending approval relay uses non-refusal instructions, keeps canonical confirmation prompt, and emits pending_approval
        approval = {
            "approval_id": "ap_cmd_1",
            "tool_name": "desktop_run_command",
            "arguments": {"command": "seq 1 1000 | pbcopy"},
            "status": "pending",
        }
        turn_ap = RealtimeTurn(service, sid, "web_voice", AsyncMock(), False, config=cfg)
        turn_ap.user = "帮我打开备忘录，从1写到1000。"
        turn_ap.transcription_done = True
        turn_ap.tool_context.pending_approval = approval
        sent_payloads: list[dict] = []

        async def capture_send(raw: str):
            sent_payloads.append(json.loads(raw))

        turn_ap.ws = SimpleNamespace(
            send=AsyncMock(side_effect=capture_send),
            close=AsyncMock(),
            recv=AsyncMock(side_effect=[
                json.dumps({"type": "response.created", "response": {"id": "resp_ap"}}),
                json.dumps({"type": "response.audio_transcript.delta", "delta": "塔菲不知道喵，这个得你自己敲。"}),
                json.dumps({"type": "response.done", "response": {"id": "resp_ap", "status": "completed", "output": []}}),
            ]),
        )
        turn_ap.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())
        confirm_prompt = "需要你确认一下：要在电脑终端执行 seq 1 1000 | pbcopy 吗？"
        self.assertTrue(await turn_ap.continue_in_session(confirm_prompt))
        session_updates = [p for p in sent_payloads if p.get("type") == "session.update"]
        self.assertTrue(session_updates)
        self.assertNotIn("不反问", session_updates[-1]["session"]["instructions"])
        self.assertIn("严禁拒绝", session_updates[-1]["session"]["instructions"])
        await turn_ap.receive()
        done_calls = [c.args[1] for c in turn_ap.emit.await_args_list if c.args and c.args[0] == "done"]
        self.assertEqual(len(done_calls), 1)
        self.assertEqual(done_calls[0]["reply"], confirm_prompt)
        self.assertEqual(done_calls[0]["pending_approval"], approval)

    async def test_realtime_desktop_steer_continue_restores_lease_and_skips_duplicate_history(self):
        from backend.app.desktop import DesktopHub, DesktopNodeConnection
        from backend.app.desktop_tools import build_desktop_tools
        from backend.app.llm import Completion
        from backend.app.realtime import RealtimeTurn
        from backend.app.schemas import TokenUsage
        from backend.app.service import ChatService
        from backend.app.tool_gateway import ToolGateway

        planner_calls = []
        opened_targets = []
        gui_calls = []
        first_gui_started = asyncio.Event()
        first_gui_gate = asyncio.Event()
        steer_planner_entered = asyncio.Event()
        steer_planner_gate = asyncio.Event()

        class _SteerPlanner:
            def __init__(self, cfg):
                self.cfg = cfg

            async def complete_stream(self, messages, tools=None):
                tool_names = [t.get("function", t)["name"] for t in (tools or [])]
                planner_calls.append({"messages": list(messages), "tool_names": tool_names})
                idx = len(planner_calls)
                if idx == 1:
                    # Turn 1: desktop_task_scope MUST NOT be exposed on normal turns.
                    yield Completion(None, TokenUsage(prompt_tokens=15, completion_tokens=5, total_tokens=20), "tool_calls", tool_calls=[
                        {"id": "t1_open", "function": {"name": "desktop_open", "arguments": json.dumps({"target": "Notes", "kind": "app"})}},
                    ])
                    return
                if idx == 2:
                    # Turn 2 after confirmation: inspect_screen succeeds, then gui_action blocks mid-flight.
                    yield Completion(None, TokenUsage(prompt_tokens=20, completion_tokens=5, total_tokens=25), "tool_calls", tool_calls=[
                        {"id": "t2_scr", "function": {"name": "desktop_inspect_screen", "arguments": "{}"}},
                    ])
                    return
                if idx == 3:
                    yield Completion(None, TokenUsage(prompt_tokens=20, completion_tokens=5, total_tokens=25), "tool_calls", tool_calls=[
                        {"id": "t2_gui", "function": {"name": "desktop_gui_action", "arguments": json.dumps({"action": "click_and_type", "x": 200, "y": 240, "text": "买菜", "observation_id": "obs_steer_1"})}},
                    ])
                    return
                if idx == 4:
                    # Turn 3 (steer): put desktop_gui_action BEFORE desktop_task_scope to prove executor prioritizes scope first!
                    steer_planner_entered.set()
                    await steer_planner_gate.wait()
                    yield Completion(None, TokenUsage(prompt_tokens=25, completion_tokens=6, total_tokens=31), "tool_calls", tool_calls=[
                        {"id": "t3_gui", "function": {"name": "desktop_gui_action", "arguments": json.dumps({"action": "click_and_type", "x": 200, "y": 240, "text": "今天要买牛奶", "observation_id": "obs_steer_1"})}},
                        {"id": "t3_scope", "function": {"name": "desktop_task_scope", "arguments": json.dumps({"relation": "continue"})}},
                    ])
                    return
                if idx == 5:
                    # Switching to a sensitive app (WeChat) after "continue" MUST still ask confirmation!
                    yield Completion(None, TokenUsage(prompt_tokens=25, completion_tokens=5, total_tokens=30), "tool_calls", tool_calls=[
                        {"id": "t3_wechat", "function": {"name": "desktop_open", "arguments": json.dumps({"target": "WeChat", "kind": "app"})}},
                    ])
                    return
                done_msg = "已经把标题改成今天要买牛奶啦。"
                yield done_msg
                yield Completion(done_msg, TokenUsage(prompt_tokens=15, completion_tokens=6, total_tokens=21), "stop")

            async def close(self):
                return None

        tmp_dir = TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        hub = DesktopHub(path=Path(tmp_dir.name) / "desktop_nodes.json")
        ws_sent = []

        class _NodeWS:
            async def send_json(self, data):
                ws_sent.append(data)

            async def close(self, code=1000):
                return None

        conn = DesktopNodeConnection(
            ws=_NodeWS(), hub=hub, node_id="mac-steer", name="Mac", os_name="macos",  # type: ignore[arg-type]
            screen={"width": 1440, "height": 900}, control_mode="confirm",
        )
        conn.active_window_info = lambda: {"app": "Notes", "title": "Draft"}

        async def fake_rpc(method, params=None, timeout=15.0):
            if method == "open":
                opened_targets.append(params)
                return {"ok": True, "opened": params}
            if method == "screenshot":
                return {
                    "observation_id": "obs_steer_1",
                    "image_base64": base64.b64encode(b"FAKEJPEG").decode("ascii"),
                    "mime_type": "image/jpeg",
                    "image_width": 1024,
                    "image_height": 640,
                    "screen_width": 1440,
                    "screen_height": 900,
                    "active_window": {"app": "Notes", "title": "Draft"},
                    "ui_elements": [],
                }
            if method == "gui_action":
                gui_calls.append(params)
                if params and params.get("text") == "买菜":
                    first_gui_started.set()
                    await first_gui_gate.wait()
                return {"ok": True, "action": params}
            return {"ok": True}

        conn.rpc = fake_rpc  # type: ignore[method-assign]
        hub.active["mac-steer"] = conn
        hub.default_node_id = "mac-steer"

        cfg = Settings(
            _env_file=None,
            voice_mode="realtime",
            rt_provider="bailian",
            rt_model="qwen-audio-3.1-realtime-flash",
            rt_api_key="fixture-secret-key",
            desktop_planner_model="qwen3.8-max-0902",
            desktop_control_enabled=True,
            history_db_path=None,
            usage_log_path=None,
        )
        service = ChatService(cfg, None, planner_factory=_SteerPlanner)
        service.desktop = hub
        service.tool_gateway = ToolGateway(
            desktop_mode_getter=hub.get_control_mode,
            sensitive_guardrail_checker=hub.check_sensitive_guardrail,
        )
        service.tools = ToolRegistry(build_desktop_tools(hub))

        sid = service.new_session()
        events = []

        async def emit(kind, data):
            events.append((kind, data))

        socket = _RealtimeSocket()
        await socket.recv()
        await socket.recv()
        turn = RealtimeTurn(service, sid, "web_voice", emit, manual=False, config=cfg)
        turn.continuous = True
        turn.ws = socket
        turn.audio = SimpleNamespace(push=AsyncMock(), finish=AsyncMock(), close=AsyncMock())

        receiver = asyncio.create_task(turn.receive())
        # Turn 1: initial desktop request -> asks confirmation
        socket.feed("input_audio_buffer.speech_started", item_id="item-1")
        socket.feed("conversation.item.input_audio_transcription.completed", item_id="item-1", transcript="帮我打开备忘录写一个待办，标题叫买菜")
        await socket.wait_for_send("response.create")
        socket.feed("response.created", response={"id": "resp-1"})
        socket.feed("response.output_audio_transcript.delta", response_id="resp-1", delta="要打开备忘录吗？")
        socket.feed("response.done", response_id="resp-1", response={"id": "resp-1", "status": "completed"})

        # Turn 2: voice confirmation -> grants 10-min lease, executes open + inspect_screen, pauses inside first gui_action
        socket.feed("input_audio_buffer.speech_started", item_id="item-2")
        socket.feed("conversation.item.input_audio_transcription.completed", item_id="item-2", transcript="确认执行")
        await asyncio.wait_for(first_gui_started.wait(), timeout=3.0)
        self.assertTrue(service.tool_gateway.confirmations.has_desktop_lease(sid))

        # Turn 3 (STEER mid-task without desktop keywords): change title to 今天要买牛奶
        socket.feed("input_audio_buffer.speech_started", item_id="item-3")
        socket.feed("conversation.item.input_audio_transcription.completed", item_id="item-3", transcript="标题改成今天要买牛奶")
        await asyncio.wait_for(steer_planner_entered.wait(), timeout=3.0)

        # Lease must be suspended when entering steer planner, abort sent to node, _abort_seq bumped.
        self.assertFalse(service.tool_gateway.confirmations.has_desktop_lease(sid))
        self.assertTrue(service.tool_gateway.confirmations.has_suspended_steer_lease(sid))
        self.assertGreaterEqual(conn._abort_seq, 1)
        self.assertTrue(any(m.get("type") == "abort" for m in ws_sent))
        steer_planner_gate.set()

        # Wait for steer turn to hit WeChat sensitive guardrail confirmation prompt.
        await socket.wait_for_send("response.create")
        socket.feed("response.created", response={"id": "resp-3"})
        socket.feed("response.output_audio_transcript.delta", response_id="resp-3", delta="需要确认打开微信吗？")
        socket.feed("response.done", response_id="resp-3", response={"id": "resp-3", "status": "completed"})
        socket.feed("input_audio_buffer.speech_started", item_id="item-4")
        socket.feed("conversation.item.input_audio_transcription.completed", item_id="item-4", transcript="退下")
        await asyncio.wait_for(receiver, timeout=3.0)

        # Normal turns did NOT expose desktop_task_scope; steer turn DID expose it.
        self.assertNotIn("desktop_task_scope", planner_calls[0]["tool_names"])
        self.assertNotIn("desktop_task_scope", planner_calls[1]["tool_names"])
        self.assertIn("desktop_task_scope", planner_calls[3]["tool_names"])

        # Steer prompt contains original goal, completed steps (open + inspect_screen, NOT cancelled gui_action), and supplement.
        steer_messages = planner_calls[3]["messages"]
        steer_user_msg = steer_messages[-1]["content"]
        self.assertIn("【原任务】帮我打开备忘录写一个待办，标题叫买菜", steer_user_msg)
        self.assertIn("desktop_open", steer_user_msg)
        self.assertIn("desktop_inspect_screen", steer_user_msg)
        self.assertNotIn("desktop_gui_action", steer_user_msg)
        self.assertIn("【用户中途补充】标题改成今天要买牛奶", steer_user_msg)
        # Interrupted Turn 2 ("确认执行") must NOT leak into session.messages alongside steer_user_msg.
        prior_contents = [m["content"] for m in steer_messages[1:-1]]
        self.assertNotIn("确认执行", prior_contents)
        self.assertEqual(len(prior_contents), 2)

        # Steer turn's gui_action ("今天要买牛奶") executed without re-confirmation after desktop_task_scope("continue"),
        # while switching to WeChat still triggered confirmation_required!
        self.assertTrue(any(g.get("text") == "今天要买牛奶" for g in gui_calls))
        self.assertEqual(len(opened_targets), 1)
        notice_texts = [data for kind, data in events if kind == "notice"]
        self.assertTrue(any("WeChat" in text and "确认" in text for text in notice_texts))
        self.assertFalse(service.tool_gateway.confirmations.has_desktop_lease(sid))

    async def test_v020_device_realtime_audio_age_budget_handoff_and_cancel_clear(self):
        """Section 4.1 (6h): device_realtime enforces <=2.0s audio age across queue & rotation handoff,
        preserves FIFO ordering before finish, and clear_uplink_buffer() empties queued audio on cancel."""
        from time import monotonic
        from backend.app.device_realtime import DeviceRealtime, MAX_AUDIO_AGE_SECONDS

        assert MAX_AUDIO_AGE_SECONDS == 2.0

        class _FakeConn:
            device_id = "dev-budget"
            frames_dropped = 0

        bridge = DeviceRealtime.__new__(DeviceRealtime)
        bridge.conn = _FakeConn()  # type: ignore[assignment]
        bridge._closed = False
        bridge._rotate_pending = False
        bridge._rotating = False
        bridge._pending_finish = False
        bridge._finish_queued = False
        bridge.uplink_stale_dropped = 0
        bridge.uplink_queue_dropped = 0
        bridge.frames_dropped_after_turn = 0
        bridge.metrics_turn_id = "t-budget"
        bridge.input_queue = asyncio.Queue(maxsize=33)
        bridge._handoff_queue = None
        bridge.silence_gate = None
        bridge.input_task = asyncio.create_task(asyncio.sleep(10))

        sent_packets: list[bytes] = []

        async def _fake_send(packet: bytes, *, captured_at: float | None = None):
            sent_packets.append(packet)

        bridge._send_decoded_packet = _fake_send  # type: ignore[method-assign]
        bridge.accepting_audio = lambda: True  # type: ignore[method-assign]

        try:
            now = monotonic()
            # 1. Stale frame (>2.0s old) is dropped immediately in queue_audio.
            bridge.queue_audio(b"stale-1", captured_at=now - 2.5)
            self.assertEqual(bridge.uplink_stale_dropped, 1)
            self.assertEqual(bridge.input_queue.qsize(), 0)

            # 2. Fresh frames queued in FIFO order.
            bridge.queue_audio(b"fresh-1", captured_at=now - 0.2)
            bridge.queue_audio(b"fresh-2", captured_at=now - 0.1)
            self.assertEqual(bridge.input_queue.qsize(), 2)

            # 3. Handoff buffer drops stale (>2.0s) and flushes fresh frames in strict FIFO order.
            bridge._buffer_for_handoff(now - 3.0, b"handoff-stale")
            bridge._buffer_for_handoff(now - 0.3, b"handoff-1")
            bridge._buffer_for_handoff(now - 0.1, b"handoff-2")
            self.assertGreaterEqual(bridge.uplink_stale_dropped, 2)
            flushed = await bridge._flush_handoff()
            self.assertTrue(flushed)
            self.assertEqual(sent_packets, [b"handoff-1", b"handoff-2"])

            # 4. Cancel/interrupt clears both input_queue and handoff buffer completely.
            bridge._buffer_for_handoff(now - 0.05, b"handoff-3")
            cleared = bridge.clear_uplink_buffer()
            self.assertEqual(cleared, 3)  # fresh-1, fresh-2, handoff-3
            self.assertEqual(bridge.input_queue.qsize(), 0)
            self.assertEqual(len(bridge._get_handoff_queue()), 0)
        finally:
            bridge.input_task.cancel()
            try:
                await bridge.input_task
            except asyncio.CancelledError:
                pass

    async def test_silence_gate_preroll_preserves_original_timestamps_and_drops_stale_frames(self):
        """P1-4 regression: DeviceRealtime._send_decoded_packet drops >2.0s stale preroll & incoming frames
        and counts them in uplink_stale_dropped while forwarding fresh frames in order."""
        from backend.app.device_realtime import DeviceRealtime
        from backend.app.silence_gate import SilenceGate

        gate = SilenceGate(enabled=True, rms_threshold=120.0, preroll_frames=4)
        now = monotonic()
        quiet_stale_1 = b"\x00\x00" * 10
        quiet_stale_2 = b"\x01\x00" * 10
        quiet_fresh = b"\x02\x00" * 10
        loud_fresh = (1000).to_bytes(2, "little", signed=True) * 10

        # Two silent preroll frames buffered >2.0s ago + one fresh preroll frame
        self.assertEqual(gate.process_timed(quiet_stale_1, 10.0, now - 3.2), [])
        self.assertEqual(gate.process_timed(quiet_stale_2, 15.0, now - 2.8), [])
        self.assertEqual(gate.process_timed(quiet_fresh, 20.0, now - 0.2), [])

        sent_pcm: list[bytes] = []

        class _FakeConn:
            device_id = "dev-preroll"
            frames_dropped = 0

        class _FakeTurn:
            async def append(self, pcm: bytes):
                sent_pcm.append(pcm)

        bridge = DeviceRealtime.__new__(DeviceRealtime)
        bridge.conn = _FakeConn()  # type: ignore[assignment]
        bridge.turn = _FakeTurn()  # type: ignore[assignment]
        bridge.codec = SimpleNamespace(decode=lambda pkt: pkt)  # type: ignore[assignment]
        bridge.silence_gate = gate
        bridge.metrics_turn_id = "t-preroll"
        bridge._rotate_pending = False
        bridge._rotating = False
        bridge._rx_diag_frames = 0
        bridge._rx_diag_max_rms = 0.0
        bridge._rx_diag_last_log = 0.0
        bridge.last_voice_at = 0.0
        bridge.uplink_frames = 0
        bridge.uplink_stalls = 0
        bridge.max_uplink_send_ms = 0
        bridge.uplink_stale_dropped = 0
        bridge.frames_dropped_after_turn = 0
        bridge.accepting_audio = lambda: True  # type: ignore[method-assign]
        bridge.publish_metrics = lambda: None  # type: ignore[method-assign]

        # Real _send_decoded_packet with loud speech wakes gate: drops 2 stale preroll frames, sends 2 fresh frames.
        await bridge._send_decoded_packet(loud_fresh, captured_at=now - 0.05)
        self.assertEqual(bridge.uplink_stale_dropped, 2)
        self.assertEqual(sent_pcm, [quiet_fresh, loud_fresh])
        self.assertEqual(bridge.uplink_frames, 2)

        # Direct stale incoming packet (>2.0s) is also dropped before decode/send.
        await bridge._send_decoded_packet(loud_fresh, captured_at=now - 2.5)
        self.assertEqual(bridge.uplink_stale_dropped, 3)
        self.assertEqual(len(sent_pcm), 2)


if __name__ == "__main__":
    unittest.main()
