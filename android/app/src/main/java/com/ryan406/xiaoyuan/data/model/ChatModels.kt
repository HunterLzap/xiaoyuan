package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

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

/** 实时语音回合中的工具进度事件负载。 */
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
