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

/**
 * 对讲机语音回合客户端（仅按住说话，无常驻开麦）。
 *
 * 两种模式：
 * - **实时主线**（[voiceMode] == [MODE_REALTIME]）：连接 `<baseUrl>/api/voice/realtime[?session=]`，
 *   握手注入 `Origin`；按住期间上行 `<=16384` 偶数长度 PCM 二进制帧，松手发送文本帧 `"finish"`；
 *   解析 `{type,data}` 下行事件，`audio` 的 Base64 PCM（24kHz）解码后喂 [PcmStreamPlayer]。
 * - **分模型备用**（[voiceMode] != [MODE_REALTIME]）：录音累计 PCM → 44 字节头 WAV →
 *   `POST /api/voice/asr`（raw `audio/wav`）取 `text` → `POST /api/voice/turn`
 *   （严格 `VoiceRequest(text, session_id, turn_id)`）消费 SSE，`audio` 的 `pcm` 字段 Base64 解码播报。
 *
 * 即时打断 [interruptAndStop]：停录音、清空播放、关闭 WS/SSE，并在已获得 session/turn 时并发调用
 * `POST /api/voice/stop`。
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

    private sealed interface Outbound {
        class Bytes(val data: ByteArray) : Outbound
        object Finish : Outbound
    }

    private val frameLock = Any()
    private var outgoing: Channel<Outbound> = Channel(Channel.UNLIMITED)
    private var senderJob: Job? = null
    private var socketDeferred: CompletableDeferred<WebSocket>? = null

    @Volatile
    private var webSocket: WebSocket? = null

    private var pipelineJob: Job? = null
    private val pcmBuffer = ByteArrayOutputStream()

    @Volatile
    private var recording: Boolean = false

    @Volatile
    private var serviceStarted: Boolean = false

    @Volatile
    private var currentSessionId: String? = null

    @Volatile
    private var currentTurnId: String? = null

    /** 当前会话 id（可能由服务端 ready/done 回填）。 */
    val sessionId: String? get() = currentSessionId

    /** 当前回合 id（用于打断接口）。 */
    val turnId: String? get() = currentTurnId

    init {
        player.onPlaybackCompleted = {
            serviceStarted = false
            playbackController?.finish()
            onPlaybackCompleted?.invoke()
        }
    }

    /** 注入前台保活控制器（用于锁屏/切后台续播）；传 null 取消。 */
    fun setPlaybackController(controller: PlaybackForegroundController?) {
        playbackController = controller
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
        if (recording) return false
        // 开始新一轮前先彻底中止残留的播报、旧 WebSocket 与分模型任务，防止边播边录或连接泄漏
        pipelineJob?.cancel()
        pipelineJob = null
        closeSocket()
        player.stopAndFlush()
        serviceStarted = false
        playbackController?.finish()

        currentSessionId = sessionId
        currentTurnId = null
        val realtime = isRealtime()

        if (realtime) {
            openRealtimeSocket(sessionId)
        } else {
            synchronized(pcmBuffer) { pcmBuffer.reset() }
        }

        val started = recorder.start { frame -> onRecordedFrame(frame, realtime) }
        recording = started
        if (!started && realtime) closeSocket()
        return started
    }

    /** 松手结束：实时模式发送 `"finish"`；分模型模式走 ASR + turn SSE。 */
    fun finishPushToTalk() {
        if (!recording) return
        recording = false
        recorder.stop()
        if (isRealtime()) {
            synchronized(frameLock) {
                outgoing.trySend(Outbound.Finish)
                outgoing.close()
            }
        } else {
            runPipelineTurn()
        }
    }

    /** 上滑取消：立即静默丢弃本次上行、关闭连接并停止播放。 */
    fun cancelPushToTalk() {
        if (recording) {
            recording = false
            recorder.stop()
        }
        synchronized(frameLock) { outgoing.close() }
        pipelineJob?.cancel()
        pipelineJob = null
        closeSocket()
        player.stopAndFlush()
        serviceStarted = false
        playbackController?.finish()
        synchronized(pcmBuffer) { pcmBuffer.reset() }
    }

    /** 即时打断：停录音、清空播放、关闭连接，并在已知 session/turn 时并发调用停止接口。 */
    fun interruptAndStop() {
        if (recording) {
            recording = false
            recorder.stop()
        }
        synchronized(frameLock) { outgoing.close() }
        pipelineJob?.cancel()
        pipelineJob = null
        closeSocket()
        player.stopAndFlush()
        serviceStarted = false
        playbackController?.finish()

        val sid = currentSessionId
        val tid = currentTurnId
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

    private fun openRealtimeSocket(sessionId: String?) {
        synchronized(frameLock) {
            senderJob?.cancel()
            senderJob = null
            outgoing = Channel(Channel.UNLIMITED)
        }
        val channel = synchronized(frameLock) { outgoing }

        senderJob = scope.launch {
            val failureReported = AtomicBoolean(false)
            try {
                val base = ApiClientFactory.normalizeBaseUrl(baseUrlProvider.baseUrl())
                val url = buildRealtimeUrl(base, sessionId)
                if (url == null) {
                    _events.tryEmit(VoiceEvent.Error("服务器地址无效"))
                    return@launch
                }
                val deferred = CompletableDeferred<WebSocket>()
                socketDeferred = deferred

                val request = Request.Builder()
                    .url(url)
                    .header("Origin", ApiClientFactory.deriveOrigin(base))
                    .build()

                val listener = object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        if (!deferred.isCompleted) deferred.complete(webSocket)
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        handleRealtimeMessage(text)
                    }

                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        if (!deferred.isCompleted) deferred.completeExceptionally(t)
                        if (failureReported.compareAndSet(false, true)) {
                            _events.tryEmit(VoiceEvent.Error(t.message ?: "语音连接失败"))
                        }
                        player.finish()
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        player.finish()
                    }
                }

                webSocket = client.newWebSocket(request, listener)
                val ws = deferred.await()
                for (message in channel) {
                    when (message) {
                        is Outbound.Bytes -> ws.send(message.data.toByteString())
                        Outbound.Finish -> ws.send("finish")
                    }
                }
            } catch (e: CancellationException) {
                try {
                    webSocket?.cancel()
                } catch (_: Exception) {
                    // ignore
                }
                throw e
            } catch (e: Exception) {
                if (failureReported.compareAndSet(false, true)) {
                    _events.tryEmit(VoiceEvent.Error(e.message ?: "语音连接失败"))
                }
            }
        }
    }

    private fun onRecordedFrame(frame: ByteArray, realtime: Boolean) {
        if (realtime) {
            synchronized(frameLock) { outgoing.trySend(Outbound.Bytes(frame)) }
        } else {
            synchronized(pcmBuffer) { pcmBuffer.write(frame) }
        }
    }

    private fun handleRealtimeMessage(text: String) {
        val obj = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return
        val type = obj["type"]?.jsonPrimitive?.contentOrNull ?: return
        val dataEl = obj["data"]

        when (type) {
            "ready" -> {
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText() ?: currentSessionId
                val tid = dataObj?.get("turn_id")?.asText()
                if (sid != null) currentSessionId = sid
                if (tid != null) currentTurnId = tid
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
            "audio" -> playAudio(dataEl.asText())
            "notice" -> _events.tryEmit(VoiceEvent.Notice(dataEl.asText().orEmpty()))
            "next" -> {
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText()
                val tid = dataObj?.get("turn_id")?.asText()
                if (sid != null) currentSessionId = sid
                if (tid != null) currentTurnId = tid
            }
            "done" -> {
                val dataObj = dataEl as? JsonObject
                val sid = dataObj?.get("session_id")?.asText() ?: currentSessionId
                val tid = dataObj?.get("turn_id")?.asText() ?: currentTurnId
                currentSessionId = sid ?: currentSessionId
                currentTurnId = tid ?: currentTurnId
                player.finish()
                _events.tryEmit(VoiceEvent.Done(sid, tid))
                closeSocket()
            }
            "rotate_session" -> {
                val sid = (dataEl as? JsonObject)?.get("session_id")?.asText()
                if (sid != null) currentSessionId = sid
                _events.tryEmit(VoiceEvent.RotateSession(sid))
            }
            "upstream_closed" -> {
                player.finish()
                _events.tryEmit(VoiceEvent.UpstreamClosed)
                closeSocket()
            }
            "idle" -> {
                player.finish()
                _events.tryEmit(VoiceEvent.Idle)
                closeSocket()
            }
            "interrupt" -> {
                player.stopAndFlush()
                serviceStarted = false
                playbackController?.finish()
                _events.tryEmit(VoiceEvent.Interrupt)
            }
            "error" -> {
                player.finish()
                _events.tryEmit(VoiceEvent.Error(dataEl.asText() ?: "语音出错"))
                closeSocket()
            }
            else -> Unit
        }
    }

    // ---------------- 分模型备用 ----------------

    private fun runPipelineTurn() {
        val pcm = synchronized(pcmBuffer) {
            pcmBuffer.toByteArray().also { pcmBuffer.reset() }
        }
        if (pcm.isEmpty()) {
            _events.tryEmit(VoiceEvent.Error("没有录到声音"))
            player.finish()
            return
        }

        pipelineJob?.cancel()
        pipelineJob = scope.launch {
            try {
                val wav = PcmRecorder.encodeWav(pcm, PcmRecorder.SAMPLE_RATE)
                val text = transcribe(wav)
                if (text.isBlank()) {
                    _events.tryEmit(VoiceEvent.Error("没有听清"))
                    player.finish()
                    return@launch
                }
                _events.tryEmit(VoiceEvent.UserText(text))

                val turnId = UUID.randomUUID().toString()
                currentTurnId = turnId
                val request = VoiceRequest(text = text, sessionId = currentSessionId, turnId = turnId)
                val body = http.encodeRequest(VoiceRequest.serializer(), request)
                http.streamSse("/api/voice/turn", body).collect { raw -> handlePipelineEvent(raw) }
                player.finish()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.tryEmit(VoiceEvent.Error(e.message ?: "语音失败"))
                player.finish()
            }
        }
    }

    private fun handlePipelineEvent(raw: SseRawEvent) {
        val event = raw.event ?: return
        val obj = runCatching { json.parseToJsonElement(raw.data).jsonObject }.getOrNull()
        when (event) {
            "audio" -> playAudio(obj?.get("pcm")?.asText())
            "text" -> {
                val text = obj?.get("full")?.asText()?.takeIf { it.isNotEmpty() }
                    ?: obj?.get("delta")?.asText()
                if (!text.isNullOrEmpty()) _events.tryEmit(VoiceEvent.Text(text))
            }
            "done" -> {
                val sid = obj?.get("session_id")?.asText() ?: currentSessionId
                val tid = obj?.get("turn_id")?.asText() ?: currentTurnId
                currentSessionId = sid ?: currentSessionId
                currentTurnId = tid ?: currentTurnId
                player.finish()
                _events.tryEmit(VoiceEvent.Done(sid, tid))
            }
            "error" -> {
                val message = obj?.get("message")?.asText() ?: "语音出错"
                player.finish()
                _events.tryEmit(VoiceEvent.Error(message))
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

    private fun playAudio(base64: String?) {
        if (base64.isNullOrEmpty()) return
        val pcm = decodeBase64(base64) ?: return
        if (pcm.isEmpty()) return
        ensureService()
        player.enqueue(pcm)
    }

    private fun ensureService() {
        if (!serviceStarted) {
            serviceStarted = true
            playbackController?.begin(currentSessionId, currentTurnId)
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

    private fun closeSocket() {
        val ws = webSocket
        webSocket = null
        try {
            ws?.close(NORMAL_CLOSURE, null)
        } catch (_: Exception) {
            // ignore
        }
        socketDeferred?.let { if (!it.isCompleted) it.cancel() }
        socketDeferred = null
        senderJob?.cancel()
        senderJob = null
    }

    private fun isRealtime(): Boolean = voiceMode == MODE_REALTIME

    private fun JsonElement?.asText(): String? = when (this) {
        null -> null
        is JsonPrimitive -> contentOrNull
        else -> toString()
    }

    companion object {
        const val MODE_REALTIME: String = "realtime"

        private const val NORMAL_CLOSURE = 1000

        private val AUDIO_WAV = "audio/wav".toMediaType()
    }
}
