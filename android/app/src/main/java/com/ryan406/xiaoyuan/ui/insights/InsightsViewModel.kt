package com.ryan406.xiaoyuan.ui.insights

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.ui.util.pickString
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

data class InsightsUiState(
    val tab: Int = 0,
    val sessions: List<JsonObject> = emptyList(),
    val kb: List<JsonObject> = emptyList(),
    val tools: List<JsonObject> = emptyList(),
    val errors: List<JsonObject> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
    val expandedSessionId: String? = null,
    val sessionDetail: JsonObject? = null,
)

/** 记录与轨迹：4 个页签统一从 InsightRepository 拉取。 */
class InsightsViewModel(container: XiaoyuanAppContainer) : ViewModel() {

    private val repo = container.repositories.insights
    private val _state = MutableStateFlow(InsightsUiState())
    val state: StateFlow<InsightsUiState> = _state.asStateFlow()

    init {
        loadTab(0)
    }

    fun selectTab(index: Int) {
        if (_state.value.tab == index && loadedFor(index)) return
        _state.update { it.copy(tab = index) }
        loadTab(index)
    }

    private fun loadedFor(index: Int): Boolean = when (index) {
        0 -> _state.value.sessions.isNotEmpty()
        1 -> _state.value.kb.isNotEmpty()
        2 -> _state.value.tools.isNotEmpty()
        else -> _state.value.errors.isNotEmpty()
    }

    fun refresh() = loadTab(_state.value.tab)

    private fun loadTab(index: Int) {
        viewModelScope.launch {
            _state.update { it.copy(loading = true, error = null) }
            runCatching {
                when (index) {
                    0 -> repo.listSessions(limit = 50).items
                    1 -> repo.listKb(limit = 50, kbOnly = true).items
                    2 -> repo.listTools(limit = 50).items
                    else -> repo.listErrors(limit = 50).items
                }
            }.onSuccess { items ->
                _state.update {
                    when (index) {
                        0 -> it.copy(sessions = items)
                        1 -> it.copy(kb = items)
                        2 -> it.copy(tools = items)
                        else -> it.copy(errors = items)
                    }
                }
            }.onFailure { e ->
                _state.update { it.copy(error = e.message ?: "加载失败") }
            }
            _state.update { it.copy(loading = false) }
        }
    }

    fun toggleSession(sessionId: String) {
        if (_state.value.expandedSessionId == sessionId) {
            _state.update { it.copy(expandedSessionId = null, sessionDetail = null) }
            return
        }
        _state.update { it.copy(expandedSessionId = sessionId, sessionDetail = null) }
        viewModelScope.launch {
            runCatching { repo.getSessionDetail(sessionId) }
                .onSuccess { detail -> _state.update { it.copy(sessionDetail = detail) } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载轨迹失败") } }
        }
    }

    fun clearErrors() {
        viewModelScope.launch {
            runCatching { repo.clearErrors() }
                .onSuccess { loadTab(3) }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "清空失败") } }
        }
    }

    /** 会话主键（优先 session_id）。 */
    fun sessionKey(obj: JsonObject): String? =
        obj.pickString("session_id", "id", "turn_id")

    companion object {
        fun factory(container: XiaoyuanAppContainer) = viewModelFactory {
            initializer { InsightsViewModel(container) }
        }
    }
}
