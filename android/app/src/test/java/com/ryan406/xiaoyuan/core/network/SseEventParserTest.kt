package com.ryan406.xiaoyuan.core.network

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [SseEventParser] 单元测试：覆盖标准 SSE event/data 解析、多行 data 拼接、
 * 注释忽略、\r\n / \r 换行、id 继承，以及流式 feed 与整段 parse 两种用法。
 */
class SseEventParserTest {

    private fun parseAll(text: String): List<SseEvent> {
        val events = mutableListOf<SseEvent>()
        SseEventParser().parse(text) { events.add(it) }
        return events
    }

    @Test
    fun `single event with event and data`() {
        val events = parseAll("event: text\ndata: hello\n\n")
        assertEquals(1, events.size)
        assertEquals("text", events[0].event)
        assertEquals("hello", events[0].data)
    }

    @Test
    fun `data only defaults event to null`() {
        val events = parseAll("data: {\"a\":1}\n\n")
        assertEquals(1, events.size)
        assertNull(events[0].event)
        assertEquals("{\"a\":1}", events[0].data)
    }

    @Test
    fun `multi line data joined with newline`() {
        val events = parseAll("event: text\ndata: line1\ndata: line2\ndata: line3\n\n")
        assertEquals(1, events.size)
        assertEquals("line1\nline2\nline3", events[0].data)
    }

    @Test
    fun `comment lines are ignored`() {
        val events = parseAll(": keep-alive\n\n: another\nevent: done\ndata: ok\n\n")
        assertEquals(1, events.size)
        assertEquals("done", events[0].event)
        assertEquals("ok", events[0].data)
    }

    @Test
    fun `crlf and lone cr treated as newline`() {
        val crlf = parseAll("event: session\r\ndata: abc\r\n\r\n")
        assertEquals(1, crlf.size)
        assertEquals("session", crlf[0].event)
        assertEquals("abc", crlf[0].data)

        val loneCr = parseAll("event: session\rdata: abc\r\r")
        assertEquals(1, loneCr.size)
        assertEquals("abc", loneCr[0].data)
    }

    @Test
    fun `value leading single space stripped`() {
        val events = parseAll("event: done\ndata:  two leading\ndata:normal\n\n")
        assertEquals(1, events.size)
        // 冒号后仅第一个空格被忽略
        assertEquals(" two leading\nnormal", events[0].data)
    }

    @Test
    fun `id field persists across events`() {
        val events = parseAll("id: 42\nevent: a\ndata: x\n\nevent: b\ndata: y\n\n")
        assertEquals(2, events.size)
        assertEquals("42", events[0].id)
        assertEquals("42", events[1].id)
    }

    @Test
    fun `event without trailing blank line is not dispatched`() {
        val events = parseAll("event: text\ndata: never\n")
        assertTrue(events.isEmpty())
    }

    @Test
    fun `streaming feed dispatches on blank line`() {
        val events = mutableListOf<SseEvent>()
        val parser = SseEventParser()
        parser.feed("event: text") { events.add(it) }
        parser.feed("data: delta") { events.add(it) }
        assertTrue(events.isEmpty())
        parser.feed("") { events.add(it) }
        assertEquals(1, events.size)
        assertEquals("delta", events[0].data)
    }

    @Test
    fun `multiple events in one stream`() {
        val events = parseAll(
            "event: session\ndata: s1\n\n" +
                "event: text\ndata: a\n\n" +
                "event: done\ndata: b\n\n"
        )
        assertEquals(3, events.size)
        assertEquals(listOf("session", "text", "done"), events.map { it.event })
        assertEquals(listOf("s1", "a", "b"), events.map { it.data })
    }
}
