package com.ryan406.xiaoyuan.ui.util

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [JsonExt] 工具函数单元测试：宽松取值（多候选键、数字/字符串、布尔）与对象数组抽取。
 * 供 M4 各二级页面解析后端 JsonObject 响应使用。
 */
class JsonExtTest {

    private fun obj(json: String): JsonObject = Json.parseToJsonElement(json).jsonObject

    @Test
    fun `pickString returns first non-blank candidate`() {
        val o = obj("""{"a":"","b":"  ","c":"value","d":"other"}""")
        assertEquals("value", o.pickString("a", "b", "c", "d"))
        assertNull(o.pickString("missing", "a", "b"))
    }

    @Test
    fun `pickInt and pickLong parse numeric primitives and strings`() {
        val o = obj("""{"n":42,"s":"17","bad":"x"}""")
        assertEquals(42, o.pickInt("n"))
        assertEquals(17, o.pickInt("s"))
        assertEquals(42L, o.pickLong("n"))
        assertNull(o.pickInt("bad"))
    }

    @Test
    fun `pickBool handles booleans and string forms`() {
        val o = obj("""{"t":true,"f":"false","one":"1","zero":0,"x":"maybe"}""")
        assertEquals(true, o.pickBool("t"))
        assertEquals(false, o.pickBool("f"))
        assertEquals(true, o.pickBool("one"))
        assertEquals(false, o.pickBool("zero"))
        assertNull(o.pickBool("x"))
    }

    @Test
    fun `firstObjects tries candidate keys and filters non-objects`() {
        val o = obj(
            """{"empty":[],"steps":[{"id":1},{"id":2},"bad",{"id":3}],"events":[{"id":9}]}"""
        )
        val steps = o.firstObjects("empty", "steps", "events")
        assertEquals(3, steps.size)
        assertEquals("2", steps[1].pickString("id"))
    }

    @Test
    fun `objects returns empty for missing key`() {
        val o = obj("""{"a":1}""")
        assertTrue(o.objects("nope").isEmpty())
    }
}
