package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.DevicePreferencesRequest
import com.ryan406.xiaoyuan.data.model.DeviceStatusResponse
import com.ryan406.xiaoyuan.data.model.DeviceVolumeApplyResult
import com.ryan406.xiaoyuan.data.model.HealthResponse

/**
 * 设备仓库：/health（desktop_nodes）、/api/devices、偏好保存与下发。
 *
 * 下发封装遵循后端契约：必须先 PUT /api/devices/preferences 保存，再调用无请求体的
 * POST /api/devices/volume/apply 或 POST /api/devices/apply。
 */
class DeviceRepository(private val http: HttpSupport) {

    private val json = http.json

    suspend fun health(): HealthResponse =
        json.decodeFromString(HealthResponse.serializer(), http.getText("/health"))

    suspend fun listDevices(): DeviceStatusResponse =
        json.decodeFromString(DeviceStatusResponse.serializer(), http.getText("/api/devices"))

    /** 仅保存偏好，不触发硬件下发。 */
    suspend fun savePreferences(preferences: DevicePreferencesRequest): DeviceStatusResponse {
        val body = http.encodeRequest(DevicePreferencesRequest.serializer(), preferences)
        return json.decodeFromString(
            DeviceStatusResponse.serializer(),
            http.sendJson("PUT", "/api/devices/preferences", body),
        )
    }

    /** 保存偏好后再下发音量（先 PUT preferences，再 POST volume/apply）。 */
    suspend fun applyVolume(preferences: DevicePreferencesRequest): DeviceVolumeApplyResult {
        savePreferences(preferences)
        val text = http.sendJson("POST", "/api/devices/volume/apply")
        return json.decodeFromString(DeviceVolumeApplyResult.serializer(), text)
    }

    /** 保存偏好后再下发亮度/主题/屏幕文字（先 PUT preferences，再 POST apply）。 */
    suspend fun apply(preferences: DevicePreferencesRequest): DeviceStatusResponse {
        savePreferences(preferences)
        return json.decodeFromString(
            DeviceStatusResponse.serializer(),
            http.sendJson("POST", "/api/devices/apply"),
        )
    }
}
