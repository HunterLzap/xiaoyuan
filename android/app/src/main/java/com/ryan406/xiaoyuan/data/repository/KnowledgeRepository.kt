package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.AssistantSelection
import com.ryan406.xiaoyuan.data.model.AssistantSelectionUpdateRequest
import com.ryan406.xiaoyuan.data.model.KnowledgeLibrary
import com.ryan406.xiaoyuan.data.model.KnowledgeLibraryList
import com.ryan406.xiaoyuan.data.model.LibraryCreateRequest
import com.ryan406.xiaoyuan.data.model.PersonalDocumentPage
import com.ryan406.xiaoyuan.data.model.PersonalKnowledgeSearchRequest
import com.ryan406.xiaoyuan.data.model.PersonalKnowledgeSearchResult
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

/** 个人知识库仓库：库 CRUD、文档上传/删除、检索、助手选用。 */
class KnowledgeRepository(private val http: HttpSupport) {

    private val json = http.json

    // ---------------- 知识库库 ----------------

    suspend fun listLibraries(): List<KnowledgeLibrary> {
        val text = http.getText("/api/knowledge/libraries")
        return json.decodeFromString(KnowledgeLibraryList.serializer(), text).libraries
    }

    suspend fun createLibrary(name: String): KnowledgeLibrary {
        val body = http.encodeRequest(LibraryCreateRequest.serializer(), LibraryCreateRequest(name))
        return json.decodeFromString(KnowledgeLibrary.serializer(), http.sendJson("POST", "/api/knowledge/libraries", body))
    }

    suspend fun renameLibrary(libraryId: String, name: String): KnowledgeLibrary {
        val body = http.encodeRequest(LibraryCreateRequest.serializer(), LibraryCreateRequest(name))
        return json.decodeFromString(
            KnowledgeLibrary.serializer(),
            http.sendJson("PATCH", "/api/knowledge/libraries/$libraryId", body),
        )
    }

    suspend fun deleteLibrary(libraryId: String) {
        http.sendJson("DELETE", "/api/knowledge/libraries/$libraryId")
    }

    // ---------------- 文档 ----------------

    suspend fun listDocuments(
        limit: Int = 50,
        offset: Int = 0,
        libraryId: String? = null,
    ): PersonalDocumentPage {
        val query = buildList {
            add("limit" to limit.toString())
            add("offset" to offset.toString())
            if (libraryId != null) add("library_id" to libraryId)
        }
        val text = http.getText("/api/knowledge/personal", query)
        return json.decodeFromString(PersonalDocumentPage.serializer(), text)
    }

    suspend fun deleteDocument(documentId: String) {
        http.sendJson("DELETE", "/api/knowledge/personal/$documentId")
    }

    /**
     * 上传文档：后端按 raw body + X-Doc-* 头读取（非 multipart）。
     * 返回后端发布结果（含 document id / vector_count 等）。
     */
    suspend fun uploadDocument(
        bytes: ByteArray,
        filename: String,
        title: String = "",
        group: String = "",
        libraryId: String? = null,
    ): JsonObject {
        val text = http.uploadRaw(
            path = "/api/knowledge/personal/upload",
            bytes = bytes,
            filename = filename,
            title = title,
            group = group,
            libraryId = libraryId,
        )
        return json.parseToJsonElement(text).jsonObject
    }

    suspend fun search(request: PersonalKnowledgeSearchRequest): PersonalKnowledgeSearchResult {
        val body = http.encodeRequest(PersonalKnowledgeSearchRequest.serializer(), request)
        return json.decodeFromString(
            PersonalKnowledgeSearchResult.serializer(),
            http.sendJson("POST", "/api/knowledge/personal/search", body),
        )
    }

    // ---------------- 助手选用 ----------------

    suspend fun getSelection(): AssistantSelection =
        json.decodeFromString(AssistantSelection.serializer(), http.getText("/api/assistant/selection"))

    suspend fun updateSelection(request: AssistantSelectionUpdateRequest): AssistantSelection {
        val body = http.encodeRequest(AssistantSelectionUpdateRequest.serializer(), request)
        return json.decodeFromString(
            AssistantSelection.serializer(),
            http.sendJson("PUT", "/api/assistant/selection", body),
        )
    }
}
