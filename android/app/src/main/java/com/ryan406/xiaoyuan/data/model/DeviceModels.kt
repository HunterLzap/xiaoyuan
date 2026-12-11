package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 设备（Devices） ============================

/**
 * PUT /api/devices/preferences 请求体（DevicePreferences）。
 * theme 仅允许 "dark" | "light"。
 */
@Serializable
data class DevicePreferencesRequest(
    val text: String = "已连接电脑服务",
    val volume: Int = 30,
    val brightness: Int = 60,
    val theme: String = "dark",
) {
    init {
        require(theme == "dark" || theme == "light") { "theme 必须为 dark 或 light" }
        require(volume in 0..100) { "volume 必须在 0..100" }
        require(brightness in 10..100) { "brightness 必须在 10..100" }
    }
}

/** GET /health 中的 desktop_nodes 项。 */
@Serializable
data class DesktopNode(
    @SerialName("node_id") val nodeId: String? = null,
    val name: String? = null,
    val os: String? = null,
    val online: Boolean = false,
    @SerialName("is_default") val isDefault: Boolean = false,
    val screen: JsonObject? = null,
    @SerialName("connected_at") val connectedAt: String? = null,
    @SerialName("last_seen_at") val lastSeenAt: String? = null,
)

/** GET /health 响应（读取 desktop_nodes 等）。 */
@Serializable
data class HealthResponse(
    val status: String? = null,
    val configured: Boolean = false,
    @SerialName("missing_config") val missingConfig: List<String> = emptyList(),
    val provider: String? = null,
    val model: String? = null,
    @SerialName("upstream_verified") val upstreamVerified: Boolean = false,
    @SerialName("m5stack_enabled") val m5stackEnabled: Boolean? = null,
    @SerialName("desktop_enabled") val desktopEnabled: Boolean? = null,
    @SerialName("device_connected") val deviceConnected: Boolean = false,
    @SerialName("desktop_online_nodes") val desktopOnlineNodes: Int = 0,
    @SerialName("desktop_nodes") val desktopNodes: List<DesktopNode> = emptyList(),
)

/** GET /api/devices 响应（DeviceHub.public()，字段宽松建模）。 */
@Serializable
data class DeviceStatusResponse(
    @SerialName("gateway_running") val gatewayRunning: Boolean = false,
    @SerialName("gateway_port") val gatewayPort: Int? = null,
    @SerialName("public_origin") val publicOrigin: String? = null,
    @SerialName("ota_url") val otaUrl: String? = null,
    @SerialName("lan_candidates") val lanCandidates: List<String> = emptyList(),
    val setup: JsonObject? = null,
    val preferences: DevicePreferencesRequest? = null,
    val connected: Boolean = false,
    val ready: Boolean = false,
    val tools: List<String> = emptyList(),
    @SerialName("server_info") val serverInfo: JsonObject? = null,
    @SerialName("last_bootstrap") val lastBootstrap: String? = null,
    @SerialName("last_connected") val lastConnected: String? = null,
    @SerialName("last_error") val lastError: String? = null,
    @SerialName("last_application") val lastApplication: JsonObject? = null,
    @SerialName("device_status") val deviceStatus: JsonObject? = null,
    @SerialName("local_ota_url") val localOtaUrl: String? = null,
    val speech: JsonObject? = null,
    @SerialName("last_utterance") val lastUtterance: JsonObject? = null,
)

/** POST /api/devices/volume/apply 响应 {volume, verified}。 */
@Serializable
data class DeviceVolumeApplyResult(
    val volume: Int? = null,
    val verified: Boolean? = null,
)
