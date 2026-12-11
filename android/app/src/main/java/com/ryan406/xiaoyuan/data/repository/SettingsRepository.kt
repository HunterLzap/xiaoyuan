package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.AssistantUpdateRequest
import com.ryan406.xiaoyuan.data.model.CapabilitySettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.ChatResponse
import com.ryan406.xiaoyuan.data.model.ConnectionsUpdateRequest
import com.ryan406.xiaoyuan.data.model.DesktopModelTestRequest
import com.ryan406.xiaoyuan.data.model.DesktopModelTestResult
import com.ryan406.xiaoyuan.data.model.QwenVoicePreviewRequest
import com.ryan406.xiaoyuan.data.model.QwenVoicesResponse
import com.ryan406.xiaoyuan.data.model.SettingsResponse
import com.ryan406.xiaoyuan.data.model.SettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.TTSSettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.ToolEnabledUpdateRequest
import com.ryan406.xiaoyuan.data.model.ToolsResponse
import com.ryan406.xiaoyuan.data.model.TtsSettingsResponse
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** 云端最新 Android 客户端发布信息。 */
data class AndroidReleaseInfo(
    val version: String,
    val downloadUrl: String,
    val notes: String = "",
)

/** 设置仓库：读取/保存分组设置、TTS、测试、声音预览、工具开关与版本检查。 */
class SettingsRepository(private val http: HttpSupport) {

    private val json = http.json

    suspend fun getSettings(): SettingsResponse =
        json.decodeFromString(SettingsResponse.serializer(), http.getText("/api/settings"))

    suspend fun getTtsSettings(): TtsSettingsResponse =
        json.decodeFromString(TtsSettingsResponse.serializer(), http.getText("/api/settings/tts"))

    suspend fun updateCapabilities(request: CapabilitySettingsUpdateRequest): JsonObject {
        val body = http.encodeRequest(CapabilitySettingsUpdateRequest.serializer(), request)
        return json.parseToJsonElement(http.sendJson("PUT", "/api/settings/capabilities", body)).jsonObject
    }

    suspend fun updateAssistant(request: AssistantUpdateRequest): JsonObject {
        val body = http.encodeRequest(AssistantUpdateRequest.serializer(), request)
        return json.parseToJsonElement(http.sendJson("PUT", "/api/settings/assistant", body)).jsonObject
    }

    suspend fun updateConnections(request: ConnectionsUpdateRequest): JsonObject {
        val body = http.encodeRequest(ConnectionsUpdateRequest.serializer(), request)
        return json.parseToJsonElement(http.sendJson("PUT", "/api/settings/connections", body)).jsonObject
    }

    suspend fun updateTts(request: TTSSettingsUpdateRequest): TtsSettingsResponse {
        val body = http.encodeRequest(TTSSettingsUpdateRequest.serializer(), request)
        return json.decodeFromString(
            TtsSettingsResponse.serializer(),
            http.sendJson("PUT", "/api/settings/tts", body),
        )
    }

    suspend fun testSettings(request: SettingsUpdateRequest): ChatResponse {
        val body = http.encodeRequest(SettingsUpdateRequest.serializer(), request)
        return json.decodeFromString(ChatResponse.serializer(), http.sendJson("POST", "/api/settings/test", body))
    }

    suspend fun testDesktopModel(request: DesktopModelTestRequest): DesktopModelTestResult {
        val body = http.encodeRequest(DesktopModelTestRequest.serializer(), request)
        return json.decodeFromString(
            DesktopModelTestResult.serializer(),
            http.sendJson("POST", "/api/settings/desktop-model/test", body),
        )
    }

    suspend fun listQwenVoices(targetModel: String? = null): QwenVoicesResponse {
        val query = if (targetModel != null) listOf("target_model" to targetModel) else emptyList()
        return json.decodeFromString(QwenVoicesResponse.serializer(), http.getText("/api/voices/qwen", query))
    }

    /** 声音试听：返回音频字节（audio/wav）。 */
    suspend fun previewQwenVoice(request: QwenVoicePreviewRequest): ByteArray {
        val body = http.encodeRequest(QwenVoicePreviewRequest.serializer(), request)
        return http.sendBytes("POST", "/api/voices/qwen/preview", body)
    }

    suspend fun listTools(): ToolsResponse =
        json.decodeFromString(ToolsResponse.serializer(), http.getText("/api/tools"))

    suspend fun setToolEnabled(name: String, enabled: Boolean): ToolsResponse {
        val body = http.encodeRequest(ToolEnabledUpdateRequest.serializer(), ToolEnabledUpdateRequest(enabled))
        return json.decodeFromString(
            ToolsResponse.serializer(),
            http.sendJson("PUT", "/api/tools/$name/enabled", body),
        )
    }

    /** 查询云端最新 Android 客户端版本（`GET /api/releases/latest?platform=android`）。 */
    suspend fun getLatestAndroidRelease(): AndroidReleaseInfo? {
        val root = http.getJson("/api/releases/latest", listOf("platform" to "android")).jsonObject
        val latest = root["latest"] as? JsonObject ?: return null
        val version = latest["version"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
        val downloadUrl = latest["download_url"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
        if (version.isEmpty() || downloadUrl.isEmpty()) return null
        val notes = latest["notes"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
        return AndroidReleaseInfo(version = version, downloadUrl = downloadUrl, notes = notes)
    }
}
