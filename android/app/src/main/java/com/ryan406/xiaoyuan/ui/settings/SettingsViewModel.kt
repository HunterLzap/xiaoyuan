package com.ryan406.xiaoyuan.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.core.config.ThemeMode
import com.ryan406.xiaoyuan.data.model.CapabilitySettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.DesktopModelTestRequest
import com.ryan406.xiaoyuan.data.model.QwenVoicePreviewRequest
import com.ryan406.xiaoyuan.data.model.SettingsResponse
import com.ryan406.xiaoyuan.data.model.SettingsUpdateRequest
import com.ryan406.xiaoyuan.data.repository.AndroidReleaseInfo
import com.ryan406.xiaoyuan.ui.util.AppVersionUtil
import com.ryan406.xiaoyuan.ui.util.pickString
import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

data class SettingsUiState(
    val loading: Boolean = false,
    val settings: SettingsResponse? = null,
    val voices: List<JsonObject> = emptyList(),
    val serverUrl: String = "",
    val themeMode: ThemeMode = ThemeMode.SYSTEM,
    val appearance: AppAppearance = AppAppearance.CLASSIC,
    val checkingUpdate: Boolean = false,
    val latestRelease: AndroidReleaseInfo? = null,
    val updateDownloadUrl: String? = null,
    val message: String? = null,
    val error: String? = null,
)

/** 设置页：模型、人设与声音、能力与联网、连接与外观。 */
class SettingsViewModel(private val container: XiaoyuanAppContainer) : ViewModel() {

