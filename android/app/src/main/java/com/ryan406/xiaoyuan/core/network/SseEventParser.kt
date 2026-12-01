package com.ryan406.xiaoyuan.core.network

/**
 * 一个已解析完成的 SSE 事件。
 *
 * @param event `event:` 字段，缺省为 null（对应默认 "message" 事件）。
 * @param data  `data:` 字段，多行会以 `\n` 拼接。
 * @param id    `id:` 字段，缺省沿用上一条事件的 id（符合 SSE 规范）。
 */
data class SseEvent(
    val event: String?,
    val data: String,
    val id: String? = null
)

/**
 * 标准 Server-Sent Events 解析器。
 *
 * 用法：
 * - 流式场景：网络逐行读取时对每一行调用 [feed]；空行触发派发。
 * - 一次性文本：直接调用 [parse] 解析整段文本。
 *
 * 遵循 SSE 规范：`\r\n`、`\r`、`\n` 均为换行；`:` 开头为注释；
 * `field: value` 冒号后首个空格会被忽略；多个 `data:` 行以换行拼接。
 */
class SseEventParser {

    private val dataBuffer = StringBuilder()
    private var eventName: String? = null
    private var lastEventId: String? = null
    private var hasData = false

    /**
     * 输入单行内容（不含换行符）。遇到空行时派发当前缓冲事件。
     */
    fun feed(line: String, onEvent: (SseEvent) -> Unit) {
        if (line.isEmpty()) {
            dispatch(onEvent)
            return
        }
        // 以 ":" 开头的整行为注释，直接忽略
        if (line.startsWith(":")) return

        val colonIndex = line.indexOf(':')
        val field: String
        val rawValue: String
        if (colonIndex == -1) {
            field = line
            rawValue = ""
        } else {
            field = line.substring(0, colonIndex)
            rawValue = line.substring(colonIndex + 1)
        }
        val value = if (rawValue.startsWith(" ")) rawValue.substring(1) else rawValue

        when (field) {
            "event" -> eventName = value
            "data" -> {
                if (hasData) dataBuffer.append('\n')
                dataBuffer.append(value)
                hasData = true
            }
            "id" -> if (!value.contains('\u0000')) lastEventId = value
            "retry" -> Unit // 客户端重连间隔，本层忽略
            else -> Unit // 未知字段按规范忽略
        }
    }

    /**
     * 解析一整段 SSE 文本，逐事件回调。
     * 文本末尾若无空行，剩余缓冲不会派发（符合规范）。
     */
    fun parse(text: String, onEvent: (SseEvent) -> Unit) {
        val current = StringBuilder()
        var i = 0
        val n = text.length
        while (i < n) {
            val c = text[i]
            if (c == '\n' || c == '\r') {
                feed(current.toString(), onEvent)
                current.setLength(0)
                // 将 \r\n 视为单个换行
                if (c == '\r' && i + 1 < n && text[i + 1] == '\n') i++
            } else {
                current.append(c)
            }
            i++
        }
        if (current.isNotEmpty()) {
            feed(current.toString(), onEvent)
        }
    }

    /** 清空全部缓冲，用于开始一段全新技术流。 */
    fun reset() {
        dataBuffer.setLength(0)
        eventName = null
        lastEventId = null
        hasData = false
    }

    private fun dispatch(onEvent: (SseEvent) -> Unit) {
        if (hasData) {
            onEvent(
                SseEvent(
                    event = eventName,
                    data = dataBuffer.toString(),
                    id = lastEventId
                )
            )
        }
        // 派发后重置事件级缓冲，但 lastEventId 按规范持续保留
        dataBuffer.setLength(0)
        eventName = null
        hasData = false
    }
}
