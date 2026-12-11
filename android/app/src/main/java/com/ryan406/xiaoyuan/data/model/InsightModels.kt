package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 执行洞察（Insights） ============================

/** 分页列表通用外壳：{items:[...], total:n}。明细结构复杂，按 JsonObject 透传。 */
@Serializable
data class InsightPage(
    val items: List<JsonObject> = emptyList(),
    val total: Int = 0,
)

/** 洞察明细（/api/insights/{kb|tools|sessions}/{id} 等）按 JsonObject 透传。 */
typealias InsightDetail = JsonObject

/** 清空异常/洞察返回 {deleted:n}。 */
@Serializable
data class InsightDeleteResult(
    val deleted: Int = 0,
)
