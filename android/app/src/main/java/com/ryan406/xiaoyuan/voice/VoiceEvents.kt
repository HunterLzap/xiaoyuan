package com.ryan406.xiaoyuan.voice

import com.ryan406.xiaoyuan.data.model.SseToolEvent

/**
 * 语音回合中对外暴露的语义事件（供 UI 渲染）。
 *
 * 说明：实时模式下服务端的 `audio` 事件不在此暴露，已由 [VoiceTurnClient] 直接解码后
 * 喂给 [PcmStreamPlayer] 播放，避免大块音频数据在事件流中反复传递。
 */
sealed interface VoiceEvent {
    /** 连接就绪，携带后端分配的会话/回合标识。 */
    data class Ready(val sessionId: String?, val turnId: String?) : VoiceEvent

    /** 用户语音转写文本。 */
    data class UserText(val text: String) : VoiceEvent

    /** 助手开始思考。 */
    object Thinking : VoiceEvent

    /** 过程状态（如 searching / error 等）。 */
    data class Activity(val state: String?) : VoiceEvent

    /** 实时语音回合中的工具调用与确认事件。 */
    data class Tool(val data: SseToolEvent) : VoiceEvent

    /** 助手回复文字（流式，取到即最新整段或增量）。 */
    data class Text(val text: String) : VoiceEvent

    /** 提示性文案。 */
    data class Notice(val text: String) : VoiceEvent

    /** 本回合完成（音频已全部送入播放队列）。 */
    data class Done(val sessionId: String?, val turnId: String?) : VoiceEvent

    /** 服务端轮换会话。 */
    data class RotateSession(val sessionId: String?) : VoiceEvent

    /** 上游实时连接已关闭。 */
    object UpstreamClosed : VoiceEvent

    /** 空闲。 */
    object Idle : VoiceEvent

    /** 被服务端打断。 */
    object Interrupt : VoiceEvent

    /** 出错。 */
    data class Error(val message: String) : VoiceEvent
}
