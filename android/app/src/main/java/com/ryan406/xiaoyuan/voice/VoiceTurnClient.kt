package com.ryan406.xiaoyuan.voice

import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import com.ryan406.xiaoyuan.data.model.SseToolEvent
import com.ryan406.xiaoyuan.data.model.VoiceRequest
import com.ryan406.xiaoyuan.data.model.VoiceStopRequest
import com.ryan406.xiaoyuan.data.repository.ApiException
import com.ryan406.xiaoyuan.data.repository.BaseUrlProvider
import com.ryan406.xiaoyuan.data.repository.HttpSupport
import com.ryan406.xiaoyuan.data.repository.SseRawEvent
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import java.io.ByteArrayOutputStream
import java.util.Base64
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * 对讲机语音回合客户端（仅按住说话，无常驻开麦）。
 *
 * 两种模式：
 * - **实时主线**（[voiceMode] == [MODE_REALTIME]）：连接 `<baseUrl>/api/voice/realtime[?session=]`，
 *   握手注入 `Origin`；按住期间上行 `<=16384` 偶数长度 PCM 二进制帧（音频发送通道上限 16 帧 / ~1.6s，
 *   满载时丢弃最旧音频帧），松手经独立控制通道发送文本帧 `"finish"`（绝不因音频拥塞被丢弃）；
 *   解析 `{type,data}` 下行事件，`audio` 的 Base64 PCM（24kHz）解码后喂 [PcmStreamPlayer]。
 * - **分模型备用**（[voiceMode] != [MODE_REALTIME]）：录音累计 PCM → 44 字节头 WAV →
 *   `POST /api/voice/asr`（raw `audio/wav`）取 `text` → `POST /api/voice/turn`
 *   （严格 `VoiceRequest(text, session_id, turn_id)`）消费 SSE，`audio` 的 `pcm` 字段 Base64 解码播报。
 *
 * 每轮对话由独立的 [TurnSession] 封装各自的 WebSocket、发送协程、录音/播报引用与清理闭包，
 * 快速连按或打断时旧回合回调会被代次隔离彻底静默，不会串台到新回合。
 */