    private val repo = container.repositories.settings
    private val prefs = container.preferences
    private val _state = MutableStateFlow(SettingsUiState())
    val state: StateFlow<SettingsUiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            _state.update {
                it.copy(
                    serverUrl = prefs.serverUrl.first(),
                    themeMode = prefs.themeMode.first(),
                    appearance = prefs.appearance.first(),
                )
            }
        }
        load()
    }

    fun load() {
        viewModelScope.launch {
            _state.update { it.copy(loading = true, error = null) }
            runCatching { repo.getSettings() }
                .onSuccess { settings ->
                    container.voice.voiceMode = settings.voiceMode?.takeIf { it.isNotBlank() } ?: VoiceTurnClient.MODE_REALTIME
                    _state.update { it.copy(settings = settings) }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载设置失败") } }
            runCatching { repo.listQwenVoices().voices }
                .onSuccess { voices -> _state.update { it.copy(voices = voices) } }
            _state.update { it.copy(loading = false) }
        }
    }

    fun setServerUrl(value: String) = _state.update { it.copy(serverUrl = value) }

    fun setThemeMode(mode: ThemeMode) {
        _state.update { it.copy(themeMode = mode) }
        viewModelScope.launch { prefs.setThemeMode(mode) }
    }

    fun setAppearance(appearance: AppAppearance) {
        _state.update { it.copy(appearance = appearance) }
        viewModelScope.launch { prefs.setAppearance(appearance) }
    }

    /** 检查云端是否有新版 Android APK。 */
    fun checkForUpdate(currentVersion: String) {
        if (_state.value.checkingUpdate) return
        viewModelScope.launch {
            _state.update { it.copy(checkingUpdate = true, error = null) }
            runCatching { repo.getLatestAndroidRelease() }
                .onSuccess { latest ->
                    if (latest != null && AppVersionUtil.isNewerVersion(latest.version, currentVersion)) {
                        val serverUrl = _state.value.serverUrl.ifBlank { prefs.serverUrl.first() }
                        val fullUrl = AppVersionUtil.resolveDownloadUrl(serverUrl, latest.downloadUrl)
                        _state.update {
                            it.copy(
                                checkingUpdate = false,
                                latestRelease = latest,
                                updateDownloadUrl = fullUrl,
                                message = "发现新版本 v${latest.version}",
                            )
                        }
                    } else {
                        _state.update {
                            it.copy(
                                checkingUpdate = false,
                                latestRelease = null,
                                updateDownloadUrl = null,
                                message = "当前已是最新版本 (v$currentVersion)",
                            )
                        }
                    }
                }
                .onFailure { e ->
                    _state.update {
                        it.copy(
                            checkingUpdate = false,
                            error = e.message ?: "检查更新失败",
                        )
                    }
                }
        }
    }

    /** 保存服务器地址并测试连接；切服时清空旧服 Cookie 并刷新配置。 */
    fun saveAndTestConnection() {
        viewModelScope.launch {
            runCatching { container.updateServerUrl(_state.value.serverUrl) }
            runCatching { repo.getSettings() }
                .onSuccess { loaded ->
                    container.voice.voiceMode = loaded.voiceMode?.takeIf { it.isNotBlank() } ?: VoiceTurnClient.MODE_REALTIME
                    _state.update { it.copy(settings = loaded, message = "连接正常", error = null) }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "连接失败") } }
        }
    }

    fun testDesktopModel() {
        viewModelScope.launch {
            val planner = _state.value.settings?.desktopPlannerModel
            runCatching { repo.testDesktopModel(DesktopModelTestRequest(desktopPlannerModel = planner)) }
                .onSuccess { result ->
                    val latency = result.latencyMs?.let { " (${it}ms)" } ?: ""
                    _state.update { it.copy(message = if (result.ok) "电脑操控模型测试通过$latency" else "电脑操控模型测试未通过") }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "测试失败") } }
        }
    }

    fun testTextModel() {
        viewModelScope.launch {
            val s = _state.value.settings
            val baseUrl = s?.baseUrl?.trim().orEmpty()
            if (baseUrl.isEmpty()) {
                _state.update { it.copy(error = "尚未配置对话模型地址") }
                return@launch
            }
            runCatching {
                repo.testSettings(
                    SettingsUpdateRequest(
                        baseUrl = baseUrl,
                        model = s?.model ?: "",
                        provider = s?.provider ?: "tokendance",
                    ),
                )
            }
                .onSuccess { _state.update { it.copy(message = "对话模型测试通过") } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "测试失败") } }
        }
    }

    fun setWebSearch(enabled: Boolean) = updateCapabilities(webSearch = enabled)
    fun setM5stack(enabled: Boolean) = updateCapabilities(m5stack = enabled)
    fun setDesktop(enabled: Boolean) = updateCapabilities(desktop = enabled)

    private fun updateCapabilities(
        webSearch: Boolean? = null,
        m5stack: Boolean? = null,
        desktop: Boolean? = null,
    ) {
        val s = _state.value.settings ?: return
        val request = CapabilitySettingsUpdateRequest(
            m5stackEnabled = m5stack ?: s.m5stackEnabled ?: true,
            personalKbEnabled = s.personalKbEnabled ?: true,
            weatherEnabled = s.weatherEnabled ?: true,
            webSearchEnabled = webSearch ?: s.webSearchEnabled ?: false,
            desktopEnabled = desktop ?: s.desktopEnabled,
            desktopVisionModel = s.desktopVisionModel,
            desktopPlannerModel = s.desktopPlannerModel,
        )
        viewModelScope.launch {
            runCatching { repo.updateCapabilities(request) }
                .onSuccess {
                    _state.update {
                        it.copy(
                            settings = it.settings?.copy(
                                m5stackEnabled = request.m5stackEnabled,
                                webSearchEnabled = request.webSearchEnabled,
                                desktopEnabled = request.desktopEnabled ?: it.settings.desktopEnabled,
                            ),
                        )
                    }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "更新失败") } }
        }
    }

    /** 试听当前音色，回调返回音频字节（audio/wav）。 */
    fun previewVoice(onReady: (ByteArray) -> Unit) {
        viewModelScope.launch {
            val voice = currentVoiceId()
            runCatching {
                repo.previewQwenVoice(
                    QwenVoicePreviewRequest(
                        voice = voice,
                        text = "你好，我是你的个人助理。",
                        rate = _state.value.settings?.ttsRate,
                        pitch = _state.value.settings?.ttsPitch,
                    ),
                )
            }.onSuccess { bytes -> onReady(bytes) }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "试听失败") } }
        }
    }

    private fun currentVoiceId(): String {
        val s = _state.value.settings
        if (s?.voiceMode == VoiceTurnClient.MODE_REALTIME || s?.voiceMode.isNullOrBlank()) {
            s?.rtVoice?.takeIf { it.isNotBlank() }?.let { return it }
        }
        s?.ttsVoice?.takeIf { it.isNotBlank() }?.let { return it }
        val first = _state.value.voices.firstOrNull()
        return first?.pickString("voice", "voice_id", "name", "id") ?: "mimo_default"
    }

    fun currentVoiceName(): String {
        val s = _state.value.settings
        if (s?.voiceMode == VoiceTurnClient.MODE_REALTIME || s?.voiceMode.isNullOrBlank()) {
            s?.rtVoice?.takeIf { it.isNotBlank() }?.let { return it }
        }
        return s?.ttsVoice?.takeIf { it.isNotBlank() } ?: "塔菲复刻音色"
    }

    fun consumeMessage() = _state.update { it.copy(message = null, error = null) }

    /** 退出当前口令会话并返回口令验证页。 */
    fun logout() {
        viewModelScope.launch { container.logout() }
    }

    companion object {
        fun factory(container: XiaoyuanAppContainer) = viewModelFactory {
            initializer { SettingsViewModel(container) }
        }
    }
}
