package com.ryan406.xiaoyuan.ui.chat

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.ryan406.xiaoyuan.AuthGateState
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.data.model.ApprovalDecisionRequest
import com.ryan406.xiaoyuan.data.model.ChatCancelRequest
import com.ryan406.xiaoyuan.data.model.ChatRequest
import com.ryan406.xiaoyuan.data.model.ChatStreamEvent
import com.ryan406.xiaoyuan.data.model.SseToolEvent
import com.ryan406.xiaoyuan.data.model.TranscriptMessage
import com.ryan406.xiaoyuan.data.repository.ApiException
import com.ryan406.xiaoyuan.data.repository.ChatRepository
import com.ryan406.xiaoyuan.voice.VoiceEvent
import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.UUID

/**
 * 对话主屏状态持有者：串联文字流式对话、审批闭环、一键停止、对讲机语音与后台续播。
 */
class ChatViewModel(private val container: XiaoyuanAppContainer) : ViewModel() {

    private val prefs = container.preferences
    private val repos = container.repositories
    private val voice = container.voice
    private val player = container.player

    private val _state = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = _state.asStateFlow()

    /** 录音实时音量，供按住说话波形使用。 */
    val amplitude: StateFlow<Float> = voice.amplitude

    private var chatJob: Job? = null
    private var voiceAssistantId: String? = null
    private var observedEpoch: Int = container.sessionEpoch.value
    private var needsReloadOnAuth: Boolean = false

    init {
        loadInitialData()
        viewModelScope.launch { voice.events.collect { handleVoiceEvent(it) } }
        viewModelScope.launch {
            player.isPlaying.collect { playing -> _state.update { it.copy(isPlaying = playing) } }
        }
        viewModelScope.launch {
            container.sessionEpoch.collect { epoch ->
                if (epoch != observedEpoch) {
                    observedEpoch = epoch
                    resetForSessionChange()
                    if (container.authState.value == AuthGateState.AUTHENTICATED) {
                        needsReloadOnAuth = false
                        loadInitialData()
                    } else {
                        needsReloadOnAuth = true
                    }
                }
            }
        }
        viewModelScope.launch {
            container.authState.collect { auth ->
                if (auth == AuthGateState.AUTHENTICATED && needsReloadOnAuth) {
                    needsReloadOnAuth = false
                    loadInitialData()
                }
            }
        }
    }

    private fun loadInitialData() {
        viewModelScope.launch { loadSessionsAndRestoreLast() }
        viewModelScope.launch { loadHealth() }
        viewModelScope.launch { syncVoiceMode() }
    }

    private fun resetForSessionChange() {
        chatJob?.cancel()
        chatJob = null
        voiceAssistantId = null
        _state.value = ChatUiState(isPlaying = player.isPlaying.value)
    }

    private suspend fun syncVoiceMode() {
        runCatching { repos.settings.getSettings() }
            .onSuccess { settings ->
                voice.voiceMode = settings.voiceMode?.takeIf { it.isNotBlank() } ?: VoiceTurnClient.MODE_REALTIME
            }
    }

    // ---------------- 会话 ----------------

    fun refreshSessions() {
        viewModelScope.launch { loadSessions() }
    }

    private suspend fun loadSessionsAndRestoreLast() {
        val list = runCatching { repos.sessions.listSessions(limit = 50) }.getOrNull() ?: return
        _state.update { it.copy(sessions = list) }
        if (_state.value.currentSessionId == null && _state.value.messages.isEmpty()) {
            val savedId = runCatching { prefs.lastSessionId.first() }.getOrNull()
            if (!savedId.isNullOrBlank() && list.any { it.sessionId == savedId }) {
                openSession(savedId)
            }
        }
    }

    private suspend fun loadSessions() {
        runCatching { repos.sessions.listSessions(limit = 50) }
            .onSuccess { list -> _state.update { it.copy(sessions = list) } }
    }

