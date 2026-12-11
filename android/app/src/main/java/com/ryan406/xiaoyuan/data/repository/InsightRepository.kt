package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.InsightDeleteResult
import com.ryan406.xiaoyuan.data.model.InsightPage
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

/**
 * 执行洞察仓库：会话轨迹、知识库洞察（kb_only=true）、工具洞察、异常日志。
 * 列表统一为 InsightPage（items 按 JsonObject 透传）；明细按 JsonObject 透传。
 */
class InsightRepository(private val http: HttpSupport) {

    private val json = http.json

    private fun filterQuery(
        limit: Int,
        offset: Int,
        q: String,
        source: String?,
        status: String?,
        since: String?,
        until: String?,
    ): List<Pair<String, String?>> = buildList {
        add("limit" to limit.toString())
        add("offset" to offset.toString())
        if (q.isNotBlank()) add("q" to q)
        if (source != null) add("source" to source)
        if (status != null) add("status" to status)
        if (since != null) add("since" to since)
        if (until != null) add("until" to until)
    }

    suspend fun listSessions(
        limit: Int = 50,
        offset: Int = 0,
        q: String = "",
        source: String? = null,
        status: String? = null,
        since: String? = null,
        until: String? = null,
    ): InsightPage = json.decodeFromString(
        InsightPage.serializer(),
        http.getText("/api/insights/sessions", filterQuery(limit, offset, q, source, status, since, until)),
    )

    suspend fun getSessionDetail(sessionId: String): JsonObject =
        http.getJson("/api/insights/sessions/$sessionId").jsonObject

    suspend fun deleteSession(sessionId: String, confirm: Boolean = true) {
        http.sendJson(
            "DELETE",
            "/api/insights/sessions/$sessionId",
            query = listOf("confirm" to confirm.toString()),
        )
    }

    suspend fun listKb(
        limit: Int = 50,
        offset: Int = 0,
        q: String = "",
        answerType: String? = null,
        status: String? = null,
        toolName: String? = null,
        since: String? = null,
        until: String? = null,
        kbOnly: Boolean = true,
    ): InsightPage {
        val query = buildList {
            add("limit" to limit.toString())
            add("offset" to offset.toString())
            if (q.isNotBlank()) add("q" to q)
            if (answerType != null) add("answer_type" to answerType)
            if (status != null) add("status" to status)
            if (toolName != null) add("tool_name" to toolName)
            if (since != null) add("since" to since)
            if (until != null) add("until" to until)
            add("kb_only" to kbOnly.toString())
        }
        return json.decodeFromString(InsightPage.serializer(), http.getText("/api/insights/kb", query))
    }

    suspend fun listTools(
        limit: Int = 50,
        offset: Int = 0,
        q: String = "",
        answerType: String? = null,
        status: String? = null,
        toolName: String? = null,
        since: String? = null,
        until: String? = null,
    ): InsightPage {
        val query = buildList {
            add("limit" to limit.toString())
            add("offset" to offset.toString())
            if (q.isNotBlank()) add("q" to q)
            if (answerType != null) add("answer_type" to answerType)
            if (status != null) add("status" to status)
            if (toolName != null) add("tool_name" to toolName)
            if (since != null) add("since" to since)
            if (until != null) add("until" to until)
        }
        return json.decodeFromString(InsightPage.serializer(), http.getText("/api/insights/tools", query))
    }

    suspend fun getKbDetail(auditId: Long): JsonObject =
        http.getJson("/api/insights/kb/$auditId").jsonObject

    suspend fun getToolDetail(auditId: Long): JsonObject =
        http.getJson("/api/insights/tools/$auditId").jsonObject

    suspend fun listErrors(
        limit: Int = 50,
        offset: Int = 0,
        source: String = "",
        q: String = "",
    ): InsightPage {
        val query = buildList {
            add("limit" to limit.toString())
            add("offset" to offset.toString())
            if (source.isNotBlank()) add("source" to source)
            if (q.isNotBlank()) add("q" to q)
        }
        return json.decodeFromString(InsightPage.serializer(), http.getText("/api/insights/errors", query))
    }

    /** DELETE /api/insights/errors，返回删除条数。 */
    suspend fun clearErrors(): Int {
        val text = http.sendJson("DELETE", "/api/insights/errors")
        return json.decodeFromString(InsightDeleteResult.serializer(), text).deleted
    }
}