class VoiceTurnClient(
    private val baseUrlProvider: BaseUrlProvider,
    private val recorder: PcmRecorder,
    private val player: PcmStreamPlayer,
    private val http: HttpSupport = HttpSupport(baseUrlProvider = baseUrlProvider),
    private val client: OkHttpClient = ApiClientFactory.client,
    private val json: Json = ApiClientFactory.json,
) {

    /** 当前语音模式，取值应来自服务端设置 `voice_mode`；默认实时主线。 */
    @Volatile
    var voiceMode: String = MODE_REALTIME

    /** 复用带持久化 CookieJar 的客户端，仅为一次性 ASR 上传附加 30s 读超时防永久挂起。 */
    private val asrClient: OkHttpClient = client.newBuilder()
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    private var playbackController: PlaybackForegroundController? = null

    /** 录音实时音量（0f..1f），供 UI 波形使用。 */
    val amplitude: StateFlow<Float> get() = recorder.amplitude

    /** 录音状态。 */
    val isRecording: StateFlow<Boolean> get() = recorder.isRecording

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val _events = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 64)

    /** 语音语义事件流（供 UI 收集）。 */
    val events: SharedFlow<VoiceEvent> = _events.asSharedFlow()

    /** 播放自然完成回调（在内部播放线程触发）。 */
    @Volatile
    var onPlaybackCompleted: (() -> Unit)? = null

    private sealed interface ControlSignal {
        object Finish : ControlSignal
    }

    /**
     * 单轮语音会话隔离容器：持有本轮独立的音频通道、控制通道、WebSocket、协程任务、
     * 录音/播报器引用与清理闭包，杜绝快速连按引发的旧回调串台。
     */
    private inner class TurnSession(
        val id: Long,
        initialSessionId: String?,
        val realtime: Boolean,
        val turnRecorder: PcmRecorder,
        val turnPlayer: PcmStreamPlayer,
        private val onDisposeCleanup: (TurnSession) -> Unit,
    ) {
        val audioChannel: Channel<ByteArray> = Channel(
            capacity = AUDIO_CHANNEL_CAPACITY,
            onBufferOverflow = BufferOverflow.DROP_OLDEST,
        )
        val controlChannel: Channel<ControlSignal> = Channel(capacity = Channel.UNLIMITED)
        val pcmBuffer: ByteArrayOutputStream = ByteArrayOutputStream()
        val failureReported: AtomicBoolean = AtomicBoolean(false)

        private val closed: AtomicBoolean = AtomicBoolean(false)
        private val channelLock = Any()

        @Volatile
        var webSocket: WebSocket? = null

        @Volatile
        var socketDeferred: CompletableDeferred<WebSocket>? = null

        @Volatile
        var senderJob: Job? = null

        @Volatile
        var pipelineJob: Job? = null

        @Volatile
        var recording: Boolean = false

        @Volatile
        var serviceStarted: Boolean = false

        @Volatile
        var sessionId: String? = initialSessionId

        @Volatile
        var turnId: String? = null

        fun isClosed(): Boolean = closed.get()

        fun isCurrent(): Boolean = !closed.get() && activeSession === this

        fun enqueueAudioFrame(frame: ByteArray) {
            if (!isCurrent() || !recording) return
            if (realtime) {
                synchronized(channelLock) {
                    if (!closed.get()) {
                        audioChannel.trySend(frame)
                    }
                }
            } else {
                synchronized(pcmBuffer) {
                    if (!closed.get()) {
                        pcmBuffer.write(frame)
                    }
                }
            }
        }

        fun signalFinish() {
            synchronized(channelLock) {
                if (closed.get()) return
                audioChannel.close()
                controlChannel.trySend(ControlSignal.Finish)
                controlChannel.close()
            }
        }

        fun closeSocket(abort: Boolean = false) {
            val ws = webSocket
            webSocket = null
            if (ws != null) {
                runCatching {
                    if (abort) ws.cancel() else ws.close(NORMAL_CLOSURE, null)
                }
            }
            socketDeferred?.let { deferred ->
                if (!deferred.isCompleted) deferred.cancel()
            }
            socketDeferred = null
            senderJob?.cancel()
            senderJob = null
        }

        fun dispose(stopPlayback: Boolean, abortSocket: Boolean) {
            if (!closed.compareAndSet(false, true)) return
            synchronized(recorderLock) {
                if (recording) {
                    recording = false
                    turnRecorder.stop()
                }
            }
            synchronized(channelLock) {
                audioChannel.close()
                controlChannel.close()
            }
            pipelineJob?.cancel()
            pipelineJob = null
            closeSocket(abort = abortSocket)
            if (stopPlayback) {
                stopPlaybackFor(this)
            } else {
                releasePlaybackOwner(this)
            }
            synchronized(pcmBuffer) { pcmBuffer.reset() }
            runCatching { onDisposeCleanup(this) }
        }
    }

    /**
     * 锁层级约定（严格单向，防止锁顺序反转死锁）：
     * - `sessionLock` -> `playbackLock`（`playbackLock` 内绝不获取 `sessionLock`，也不在锁内回调外部用户闭包）；
     * - `recorderLock` 为独立叶锁，绝不在持有 `sessionLock` / `playbackLock` 时获取；
     * - 阻塞网络关闭（`WebSocket.close/cancel`）与协程取消一律在 `sessionLock` / `playbackLock` 外执行。
     */
    private val sessionLock = Any()
    private val playbackLock = Any()
    private val recorderLock = Any()
    private val nextSessionId = AtomicLong(0L)

    @Volatile
    private var activeSession: TurnSession? = null

    @Volatile
    private var playbackOwner: TurnSession? = null

    @Volatile
    private var lastSessionId: String? = null

    @Volatile
    private var lastTurnId: String? = null

    /** 当前会话 id（可能由服务端 ready/done 回填）。 */
    val sessionId: String? get() = activeSession?.sessionId ?: lastSessionId

    /** 当前回合 id（用于打断接口）。 */
    val turnId: String? get() = activeSession?.turnId ?: lastTurnId

    init {
        player.onPlaybackCompleted = {
            val shouldNotify = synchronized(playbackLock) {
                val owner = playbackOwner
                if (owner != null && owner.isCurrent()) {
                    playbackOwner = null
                    owner.serviceStarted = false
                    playbackController?.finish()
                    true
                } else {
                    false
                }
            }
            if (shouldNotify) {
                onPlaybackCompleted?.invoke()
            }
        }
    }

    /** 注入前台保活控制器（用于锁屏/切后台续播）；传 null 取消。 */
    fun setPlaybackController(controller: PlaybackForegroundController?) {
        synchronized(playbackLock) {
            playbackController = controller
        }
    }

    /** 注入通知栏「停止」回调（点击通知栏停止时触发），通常指向 [interruptAndStop]。 */
    fun bindStopRequestHandler() {
        VoicePlaybackService.onStopRequested = { interruptAndStop() }
    }

    /**
     * 按住开始。返回是否真的开始录音（权限缺失/初始化失败返回 false）。
     * @param sessionId 关联会话；null 表示由后端新建。
     */
    fun startPushToTalk(sessionId: String?): Boolean {
        val previous: TurnSession?
        val session: TurnSession
        synchronized(sessionLock) {
            if (activeSession?.recording == true) return false
            previous = activeSession
            // 先摘除旧回合，使所有旧回合回调的 isCurrent() 立即失效
            activeSession = null
            lastSessionId = sessionId
            lastTurnId = null

            // 在新回合发布前于 playbackLock 下原子清空旧回合播放所有权并停播，杜绝新旧回合交错
            forceResetPlayback()

            val realtime = isRealtime()
            session = TurnSession(
                id = nextSessionId.incrementAndGet(),
                initialSessionId = sessionId,
                realtime = realtime,
                turnRecorder = recorder,
                turnPlayer = player,
                onDisposeCleanup = { disposed ->
                    stopPlaybackFor(disposed)
                },
            )
            activeSession = session
        }

        // 先彻底释放旧回合的录音/协程/WebSocket（位于锁外），旧播放所有权已在上文原子清空
        previous?.dispose(stopPlayback = true, abortSocket = true)

        if (session.realtime) {
            openRealtimeSocket(session, sessionId)
        }

        val started = synchronized(recorderLock) {
            if (!session.isCurrent()) {
                false
            } else {
                session.recording = true
                val ok = session.turnRecorder.start { frame -> session.enqueueAudioFrame(frame) }
                if (!ok) session.recording = false
                ok
            }
        }
        if (!started) {
            synchronized(sessionLock) {
                if (activeSession === session) {
                    activeSession = null
                }
            }
            session.dispose(stopPlayback = true, abortSocket = true)
        }
        return started
    }

    /** 松手结束：实时模式经独立控制通道发送 `"finish"`；分模型模式走 ASR + turn SSE。 */
    fun finishPushToTalk() {
        val session = activeSession ?: return
        synchronized(recorderLock) {
            if (!session.recording) return
            session.recording = false
            session.turnRecorder.stop()
        }
        if (!session.isCurrent()) return
        if (session.realtime) {
            session.signalFinish()
        } else {
            runPipelineTurn(session)
        }
    }

    /** 上滑取消：立即静默丢弃本次上行、关闭连接并停止播放。 */
    fun cancelPushToTalk() {
        val session = synchronized(sessionLock) {
            val detached = activeSession
            activeSession = null
            forceResetPlayback()
            detached
        }
        if (session != null) {
            session.dispose(stopPlayback = true, abortSocket = true)
        } else {
            synchronized(recorderLock) { recorder.stop() }
        }
    }

    /** 即时打断：停录音、清空播放、关闭连接，并在已知 session/turn 时并发调用停止接口。 */
    fun interruptAndStop() {
        val session: TurnSession?
        val sid: String?
        val tid: String?
        synchronized(sessionLock) {
            session = activeSession
            activeSession = null
            sid = session?.sessionId ?: lastSessionId
            tid = session?.turnId ?: lastTurnId
            forceResetPlayback()
        }
        if (session != null) {
            session.dispose(stopPlayback = true, abortSocket = true)
        } else {
            synchronized(recorderLock) { recorder.stop() }
        }

        if (sid != null && tid != null && sid.isNotBlank() && tid.isNotBlank()) {
            scope.launch {
                runCatching {
                    val body = http.encodeRequest(VoiceStopRequest.serializer(), VoiceStopRequest(sid, tid))
                    http.sendJson("POST", "/api/voice/stop", body)
                }
            }
        }
    }

    /** 彻底释放（含录音/播放与协程作用域）。 */
    fun release() {
        interruptAndStop()
        scope.cancel()
        recorder.release()
        player.release()
    }

    // ---------------- 实时模式 ----------------

    private fun openRealtimeSocket(session: TurnSession, initialSessionId: String?) {
        session.senderJob = scope.launch {
            try {
                val base = ApiClientFactory.normalizeBaseUrl(baseUrlProvider.baseUrl())
                val url = buildRealtimeUrl(base, initialSessionId)
                if (url == null) {
                    if (session.isCurrent()) {
                        _events.tryEmit(VoiceEvent.Error("服务器地址无效"))
                    }
                    return@launch
                }
                if (!session.isCurrent()) return@launch

                val deferred = CompletableDeferred<WebSocket>()
                session.socketDeferred = deferred

                val request = Request.Builder()
                    .url(url)
                    .header("Origin", ApiClientFactory.deriveOrigin(base))
                    .build()

                val listener = object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        if (!session.isCurrent()) {
                            runCatching { webSocket.cancel() }
                            if (!deferred.isCompleted) deferred.cancel()
                            return
                        }
                        if (!deferred.isCompleted) deferred.complete(webSocket)
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        if (!session.isCurrent()) return
                        handleRealtimeMessage(session, text)
                    }

                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        if (!deferred.isCompleted) deferred.completeExceptionally(t)
                        if (!session.isCurrent()) return
                        if (session.failureReported.compareAndSet(false, true)) {
                            _events.tryEmit(VoiceEvent.Error(t.message ?: "语音连接失败"))
                        }
                        finishPlaybackFor(session)
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        if (!session.isCurrent()) return
                        finishPlaybackFor(session)
                    }
                }

                val created = client.newWebSocket(request, listener)
                session.webSocket = created
                if (!session.isCurrent()) {
                    runCatching { created.cancel() }
                    return@launch
                }

                val ws = deferred.await()
                // 先按序排空有界音频通道（最多 16 帧 / ~1.6s），再发送独立控制通道中的 finish 信号
                for (frame in session.audioChannel) {
                    if (!session.isCurrent()) return@launch
                    ws.send(frame.toByteString())
                }
                for (control in session.controlChannel) {
                    if (!session.isCurrent()) return@launch
                    when (control) {
                        ControlSignal.Finish -> ws.send("finish")
                    }
                }
            } catch (e: CancellationException) {
                runCatching { session.webSocket?.cancel() }
                throw e
            } catch (e: Exception) {
                if (session.isCurrent() && session.failureReported.compareAndSet(false, true)) {
                    _events.tryEmit(VoiceEvent.Error(e.message ?: "语音连接失败"))
                }
            }
        }
    }

    private fun handleRealtimeMessage(session: TurnSession, text: String) {
        if (!session.isCurrent()) return
        val obj = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return
        val type = obj["type"]?.jsonPrimitive?.contentOrNull ?: return
        val dataEl = obj["data"]

        when (type) {
            "ready" -> {
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText() ?: session.sessionId
                val tid = dataObj?.get("turn_id")?.asText()
                updateSessionIds(session, sid, tid)
                _events.tryEmit(VoiceEvent.Ready(sid, tid))
            }
            "user" -> _events.tryEmit(VoiceEvent.UserText(dataEl.asText().orEmpty()))
            "thinking" -> _events.tryEmit(VoiceEvent.Thinking)
            "activity" -> {
                val state = (dataEl as? JsonObject)?.get("state")?.asText()
                _events.tryEmit(VoiceEvent.Activity(state))
            }
            "tool" -> {
                val dataObj = dataEl as? JsonObject
                if (dataObj != null) {
                    runCatching { json.decodeFromJsonElement(SseToolEvent.serializer(), dataObj) }
                        .getOrNull()
                        ?.let { _events.tryEmit(VoiceEvent.Tool(it)) }
                }
            }
            "text" -> _events.tryEmit(VoiceEvent.Text(dataEl.asText().orEmpty()))
            "audio" -> playAudio(session, dataEl.asText())
            "notice" -> _events.tryEmit(VoiceEvent.Notice(dataEl.asText().orEmpty()))
            "next" -> {
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText()
                val tid = dataObj?.get("turn_id")?.asText()
                updateSessionIds(session, sid, tid)
            }
            "done" -> {
                if (!session.isCurrent()) return
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText() ?: session.sessionId
                val tid = dataObj?.get("turn_id")?.asText() ?: session.turnId
                updateSessionIds(session, sid, tid)
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Done(sid, tid))
                }
                session.closeSocket(abort = false)
            }
            "rotate_session" -> {
                val sid = (dataEl as? JsonObject)?.get("session_id")?.asText()
                updateSessionIds(session, sid, null)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.RotateSession(sid))
                }
            }
            "upstream_closed" -> {
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.UpstreamClosed)
                }
                session.closeSocket(abort = false)
            }
            "idle" -> {
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Idle)
                }
                session.closeSocket(abort = false)
            }
            "interrupt" -> {
                stopPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Interrupt)
                }
            }
            "error" -> {
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Error(dataEl.asText() ?: "语音出错"))
                }
                session.closeSocket(abort = false)
            }
            else -> Unit
        }
    }

    // ---------------- 分模型备用 ----------------

    private fun runPipelineTurn(session: TurnSession) {
        val pcm = synchronized(session.pcmBuffer) {
            session.pcmBuffer.toByteArray().also { session.pcmBuffer.reset() }
        }
        if (pcm.isEmpty()) {
            if (session.isCurrent()) {
                _events.tryEmit(VoiceEvent.Error("没有录到声音"))
                finishPlaybackFor(session)
            }
            return
        }

        session.pipelineJob?.cancel()
        session.pipelineJob = scope.launch {
            try {
                val wav = PcmRecorder.encodeWav(pcm, PcmRecorder.SAMPLE_RATE)
                val text = transcribe(wav)
                if (!session.isCurrent()) return@launch
                if (text.isBlank()) {
                    _events.tryEmit(VoiceEvent.Error("没有听清"))
                    finishPlaybackFor(session)
                    return@launch
                }
                _events.tryEmit(VoiceEvent.UserText(text))

                val turnId = UUID.randomUUID().toString()
                updateSessionIds(session, null, turnId)
                val request = VoiceRequest(text = text, sessionId = session.sessionId, turnId = turnId)
                val body = http.encodeRequest(VoiceRequest.serializer(), request)
                http.streamSse("/api/voice/turn", body).collect { raw ->
                    if (!session.isCurrent()) throw CancellationException("Turn session superseded")
                    handlePipelineEvent(session, raw)
                }
                if (session.isCurrent()) {
                    finishPlaybackFor(session)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Error(e.message ?: "语音失败"))
                    finishPlaybackFor(session)
                }
            }
        }
    }

    private fun handlePipelineEvent(session: TurnSession, raw: SseRawEvent) {
        if (!session.isCurrent()) return
        val event = raw.event ?: return
        val obj = runCatching { json.parseToJsonElement(raw.data).jsonObject }.getOrNull()
        when (event) {
            "audio" -> playAudio(session, obj?.get("pcm")?.asText())
            "text" -> {
                val text = obj?.get("full")?.asText()?.takeIf { it.isNotEmpty() }
                    ?: obj?.get("delta")?.asText()
                if (!text.isNullOrEmpty()) _events.tryEmit(VoiceEvent.Text(text))
            }
            "done" -> {
                val sid = obj?.get("session_id")?.asText() ?: session.sessionId
                val tid = obj?.get("turn_id")?.asText() ?: session.turnId
                updateSessionIds(session, sid, tid)
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Done(sid, tid))
                }
            }
            "error" -> {
                val message = obj?.get("message")?.asText() ?: "语音出错"
                finishPlaybackFor(session)
                if (session.isCurrent()) {
                    _events.tryEmit(VoiceEvent.Error(message))
                }
            }
            else -> Unit
        }
    }

    private suspend fun transcribe(wav: ByteArray): String = withContext(Dispatchers.IO) {
        val base = ApiClientFactory.normalizeBaseUrl(baseUrlProvider.baseUrl())
        val url = ("$base/api/voice/asr").toHttpUrlOrNull()
            ?: throw ApiException(0, "invalid_base_url", "服务器地址无效：$base")
        val request = Request.Builder()
            .url(url)
            .post(wav.toRequestBody(AUDIO_WAV))
            .build()
        asrClient.newCall(request).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                throw ApiException(response.code, null, body.ifBlank { "识别失败" })
            }
            val obj = runCatching { json.parseToJsonElement(body).jsonObject }.getOrNull()
            obj?.get("text")?.asText().orEmpty()
        }
    }

    // ---------------- 内部工具 ----------------

    private fun updateSessionIds(session: TurnSession, sid: String?, tid: String?) {
        if (!session.isCurrent()) return
        if (sid != null) {
            session.sessionId = sid
            lastSessionId = sid
        }
        if (tid != null) {
            session.turnId = tid
            lastTurnId = tid
        }
    }

    private fun playAudio(session: TurnSession, base64: String?) {
        if (!session.isCurrent() || base64.isNullOrEmpty()) return
        val pcm = decodeBase64(base64) ?: return
        if (pcm.isEmpty()) return
        enqueuePlaybackFor(session, pcm)
    }

    /** 在 [playbackLock] 下原子校验活跃回合、认领共享播放器并入队音频帧。 */
    private fun enqueuePlaybackFor(session: TurnSession, pcm: ByteArray) {
        synchronized(playbackLock) {
            if (!session.isCurrent()) return
            playbackOwner = session
            if (!session.serviceStarted) {
                session.serviceStarted = true
                playbackController?.begin(session.sessionId, session.turnId)
            }
            session.turnPlayer.enqueue(pcm)
        }
    }

    /** 仅当 [session] 持有共享播放器所有权时，通知自然排空尾音。 */
    private fun finishPlaybackFor(session: TurnSession) {
        synchronized(playbackLock) {
            if (playbackOwner !== session) return
            session.turnPlayer.finish()
        }
    }

    /** 仅当 [session] 持有共享播放器所有权时，立即打断清空播放器与前台保活状态。 */
    private fun stopPlaybackFor(session: TurnSession) {
        synchronized(playbackLock) {
            if (playbackOwner !== session) return
            playbackOwner = null
            session.turnPlayer.stopAndFlush()
            session.serviceStarted = false
            playbackController?.finish()
        }
    }

    /** 仅当 [session] 仍是所有者时释放所有权引用（不强停新回合）。 */
    private fun releasePlaybackOwner(session: TurnSession) {
        synchronized(playbackLock) {
            if (playbackOwner === session) {
                playbackOwner = null
            }
        }
    }

    /** 在回合切换/全局取消/打断时于 [playbackLock] 下原子重置共享播放器与所有权。 */
    private fun forceResetPlayback() {
        synchronized(playbackLock) {
            val prevOwner = playbackOwner
            playbackOwner = null
            player.stopAndFlush()
            if (prevOwner != null) {
                prevOwner.serviceStarted = false
            }
            playbackController?.finish()
        }
    }

    private fun decodeBase64(value: String): ByteArray? = try {
        Base64.getDecoder().decode(value)
    } catch (_: IllegalArgumentException) {
        null
    }

    private fun buildRealtimeUrl(base: String, sessionId: String?): HttpUrl? {
        if (base.isEmpty()) return null
        val httpUrl = ("$base/api/voice/realtime").toHttpUrlOrNull() ?: return null
        val builder = httpUrl.newBuilder()
        if (!sessionId.isNullOrBlank()) builder.addQueryParameter("session", sessionId)
        return builder.build()
    }

    private fun isRealtime(): Boolean = voiceMode == MODE_REALTIME

    private fun JsonElement?.asText(): String? = when (this) {
        null -> null
        is JsonPrimitive -> contentOrNull
        else -> toString()
    }

    companion object {
        const val MODE_REALTIME: String = "realtime"

        /** 上行音频帧队列上限：16 帧 × ~100ms ≈ 1.6s，超出时丢弃最旧帧保实时性。 */
        internal const val AUDIO_CHANNEL_CAPACITY: Int = 16

        private const val NORMAL_CLOSURE = 1000

        private val AUDIO_WAV = "audio/wav".toMediaType()
    }
}