    private suspend fun loadHealth() {
        runCatching { repos.devices.health() }
            .onSuccess { health ->
                val online = health.desktopNodes.firstOrNull { it.online }
                _state.update { it.copy(onlineNode = online) }
            }
    }

    fun newChat() {
        _state.update { it.copy(currentSessionId = null, currentTurnId = null, messages = emptyList()) }
        viewModelScope.launch { prefs.setLastSessionId(null) }
    }

    fun openSession(sessionId: String) {
        if (sessionId == _state.value.currentSessionId) return
        _state.update { it.copy(currentSessionId = sessionId, messages = emptyList()) }
        viewModelScope.launch {
            prefs.setLastSessionId(sessionId)
            runCatching { repos.sessions.getSession(sessionId) }
                .onSuccess { detail ->
                    _state.update { it.copy(messages = detail.messages.map { m -> m.toUiMessage() }) }
                }
                .onFailure { e -> _state.update { it.copy(error = friendly(e)) } }
        }
    }

    fun renameSession(sessionId: String, title: String) {
        val trimmed = title.trim()
        if (trimmed.isEmpty()) return
        viewModelScope.launch {
            runCatching { repos.sessions.renameSession(sessionId, trimmed) }
                .onSuccess { loadSessions() }
                .onFailure { e -> _state.update { it.copy(error = friendly(e)) } }
        }
    }

    fun deleteSession(sessionId: String) {
        viewModelScope.launch {
            runCatching { repos.sessions.deleteSession(sessionId) }
                .onSuccess {
                    if (_state.value.currentSessionId == sessionId) newChat()
                    loadSessions()
                }
                .onFailure { e -> _state.update { it.copy(error = friendly(e)) } }
        }
    }

    // ---------------- 文字对话 ----------------

