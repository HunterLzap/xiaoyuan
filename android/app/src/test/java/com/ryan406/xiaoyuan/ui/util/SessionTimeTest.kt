package com.ryan406.xiaoyuan.ui.util

import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * [formatSessionTime] 单元测试：空值/非法值返回 null，今天/昨天/更早分别正确前缀。
 * 用系统时区现场构造随时间基准，避免硬编码时区导致的脆弱断言。
 */
class SessionTimeTest {

    @Test
    fun `null or blank returns null`() {
        assertNull(formatSessionTime(null))
        assertNull(formatSessionTime(""))
        assertNull(formatSessionTime("   "))
    }

    @Test
    fun `unparseable returns null`() {
        assertNull(formatSessionTime("not-a-date"))
    }

    @Test
    fun `today timestamp formatted with today prefix`() {
        val now = OffsetDateTime.now(ZoneId.systemDefault()).toString()
        val formatted = formatSessionTime(now)
        assertTrue("应为今天: $formatted", formatted != null && formatted.startsWith("今天 "))
        assertTrue(formatted!!.matches(Regex("今天 \\d{2}:\\d{2}")))
    }

    @Test
    fun `yesterday timestamp formatted with yesterday prefix`() {
        val yesterday = OffsetDateTime.now(ZoneId.systemDefault()).minusDays(1).toString()
        val formatted = formatSessionTime(yesterday)
        assertTrue("应为昨天: $formatted", formatted != null && formatted.startsWith("昨天 "))
    }

    @Test
    fun `older timestamp formatted as month-day time`() {
        val old = OffsetDateTime.now(ZoneId.systemDefault()).minusYears(3).toString()
        val formatted = formatSessionTime(old)
        assertTrue(formatted != null)
        assertTrue("应为 MM-dd HH:mm: $formatted", formatted!!.matches(Regex("\\d{2}-\\d{2} \\d{2}:\\d{2}")))
    }

    @Test
    fun `local datetime without offset is accepted`() {
        // 无偏移的本地时间也应按系统时区解析
        val local = java.time.LocalDateTime.now(ZoneId.systemDefault()).minusDays(10).toString()
        val formatted = formatSessionTime(local)
        assertTrue(formatted != null && formatted.matches(Regex("\\d{2}-\\d{2} \\d{2}:\\d{2}")))
    }
}
