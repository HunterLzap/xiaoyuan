package com.ryan406.xiaoyuan.ui.chat

import com.ryan406.xiaoyuan.data.model.DesktopNode
import com.ryan406.xiaoyuan.data.model.SessionSummary

/** 消息归属。 */
enum class ChatRole { USER, ASSISTANT }

/** 确认卡片状态。 */
enum class ApprovalStatus { PENDING, APPROVED, LEASE, REJECTED, STOPPED }

/** 单个工具步骤。 */
data class ToolStep(
    val id: String,
    val label: String,
    val detail: String? = null,
    val elapsedMs: Long? = null,
    val status: String? = null,
)

/** 桌面操控确认卡片展示数据。 */
data class ApprovalUi(
    val approvalId: String,
    val toolLabel: String? = null,
    val summary: String? = null,
    val target: String? = null,
    val status: ApprovalStatus = ApprovalStatus.PENDING,
)

/** 回复详情（仅等待耗时 / 模型来源 / Token 明细）。 */
data class MessageDetail(
    val waitMs: Long? = null,
    val model: String? = null,
    val source: String? = null,
    val promptTokens: Int? = null,
    val completionTokens: Int? = null,
)

/** 一条对话消息。 */
data class ChatMessage(
    val id: String,
    val role: ChatRole,
    val text: String = "",
    val toolSteps: List<ToolStep> = emptyList(),
    val approval: ApprovalUi? = null,
    val detail: MessageDetail? = null,
    val streaming: Boolean = false,
    val error: String? = null,
)

/** 对话主屏完整状态。 */
data class ChatUiState(
    val messages: List<ChatMessage> = emptyList(),
    val sessions: List<SessionSummary> = emptyList(),
    val currentSessionId: String? = null,
    val currentTurnId: String? = null,
    val onlineNode: DesktopNode? = null,
    val isSending: Boolean = false,
    val isTaskRunning: Boolean = false,
    val isPlaying: Boolean = false,
    val error: String? = null,
)
