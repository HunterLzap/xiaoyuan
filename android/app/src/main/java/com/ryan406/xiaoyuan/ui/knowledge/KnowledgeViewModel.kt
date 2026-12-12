package com.ryan406.xiaoyuan.ui.knowledge

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.data.model.AssistantSelectionUpdateRequest
import com.ryan406.xiaoyuan.data.model.KnowledgeLibrary
import com.ryan406.xiaoyuan.data.model.PersonalDocument
import com.ryan406.xiaoyuan.data.model.PersonalKnowledgeSearchRequest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

data class KnowledgeUiState(
    val libraries: List<KnowledgeLibrary> = emptyList(),
    val selectedLibraryId: String? = null,
    val documents: List<PersonalDocument> = emptyList(),
    val selectedKbIds: Set<String> = emptySet(),
    val selectedToolIds: List<String> = emptyList(),
    val searchQuery: String = "",
    val searchResults: List<JsonObject> = emptyList(),
    val loading: Boolean = false,
    val uploading: Boolean = false,
    val message: String? = null,
    val error: String? = null,
)

/** 个人知识库：库 CRUD、文档列表/上传/删除、助手启用、检索。 */
class KnowledgeViewModel(container: XiaoyuanAppContainer) : ViewModel() {

    private val repo = container.repositories.knowledge
    private val _state = MutableStateFlow(KnowledgeUiState())
    val state: StateFlow<KnowledgeUiState> = _state.asStateFlow()

    init {
        load()
    }

    fun load(preferredLibraryId: String? = null) {
        viewModelScope.launch {
            _state.update { it.copy(loading = true, error = null) }
            runCatching { repo.listLibraries() }
                .onSuccess { libraries ->
                    val selection = runCatching { repo.getSelection() }.getOrNull()
                    val current = preferredLibraryId ?: _state.value.selectedLibraryId
                    val selected = current?.takeIf { id -> libraries.any { it.id == id } }
                        ?: libraries.firstOrNull { (it.isDefault) == 1 }?.id
                        ?: libraries.firstOrNull()?.id
                    _state.update {
                        it.copy(
                            libraries = libraries,
                            selectedLibraryId = selected,
                            selectedKbIds = selection?.selectedKbIds?.toSet() ?: it.selectedKbIds,
                            selectedToolIds = selection?.selectedToolIds ?: it.selectedToolIds,
                        )
                    }
                    selected?.let { loadDocuments(it) }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载知识库失败") } }
            _state.update { it.copy(loading = false) }
        }
    }

    fun selectLibrary(libraryId: String) {
        _state.update { it.copy(selectedLibraryId = libraryId, searchResults = emptyList()) }
        loadDocuments(libraryId)
    }

    private fun loadDocuments(libraryId: String) {
        viewModelScope.launch {
            runCatching { repo.listDocuments(libraryId = libraryId) }
                .onSuccess { page -> _state.update { it.copy(documents = page.documents) } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载文档失败") } }
        }
    }

    fun createLibrary(name: String) {
        val trimmed = name.trim()
        if (trimmed.isEmpty()) return
        viewModelScope.launch {
            runCatching { repo.createLibrary(trimmed) }
                .onSuccess { created ->
                    _state.update { it.copy(message = "已新建知识库", error = null) }
                    load(preferredLibraryId = created.id)
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "新建失败") } }
        }
    }

    fun deleteLibrary(libraryId: String) {
        viewModelScope.launch {
            runCatching { repo.deleteLibrary(libraryId) }
                .onSuccess {
                    if (_state.value.selectedLibraryId == libraryId) {
                        _state.update { it.copy(selectedLibraryId = null) }
                    }
                    load()
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "删除失败") } }
        }
    }

    /** 助手启用 / 停用当前知识库。 */
    fun toggleAssistant(libraryId: String) {
        val current = _state.value.selectedKbIds
        val updated = if (current.contains(libraryId)) current - libraryId else current + libraryId
        _state.update { it.copy(selectedKbIds = updated) }
        viewModelScope.launch {
            runCatching {
                repo.updateSelection(
                    AssistantSelectionUpdateRequest(
                        selectedToolIds = _state.value.selectedToolIds,
                        selectedKbIds = updated.toList(),
                    ),
                )
            }.onFailure { e ->
                _state.update { it.copy(selectedKbIds = current, error = e.message ?: "更新失败") }
            }
        }
    }

    fun upload(bytes: ByteArray, filename: String) {
        val libraryId = _state.value.selectedLibraryId
        val title = filename.substringBeforeLast('.', filename)
        viewModelScope.launch {
            _state.update { it.copy(uploading = true, message = null, error = null) }
            runCatching { repo.uploadDocument(bytes = bytes, filename = filename, title = title, group = "", libraryId = libraryId) }
                .onSuccess {
                    _state.update { it.copy(message = "上传成功") }
                    libraryId?.let { loadDocuments(it) }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "上传失败") } }
            _state.update { it.copy(uploading = false) }
        }
    }

    fun deleteDocument(documentId: String) {
        viewModelScope.launch {
            runCatching { repo.deleteDocument(documentId) }
                .onSuccess { _state.value.selectedLibraryId?.let { loadDocuments(it) } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "删除失败") } }
        }
    }

    fun onSearchQueryChange(query: String) {
        _state.update { it.copy(searchQuery = query) }
    }

    fun search() {
        val query = _state.value.searchQuery.trim()
        if (query.isEmpty()) return
        viewModelScope.launch {
            runCatching {
                repo.search(
                    PersonalKnowledgeSearchRequest(
                        query = query,
                        libraryId = _state.value.selectedLibraryId,
                    ),
                )
            }.onSuccess { result ->
                _state.update { it.copy(searchResults = result.matches) }
            }.onFailure { e ->
                _state.update { it.copy(error = e.message ?: "检索失败") }
            }
        }
    }

    fun reportError(message: String) {
        _state.update { it.copy(error = message, message = null) }
    }

    fun consumeMessage() {
        _state.update { it.copy(message = null, error = null) }
    }

    companion object {
        fun factory(container: XiaoyuanAppContainer) = viewModelFactory {
            initializer { KnowledgeViewModel(container) }
        }
    }
}
