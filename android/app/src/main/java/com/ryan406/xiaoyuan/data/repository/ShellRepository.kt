package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.voice.VoiceTurnClient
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

/**
 * 薄壳极简网络仓库：仅保留原生语音模式同步与 Android 版本检查。
 */
class ShellRepository(private val http: HttpSupport) {

    /** 读取服务端 `voice_mode`（`realtime` | `pipeline`），读取失败回退实时主线。 */
    suspend fun getVoiceMode(): String {
        val root = http.getJson("/api/settings").jsonObject
        val mode = root["voice_mode"]?.jsonPrimitive?.contentOrNull?.trim()
        return if (!mode.isNullOrEmpty()) mode else VoiceTurnClient.MODE_REALTIME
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
