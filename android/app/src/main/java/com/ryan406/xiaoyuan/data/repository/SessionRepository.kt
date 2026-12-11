package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.SessionDetail
import com.ryan406.xiaoyuan.data.model.SessionRenameRequest
import com.ryan406.xiaoyuan.data.model.SessionSummary
import kotlinx.serialization.builtins.ListSerializer

/** 会话仓库：GET/PATCH/DELETE /sessions[/{id}]。 */
class SessionRepository(private val http: HttpSupport) {

    private val json = http.json

    suspend fun listSessions(
        limit: Int? = null,
        offset: Int = 0,
        q: String = "",
    ): List<SessionSummary> {
        val query = buildList {
            if (limit != null) add("limit" to limit.toString())
            add("offset" to offset.toString())
            if (q.isNotBlank()) add("q" to q)
        }
        val text = http.getText("/sessions", query)
        return json.decodeFromString(ListSerializer(SessionSummary.serializer()), text)
    }

    suspend fun getSession(sessionId: String): SessionDetail =
        json.decodeFromString(SessionDetail.serializer(), http.getText("/sessions/$sessionId"))

    suspend fun renameSession(sessionId: String, title: String): SessionSummary {
        val body = http.encodeRequest(SessionRenameRequest.serializer(), SessionRenameRequest(title))
        return json.decodeFromString(
            SessionSummary.serializer(),
            http.sendJson("PATCH", "/sessions/$sessionId", body),
        )
    }

    suspend fun deleteSession(sessionId: String) {
        http.sendJson("DELETE", "/sessions/$sessionId")
    }
}
