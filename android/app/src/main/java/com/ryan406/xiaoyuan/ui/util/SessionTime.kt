package com.ryan406.xiaoyuan.ui.util

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private val TIME_ONLY: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")
private val MONTH_DAY_TIME: DateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm")

/** 将会话更新时间格式化为「今天 17:18 / 昨天 21:30 / 11-20 09:12」，无法解析时返回 null。 */
fun formatSessionTime(raw: String?): String? {
    if (raw.isNullOrBlank()) return null
    return runCatching {
        val zone = ZoneId.systemDefault()
        val zoned: OffsetDateTime = runCatching { OffsetDateTime.parse(raw) }
            .getOrElse { LocalDateTime.parse(raw).atZone(zone).toOffsetDateTime() }
        val local = zoned.atZoneSameInstant(zone)
        val today: LocalDate = LocalDate.now(zone)
        when (local.toLocalDate()) {
            today -> "今天 " + local.format(TIME_ONLY)
            today.minusDays(1) -> "昨天 " + local.format(TIME_ONLY)
            else -> local.format(MONTH_DAY_TIME)
        }
    }.getOrNull()
}