    fun sendText(text: String) {
        val trimmed = text.trim()
        if (trimmed.isEmpty() || _state.value.isSending) return
        addMessage(ChatMessage(id = UUID.randomUUID().toString(), role = ChatRole.USER, text = trimmed))
        val assistantId = UUID.randomUUID().toString()
        addMessage(ChatMessage(id = assistantId, role = ChatRole.ASSISTANT, streaming = true))
        _state.update { it.copy(isSending = true) }

        chatJob = viewModelScope.launch {
            try {
                repos.chat.streamChat(
                    ChatRequest(message = trimmed, sessionId = _state.value.currentSessionId, useM5stack = false),
                ).collect { event -> handleChatEvent(event, assistantId) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                failAssistant(assistantId, e)
            } finally {
                finishStreaming(assistantId)
            }
        }
    }

    private fun handleChatEvent(event: ChatStreamEvent, assistantId: String) {
        when (event) {
            is ChatStreamEvent.Session -> {
                val sid = event.data.sessionId
                val tid = event.data.turnId
                _state.update {
                    it.copy(
                        currentSessionId = sid ?: it.currentSessionId,
                        currentTurnId = tid ?: it.currentTurnId,
                    )
                }
                if (sid != null) viewModelScope.launch { prefs.setLastSessionId(sid) }
            }

            is ChatStreamEvent.Tool -> handleToolEvent(event.data, assistantId)

            is ChatStreamEvent.Text -> {
                val full = event.data.full
                val delta = event.data.delta
                updateMessage(assistantId) { msg ->
                    val newText = when {
                        !full.isNullOrEmpty() -> full
                        !delta.isNullOrEmpty() -> msg.text + delta
                        else -> msg.text
                    }
                    msg.copy(text = newText)
                }
            }

            is ChatStreamEvent.Done -> {
                val d = event.data
                updateMessage(assistantId) { msg ->
                    msg.copy(
                        streaming = false,
                        text = if (msg.text.isBlank()) d.reply.orEmpty() else msg.text,
                        detail = MessageDetail(
                            waitMs = d.firstResponseMs ?: d.firstMs ?: d.ms ?: d.elapsedMs,
                            model = d.model ?: msg.detail?.model,
                            source = d.provider ?: msg.detail?.source,
                            promptTokens = d.usage?.promptTokens ?: msg.detail?.promptTokens,
                            completionTokens = d.usage?.completionTokens ?: msg.detail?.completionTokens,
                        ),
                    )
                }
                val sid = d.sessionId
                if (sid != null) {
                    _state.update { it.copy(currentSessionId = sid) }
                    viewModelScope.launch { prefs.setLastSessionId(sid) }
                }
            }

            is ChatStreamEvent.Error -> {
                val message = event.data.message ?: "出错了"
                updateMessage(assistantId) { it.copy(streaming = false, error = message) }
                _state.update { it.copy(error = message) }
            }
        }
    }

    private fun handleToolEvent(d: SseToolEvent, assistantId: String) {
        val toolLabel = d.toolName
        val approvalId = d.approvalId
        val isPending = (d.status == "pending" || d.status == "blocked") && !approvalId.isNullOrBlank()
        _state.update { it.copy(isTaskRunning = true) }

        updateMessage(assistantId) { msg ->
            val stepId = d.callId ?: toolLabel ?: UUID.randomUUID().toString()
            val steps = msg.toolSteps.toMutableList()
            val index = steps.indexOfFirst { it.id == stepId }
            val step = ToolStep(
                id = stepId,
                label = toolLabel ?: "步骤",
                detail = d.detail,
                elapsedMs = d.elapsedMs,
                status = d.status,
            )
            if (index >= 0) steps[index] = step else steps.add(step)

            val approval = if (isPending) {
                ApprovalUi(
                    approvalId = approvalId!!,
                    toolLabel = toolLabel,
                    summary = d.summary ?: d.detail,
                    target = d.previewImageUrl, // 目标描述由 UI 结合在线节点补齐
                    status = ApprovalStatus.PENDING,
                )
            } else {
                msg.approval
            }
            msg.copy(toolSteps = steps, approval = approval)
        }
    }

    /** 审批决策：拒绝真正上报后端；批准/免问严格调用 decideAndMaybeResume 自动续发「确认执行」。 */
    fun decideApproval(assistantMessageId: String, decision: String) {
        val message = _state.value.messages.firstOrNull { it.id == assistantMessageId } ?: return
        val approval = message.approval ?: return
        if (approval.status != ApprovalStatus.PENDING) return
        val newStatus = when (decision) {
            ApprovalDecisionRequest.DENY -> ApprovalStatus.REJECTED
            ApprovalDecisionRequest.APPROVE_DESKTOP_LEASE -> ApprovalStatus.LEASE
            else -> ApprovalStatus.APPROVED
        }
        updateMessage(assistantMessageId) { it.copy(approval = it.approval?.copy(status = newStatus)) }
        val sid = _state.value.currentSessionId
        if (decision == ApprovalDecisionRequest.DENY) {
            viewModelScope.launch {
                runCatching {
                    repos.chat.decideApproval(
                        approval.approvalId,
                        ApprovalDecisionRequest(decision = ApprovalDecisionRequest.DENY, sessionId = sid),
                    )
                }.onFailure { e ->
                    updateMessage(assistantMessageId) { it.copy(approval = it.approval?.copy(status = ApprovalStatus.PENDING)) }
                    _state.update { it.copy(error = friendly(e)) }
                }
            }
            return
        }

        if (_state.value.isSending) {
            chatJob?.cancel()
            chatJob = null
        }

        addMessage(
            ChatMessage(
                id = UUID.randomUUID().toString(),
                role = ChatRole.USER,
                text = ChatRepository.CONFIRM_EXECUTION_MESSAGE,
            ),
        )
        val assistantId = UUID.randomUUID().toString()
        addMessage(ChatMessage(id = assistantId, role = ChatRole.ASSISTANT, streaming = true))
        _state.update { it.copy(isSending = true, isTaskRunning = true) }

        chatJob = viewModelScope.launch {
            try {
                repos.chat.decideAndMaybeResume(approval.approvalId, decision, sid)
                    .collect { event -> handleChatEvent(event, assistantId) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                failAssistant(assistantId, e)
            } finally {
                finishStreaming(assistantId)
            }
        }
    }

    /** 一键停止：取消对话回合 + 立即打断语音播放。 */
    fun cancelTask() {
        chatJob?.cancel()
        chatJob = null
        _state.update { st ->
            st.copy(
                isSending = false,
                isTaskRunning = false,
                messages = st.messages.map { msg ->
                    val stopped = if (msg.approval?.status == ApprovalStatus.PENDING) {
                        msg.copy(approval = msg.approval.copy(status = ApprovalStatus.STOPPED))
                    } else {
                        msg
                    }
                    if (stopped.streaming) stopped.copy(streaming = false) else stopped
                },
            )
        }
        val sid = _state.value.currentSessionId
        val tid = _state.value.currentTurnId
        if (sid != null) {
            viewModelScope.launch { runCatching { repos.chat.cancelTurn(ChatCancelRequest(sid, tid)) } }
        }
        voice.interruptAndStop()
        addMessage(ChatMessage(id = UUID.randomUUID().toString(), role = ChatRole.ASSISTANT, text = "已停止当前任务。"))
    }

    fun interruptVoice() {
        voice.interruptAndStop()
    }

    // ---------------- 对讲机语音 ----------------

    fun startPushToTalk(): Boolean = voice.startPushToTalk(_state.value.currentSessionId)

    fun finishPushToTalk() = voice.finishPushToTalk()

    fun cancelPushToTalk() = voice.cancelPushToTalk()

    private fun handleVoiceEvent(event: VoiceEvent) {
        when (event) {
            is VoiceEvent.Ready -> {
                val sid = event.sessionId
                val tid = event.turnId
                _state.update {
                    it.copy(
                        currentSessionId = sid ?: it.currentSessionId,
                        currentTurnId = tid ?: it.currentTurnId,
                    )
                }
                if (sid != null) viewModelScope.launch { prefs.setLastSessionId(sid) }
            }

            is VoiceEvent.UserText -> {
                if (event.text.isNotBlank()) {
                    addMessage(ChatMessage(id = UUID.randomUUID().toString(), role = ChatRole.USER, text = event.text))
                    voiceAssistantId = null
                }
            }

            is VoiceEvent.Tool -> {
                var id = voiceAssistantId
                if (id == null) {
                    id = UUID.randomUUID().toString()
                    voiceAssistantId = id
                    addMessage(ChatMessage(id = id, role = ChatRole.ASSISTANT, streaming = true))
                }
                handleToolEvent(event.data, id)
            }

            is VoiceEvent.Text -> {
                var id = voiceAssistantId
                if (id == null) {
                    id = UUID.randomUUID().toString()
                    voiceAssistantId = id
                    addMessage(ChatMessage(id = id, role = ChatRole.ASSISTANT, streaming = true))
                }
                val incoming = event.text
                updateMessage(id) { msg -> msg.copy(text = mergeText(msg.text, incoming)) }
            }

            is VoiceEvent.Notice -> {
                val notice = event.text.trim()
                if (notice.isNotEmpty()) {
                    val id = voiceAssistantId
                    if (id == null) {
                        addMessage(ChatMessage(id = UUID.randomUUID().toString(), role = ChatRole.ASSISTANT, text = notice))
                    } else {
                        updateMessage(id) { msg ->
                            if (msg.text.isBlank()) msg.copy(text = notice) else msg
                        }
                    }
                }
            }

            is VoiceEvent.Done -> {
                voiceAssistantId?.let { id -> updateMessage(id) { it.copy(streaming = false) } }
                voiceAssistantId = null
                _state.update { it.copy(isTaskRunning = false, currentSessionId = event.sessionId ?: it.currentSessionId) }
                event.sessionId?.let { sid -> viewModelScope.launch { prefs.setLastSessionId(sid) } }
                viewModelScope.launch { loadSessions() }
            }

            is VoiceEvent.RotateSession -> {
                val sid = event.sessionId
                if (!sid.isNullOrBlank()) {
                    _state.update { it.copy(currentSessionId = sid) }
                    viewModelScope.launch { prefs.setLastSessionId(sid) }
                }
            }

            is VoiceEvent.Interrupt, is VoiceEvent.Idle, is VoiceEvent.UpstreamClosed -> {
                voiceAssistantId?.let { id -> updateMessage(id) { it.copy(streaming = false) } }
                voiceAssistantId = null
                _state.update { it.copy(isTaskRunning = false) }
            }

            is VoiceEvent.Error -> {
                val id = voiceAssistantId
                if (id != null) {
                    updateMessage(id) { it.copy(streaming = false, error = event.message) }
                } else {
                    addMessage(
                        ChatMessage(
                            id = UUID.randomUUID().toString(),
                            role = ChatRole.ASSISTANT,
                            error = event.message,
                        ),
                    )
                }
                voiceAssistantId = null
                _state.update { it.copy(isTaskRunning = false) }
            }

            is VoiceEvent.Thinking, is VoiceEvent.Activity -> Unit
        }
    }

    private fun mergeText(current: String, incoming: String): String = when {
        incoming.isEmpty() -> current
        current.isEmpty() -> incoming
        incoming.startsWith(current) -> incoming
        current.endsWith(incoming) -> current
        else -> current + incoming
    }

    // ---------------- 内部工具 ----------------

    private fun addMessage(message: ChatMessage) {
        _state.update { it.copy(messages = it.messages + message) }
    }

    private fun updateMessage(id: String, transform: (ChatMessage) -> ChatMessage) {
        _state.update { st ->
            st.copy(messages = st.messages.map { if (it.id == id) transform(it) else it })
        }
    }

    private fun failAssistant(assistantId: String, e: Exception) {
        val message = friendly(e)
        updateMessage(assistantId) { it.copy(streaming = false, error = message) }
        _state.update { it.copy(error = message) }
    }

    private fun finishStreaming(assistantId: String) {
        updateMessage(assistantId) { it.copy(streaming = false) }
        _state.update { it.copy(isSending = false, isTaskRunning = false) }
        viewModelScope.launch { loadSessions() }
    }

    private fun friendly(e: Throwable): String =
        (e as? ApiException)?.message ?: e.message ?: "网络异常，请稍后再试"

    private fun TranscriptMessage.toUiMessage(): ChatMessage {
        val uiRole = if (role == "user") ChatRole.USER else ChatRole.ASSISTANT
        val pending = pendingApproval
        val approvalUi = if (
            uiRole == ChatRole.ASSISTANT &&
            pending?.approvalId != null &&
            (pending.status == null || pending.status == "pending" || pending.status == "blocked")
        ) {
            ApprovalUi(
                approvalId = pending.approvalId,
                toolLabel = pending.toolName,
                summary = pending.summary,
                status = ApprovalStatus.PENDING,
            )
        } else {
            null
        }
        val detail = if (uiRole == ChatRole.ASSISTANT) {
            MessageDetail(
                model = model,
                source = provider,
                promptTokens = usage?.promptTokens,
                completionTokens = usage?.completionTokens,
            )
        } else {
            null
        }
        return ChatMessage(
            id = UUID.randomUUID().toString(),
            role = uiRole,
            text = content.orEmpty(),
            approval = approvalUi,
            detail = detail,
        )
    }

    companion object {
        fun factory(container: XiaoyuanAppContainer) = viewModelFactory {
            initializer { ChatViewModel(container) }
        }
    }
}
