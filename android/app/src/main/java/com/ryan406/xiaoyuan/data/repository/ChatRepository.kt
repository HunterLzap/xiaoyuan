package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.ApprovalDecisionRequest
import com.ryan406.xiaoyuan.data.model.ApprovalInfo
import com.ryan406.xiaoyuan.data.model.ChatCancelRequest
import com.ryan406.xiaoyuan.data.model.ChatRequest
import com.ryan406.xiaoyuan.data.model.ChatResponse
import com.ryan406.xiaoyuan.data.model.ChatStreamEvent
import com.ryan406.xiaoyuan.data.model.SseErrorEvent
import com.ryan406.xiaoyuan.data.model.SseSessionEvent
import com.ryan406.xiaoyuan.data.model.SseTextEvent
import com.ryan406.xiaoyuan.data.model.SseToolEvent
import com.ryan406.xiaoyuan.data.model.VoiceStopRequest
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * 对话与审批仓库。
 *
 * 审批闭环：批准（approve / approve_desktop_lease）在 2xx 返回后，必须自动续发一条
 * `{"message":"确认执行","session_id":...}` 的对话流。见 [decideAndMaybeResume]。
 */
class ChatRepository(private val http: HttpSupport) {

    private val json = http.json

    /** SSE 流式对话：把解析后的事件以 Flow 推送。 */
    fun streamChat(request: ChatRequest): Flow<ChatStreamEvent> = flow {
        val body = http.encodeRequest(ChatRequest.serializer(), request)
        http.streamSse("/chat/stream", body).collect { raw ->
            val decoded = decodeEvent(raw)
            if (decoded != null) emit(decoded)
        }
    }

    /** 非流式对话（POST /chat）。 */
    suspend fun chat(request: ChatRequest): ChatResponse {
        val body = http.encodeRequest(ChatRequest.serializer(), request)
        return json.decodeFromString(ChatResponse.serializer(), http.sendJson("POST", "/chat", body))
    }

    /** 提交审批决策，返回更新后的审批信息。 */
    suspend fun decideApproval(approvalId: String, request: ApprovalDecisionRequest): ApprovalInfo {
        val body = http.encodeRequest(ApprovalDecisionRequest.serializer(), request)
        val text = http.sendJson("POST", "/api/approvals/$approvalId", body)
        return json.decodeFromString(ApprovalInfo.serializer(), text)
    }

    /** 批准后自动续发“确认执行”的对话流（对应后端 app.js 的闭环行为）。 */
    fun resumeAfterApproval(sessionId: String?): Flow<ChatStreamEvent> =
        streamChat(ChatRequest(message = CONFIRM_EXECUTION_MESSAGE, sessionId = sessionId))

    /**
     * 一步完成审批 + 条件续发：
     * - decision 为 approve / approve_desktop_lease 且 2xx 成功 → 自动续发“确认执行”；
     * - decision 为 deny → 不续发。
     */
    fun decideAndMaybeResume(
        approvalId: String,
        decision: String,
        sessionId: String?,
    ): Flow<ChatStreamEvent> = flow {
        decideApproval(approvalId, ApprovalDecisionRequest(decision = decision, sessionId = sessionId))
        if (decision == ApprovalDecisionRequest.APPROVE ||
            decision == ApprovalDecisionRequest.APPROVE_DESKTOP_LEASE
        ) {
            emitAll(resumeAfterApproval(sessionId))
        }
    }

    /** POST /chat/cancel，返回是否实际停止了当前回合。 */
    suspend fun cancelTurn(request: ChatCancelRequest): Boolean {
        val body = http.encodeRequest(ChatCancelRequest.serializer(), request)
        val text = http.sendJson("POST", "/chat/cancel", body)
        return json.parseToJsonElement(text).jsonObject["stopped"]?.jsonPrimitive?.booleanOrNull ?: false
    }

    /** POST /api/voice/stop，返回是否实际停止了当前回合。 */
    suspend fun stopVoice(request: VoiceStopRequest): Boolean {
        val body = http.encodeRequest(VoiceStopRequest.serializer(), request)
        val text = http.sendJson("POST", "/api/voice/stop", body)
        return json.parseToJsonElement(text).jsonObject["stopped"]?.jsonPrimitive?.booleanOrNull ?: false
    }

    private fun decodeEvent(raw: SseRawEvent): ChatStreamEvent? = runCatching {
        when (raw.event) {
            "session" -> ChatStreamEvent.Session(json.decodeFromString(SseSessionEvent.serializer(), raw.data))
            "tool" -> ChatStreamEvent.Tool(json.decodeFromString(SseToolEvent.serializer(), raw.data))
            "text" -> ChatStreamEvent.Text(json.decodeFromString(SseTextEvent.serializer(), raw.data))
            "done" -> ChatStreamEvent.Done(json.decodeFromString(ChatResponse.serializer(), raw.data))
            "error" -> ChatStreamEvent.Error(json.decodeFromString(SseErrorEvent.serializer(), raw.data))
            else -> null
        }
    }.getOrNull()

    companion object {
        /** 批准后自动续发的固定文本。 */
        const val CONFIRM_EXECUTION_MESSAGE = "确认执行"
    }
}
