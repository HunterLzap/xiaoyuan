package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 会话（Sessions） ============================

@Serializable
data class SessionSummary(
    @SerialName("session_id") val sessionId: String? = null,
    val title: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("message_count") val messageCount: Int = 0,
    @SerialName("history_persisted") val historyPersisted: Boolean? = null,
)

@Serializable
data class TranscriptMessage(
    val role: String? = null,
    val content: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    val model: String? = null,
    val provider: String? = null,
    val usage: TokenUsage? = null,
    val sources: List<JsonObject> = emptyList(),
    @SerialName("tool_calls") val toolCalls: List<JsonObject> = emptyList(),
    @SerialName("pending_approval") val pendingApproval: ApprovalInfo? = null,
    val status: String? = null,
    @SerialName("audio_status") val audioStatus: String? = null,
    @SerialName("turn_id") val turnId: String? = null,
)

@Serializable
data class SessionDetail(
    @SerialName("session_id") val sessionId: String? = null,
    val title: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("message_count") val messageCount: Int = 0,
    @SerialName("history_persisted") val historyPersisted: Boolean? = null,
    val messages: List<TranscriptMessage> = emptyList(),
)

/** PATCH /sessions/{id} 请求体（SessionRename）。 */
@Serializable
data class SessionRenameRequest(
    val title: String,
)
