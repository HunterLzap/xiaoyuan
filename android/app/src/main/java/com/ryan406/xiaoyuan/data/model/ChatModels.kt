package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 请求体（严格对齐后端 extra="forbid"） ============================

/** POST /chat/stream、POST /chat 请求体（ChatRequest）。 */
@Serializable
data class ChatRequest(
    val message: String,
    @SerialName("session_id") val sessionId: String? = null,
    @SerialName("use_m5stack") val useM5stack: Boolean = false,
)

/**
 * POST /api/approvals/{approval_id} 请求体（ApprovalDecisionRequest）。
 * decision 仅允许 "approve" | "deny" | "approve_desktop_lease"；拒绝必须是 "deny"。
 */
@Serializable
data class ApprovalDecisionRequest(
    val decision: String,
    @SerialName("session_id") val sessionId: String? = null,
) {
    init {
        require(decision in DECISIONS) { "decision 必须为 approve / deny / approve_desktop_lease" }
    }

    companion object {
        const val APPROVE = "approve"
        const val DENY = "deny"
        const val APPROVE_DESKTOP_LEASE = "approve_desktop_lease"
        val DECISIONS = setOf(APPROVE, DENY, APPROVE_DESKTOP_LEASE)
    }
}

/** POST /chat/cancel 请求体（ChatCancelRequest）。 */
@Serializable
data class ChatCancelRequest(
    @SerialName("session_id") val sessionId: String,
    @SerialName("turn_id") val turnId: String? = null,
)

/** POST /api/voice/stop 请求体（VoiceStopRequest）。 */
@Serializable
data class VoiceStopRequest(
    @SerialName("session_id") val sessionId: String,
    @SerialName("turn_id") val turnId: String,
)

/** POST /api/voice/turn 请求体（VoiceRequest）。 */
@Serializable
data class VoiceRequest(
    val text: String,
    @SerialName("session_id") val sessionId: String? = null,
    @SerialName("turn_id") val turnId: String,
)

// ============================ 响应体 ============================

/** Token 用量（TokenUsage）。字段均可空，兼容缺失或扩展。 */
@Serializable
data class TokenUsage(
    @SerialName("prompt_tokens") val promptTokens: Int? = null,
    @SerialName("completion_tokens") val completionTokens: Int? = null,
    @SerialName("total_tokens") val totalTokens: Int? = null,
    @SerialName("response_count") val responseCount: Int? = null,
    @SerialName("reported_response_count") val reportedResponseCount: Int? = null,
)

/** 会话累计用量（UsageTotals）。 */
@Serializable
data class UsageTotals(
    val calls: Int = 0,
    @SerialName("successful_calls") val successfulCalls: Int = 0,
    @SerialName("failed_calls") val failedCalls: Int = 0,
    @SerialName("prompt_tokens") val promptTokens: Int = 0,
    @SerialName("completion_tokens") val completionTokens: Int = 0,
    @SerialName("total_tokens") val totalTokens: Int = 0,
    @SerialName("estimated_cost")
    @Serializable(with = LenientStringSerializer::class)
    val estimatedCost: String? = null,
)

/** 待确认操作（approval 的 to_public 结构）。 */
@Serializable
data class ApprovalInfo(
    @SerialName("approval_id") val approvalId: String? = null,
    @SerialName("session_id") val sessionId: String? = null,
    @SerialName("turn_id") val turnId: String? = null,
    @SerialName("tool_name") val toolName: String? = null,
    val permission: String? = null,
    val summary: String? = null,
    val arguments: JsonObject? = null,
    val status: String? = null,
    @SerialName("expires_in_seconds") val expiresInSeconds: Int? = null,
)

/**
 * 聊天响应（ChatResponse），同时用于 SSE 的 done 事件
 * （done 额外带 turn_id / ms / first_ms / packets / audio_status）。
 */
@Serializable
data class ChatResponse(
    @SerialName("session_id") val sessionId: String? = null,
    val reply: String? = null,
    val provider: String? = null,
    val model: String? = null,
    @SerialName("finish_reason") val finishReason: String? = null,
    val usage: TokenUsage? = null,
    @SerialName("estimated_cost")
    @Serializable(with = LenientStringSerializer::class)
    val estimatedCost: String? = null,
    val currency: String? = null,
    @SerialName("session_usage") val sessionUsage: UsageTotals? = null,
    @SerialName("history_persisted") val historyPersisted: Boolean? = null,
    val knowledge: JsonObject? = null,
    val sources: List<JsonObject> = emptyList(),
    @SerialName("tool_calls") val toolCalls: List<JsonObject> = emptyList(),
    @SerialName("pending_approval") val pendingApproval: ApprovalInfo? = null,
    @SerialName("elapsed_ms") val elapsedMs: Long? = null,
    @SerialName("first_response_ms") val firstResponseMs: Long? = null,
    // done 事件附加字段
    @SerialName("turn_id") val turnId: String? = null,
    val ms: Long? = null,
    @SerialName("first_ms") val firstMs: Long? = null,
    val packets: Long? = null,
    @SerialName("audio_status") val audioStatus: String? = null,
)

// ============================ SSE 事件负载 ============================

/** event: session */
@Serializable
data class SseSessionEvent(
    @SerialName("session_id") val sessionId: String? = null,
    @SerialName("turn_id") val turnId: String? = null,
    @SerialName("history_persisted") val historyPersisted: Boolean? = null,
)

/** event: text */
@Serializable
data class SseTextEvent(
    val delta: String? = null,
    val full: String? = null,
)

/**
 * event: tool
 * 后端逐步推送工具进度（start / end），写类工具需确认时 status 可能为 blocked/pending，
 * 并可能携带 approval_id；UI 可据此即时生成确认卡片。
 */
@Serializable
data class SseToolEvent(
    val phase: String? = null,
    @SerialName("call_id") val callId: String? = null,
    @SerialName("tool_name") val toolName: String? = null,
    val status: String? = null,
    @SerialName("error_code") val errorCode: String? = null,
    @SerialName("elapsed_ms") val elapsedMs: Long? = null,
    val detail: String? = null,
    @SerialName("preview_image_url") val previewImageUrl: String? = null,
    @SerialName("approval_id") val approvalId: String? = null,
    val permission: String? = null,
    val summary: String? = null,
)

/** event: error */
@Serializable
data class SseErrorEvent(
    val code: String? = null,
    val message: String? = null,
)

/** 解析后的聊天流事件。 */
sealed interface ChatStreamEvent {
    data class Session(val data: SseSessionEvent) : ChatStreamEvent
    data class Tool(val data: SseToolEvent) : ChatStreamEvent
    data class Text(val data: SseTextEvent) : ChatStreamEvent
    data class Done(val data: ChatResponse) : ChatStreamEvent
    data class Error(val data: SseErrorEvent) : ChatStreamEvent
}
