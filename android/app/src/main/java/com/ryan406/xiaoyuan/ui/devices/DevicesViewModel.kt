package com.ryan406.xiaoyuan.ui.devices

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.data.model.DesktopNode
import com.ryan406.xiaoyuan.data.model.DevicePreferencesRequest
import com.ryan406.xiaoyuan.data.model.DeviceStatusResponse
import com.ryan406.xiaoyuan.data.model.TTSSettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.TtsSettingsResponse
import com.ryan406.xiaoyuan.ui.util.pickString
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlin.math.roundToInt

data class DevicesUiState(
    val tab: Int = 0,
    val nodes: List<DesktopNode> = emptyList(),
    val device: DeviceStatusResponse? = null,
    val volume: Int = 75,
    val brightness: Int = 60,
    val theme: String = "dark",
    val rate: Double = 1.0,
    val pitch: Double = 0.0,
    val firmware: String? = null,
    val loading: Boolean = false,
    val message: String? = null,
    val error: String? = null,
)

/** 设备页：电脑节点清单 + 硬件声音/屏幕设置。 */
class DevicesViewModel(container: XiaoyuanAppContainer) : ViewModel() {

    private val devices = container.repositories.devices
    private val settings = container.repositories.settings
    private val _state = MutableStateFlow(DevicesUiState())
    val state: StateFlow<DevicesUiState> = _state.asStateFlow()

    private var tts: TtsSettingsResponse? = null
    private var deviceText: String = "已连接电脑服务"

    init {
        load()
    }

    fun load() {
        viewModelScope.launch {
            _state.update { it.copy(loading = true, error = null) }
            runCatching { devices.health() }
                .onSuccess { h -> _state.update { it.copy(nodes = h.desktopNodes) } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载电脑列表失败") } }

            runCatching { devices.listDevices() }
                .onSuccess { d ->
                    val prefs = d.preferences
                    deviceText = prefs?.text ?: "已连接电脑服务"
                    _state.update {
                        it.copy(
                            device = d,
                            volume = prefs?.volume ?: it.volume,
                            brightness = prefs?.brightness ?: it.brightness,
                            theme = prefs?.theme ?: it.theme,
                            firmware = extractFirmware(d),
                        )
                    }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "加载设备失败") } }

            runCatching { settings.getTtsSettings() }
                .onSuccess { t ->
                    tts = t
                    _state.update { it.copy(rate = t.ttsRate ?: 1.0, pitch = t.ttsPitch ?: 0.0) }
                }

            _state.update { it.copy(loading = false) }
        }
    }

    fun selectTab(index: Int) {
        _state.update { it.copy(tab = index) }
    }

    fun setVolume(value: Int) = _state.update { it.copy(volume = value.coerceIn(0, 100)) }

    fun setBrightness(value: Int) = _state.update { it.copy(brightness = value.coerceIn(10, 100)) }

    fun setThemeChoice(theme: String) = _state.update { it.copy(theme = theme) }

    fun setRate(value: Double) = _state.update { it.copy(rate = value.coerceIn(0.5, 2.0)) }

    fun setPitch(value: Double) = _state.update { it.copy(pitch = value.coerceIn(-8.0, 8.0).roundToInt().toDouble()) }

    fun resetTuning() = _state.update { it.copy(rate = 1.0, pitch = 0.0) }

    private fun buildPreferences(volume: Int = _state.value.volume): DevicePreferencesRequest =
        DevicePreferencesRequest(
            text = deviceText,
            volume = volume.coerceIn(0, 100),
            brightness = _state.value.brightness.coerceIn(10, 100),
            theme = if (_state.value.theme == "light") "light" else "dark",
        )

    fun applyVolume() {
        viewModelScope.launch {
            runCatching { devices.applyVolume(buildPreferences(_state.value.volume)) }
                .onSuccess { result ->
                    val verified = if (result.verified == true) "已生效" else "已下发"
                    _state.update { it.copy(message = "设备音量 ${result.volume ?: _state.value.volume}% · $verified") }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "音量下发失败") } }
        }
    }

    fun saveTuning() {
        viewModelScope.launch {
            val current = tts ?: runCatching { settings.getTtsSettings() }.getOrNull()?.also { tts = it }
            if (current == null) {
                _state.update { it.copy(error = "尚未加载当前声音配置，请刷新后再保存") }
                return@launch
            }
            val request = TTSSettingsUpdateRequest(
                ttsProvider = current.ttsProvider ?: "mimo",
                ttsBaseUrl = current.ttsBaseUrl ?: "https://tokendance.space/gateway/v1",
                ttsModel = current.ttsModel ?: "mimo-v2.5-tts",
                ttsVoice = current.ttsVoice ?: "mimo_default",
                ttsInstruction = current.ttsInstruction ?: "",
                ttsCloneSample = current.ttsCloneSample ?: "",
                ttsRate = _state.value.rate,
                ttsPitch = _state.value.pitch,
                ttsTimeoutSeconds = current.ttsTimeoutSeconds ?: 60.0,
            )
            runCatching { settings.updateTts(request) }
                .onSuccess { updated ->
                    tts = updated
                    _state.update { it.copy(message = "语速与音调已保存") }
                }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "保存失败") } }
        }
    }

    fun applyScreen() {
        viewModelScope.launch {
            runCatching { devices.apply(buildPreferences()) }
                .onSuccess { _state.update { it.copy(message = "已下发屏幕设置") } }
                .onFailure { e -> _state.update { it.copy(error = e.message ?: "屏幕设置下发失败") } }
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null, error = null) }

    private fun extractFirmware(device: DeviceStatusResponse): String? {
        val candidates = listOfNotNull(device.deviceStatus, device.setup, device.serverInfo)
        for (obj in candidates) {
            obj.str("firmware_version")?.let { return it }
            obj.str("firmware")?.let { return it }
            obj.str("version")?.let { return it }
        }
        return null
    }

    private fun JsonObject.str(key: String): String? = pickString(key)

    companion object {
        fun factory(container: XiaoyuanAppContainer) = viewModelFactory {
            initializer { DevicesViewModel(container) }
        }
    }
}
