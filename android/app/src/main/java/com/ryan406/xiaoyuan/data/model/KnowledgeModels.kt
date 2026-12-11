package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 知识库（Knowledge） ============================

/** POST /api/knowledge/libraries 请求体（LibraryCreate）。 */
@Serializable
data class LibraryCreateRequest(
    val name: String,
)

/** 知识库（list_libraries / create_library / rename_library 返回项）。 */
@Serializable
data class KnowledgeLibrary(
    val id: String? = null,
    val name: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("is_default") val isDefault: Int = 0,
    @SerialName("document_count") val documentCount: Int = 0,
)

@Serializable
data class KnowledgeLibraryList(
    val libraries: List<KnowledgeLibrary> = emptyList(),
)

/** 个人资料条目（list_documents 返回项，字段按后端 _public 结构宽松建模）。 */
@Serializable
data class PersonalDocument(
    val id: String? = null,
    val title: String? = null,
    val filename: String? = null,
    @SerialName("group_name") val group: String? = null,
    @SerialName("library_id") val libraryId: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val chunks: Int? = null,
    val status: String? = null,
    val version: String? = null,
)

@Serializable
data class PersonalDocumentPage(
    val documents: List<PersonalDocument> = emptyList(),
    val total: Int = 0,
)

/** POST /api/knowledge/personal/search 请求体（PersonalKnowledgeSearchRequest）。 */
@Serializable
data class PersonalKnowledgeSearchRequest(
    val query: String,
    @SerialName("top_k") val topK: Int = 5,
    val group: String = "",
    val hybrid: Boolean = false,
    @SerialName("library_id") val libraryId: String? = null,
)

/** 个人知识库检索结果（宽松建模，匹配项按 JsonObject 透传）。 */
@Serializable
data class PersonalKnowledgeSearchResult(
    val query: String? = null,
    val status: String? = null,
    val hit: Boolean = false,
    val matches: List<JsonObject> = emptyList(),
    @SerialName("parse_errors") val parseErrors: List<JsonObject> = emptyList(),
    val hybrid: Boolean = false,
    @SerialName("retrieval_mode") val retrievalMode: String? = null,
    @SerialName("score_type") val scoreType: String? = null,
    @SerialName("audit_id") val auditId: Long? = null,
)

/** GET/PUT /api/assistant/selection 响应体。 */
@Serializable
data class AssistantSelection(
    @SerialName("selected_tool_ids") val selectedToolIds: List<String> = emptyList(),
    @SerialName("selected_kb_ids") val selectedKbIds: List<String> = emptyList(),
)
