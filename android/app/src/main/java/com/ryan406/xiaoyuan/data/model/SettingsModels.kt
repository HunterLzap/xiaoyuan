package com.ryan406.xiaoyuan.data.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ============================ 设置（Settings）请求体 ============================

/** PUT /api/settings/capabilities 请求体（CapabilitySettingsUpdate）。 */
@Serializable
data class CapabilitySettingsUpdateRequest(
    @SerialName("m5stack_enabled") val m5stackEnabled: Boolean = true,
    @SerialName("personal_kb_enabled") val personalKbEnabled: Boolean = true,
    @SerialName("weather_enabled") val weatherEnabled: Boolean = true,
    @SerialName("web_search_enabled") val webSearchEnabled: Boolean = false,
    @SerialName("embedding_enabled") val embeddingEnabled: Boolean? = null,
    @SerialName("desktop_enabled") val desktopEnabled: Boolean? = null,
    @SerialName("desktop_vision_model") val desktopVisionModel: String? = null,
    @SerialName("desktop_planner_model") val desktopPlannerModel: String? = null,
)

/** PUT /api/settings/tts 请求体（TTSSettingsUpdate）。 */
@Serializable
data class TTSSettingsUpdateRequest(
    @SerialName("tts_provider") val ttsProvider: String = "mimo",
    @SerialName("tts_base_url") val ttsBaseUrl: String = "https://tokendance.space/gateway/v1",
    @SerialName("tts_api_key") val ttsApiKey: String? = null,
    @SerialName("tts_use_text_connection") val ttsUseTextConnection: Boolean? = null,
    @SerialName("tts_model") val ttsModel: String = "mimo-v2.5-tts",
    @SerialName("tts_voice") val ttsVoice: String = "mimo_default",
    @SerialName("tts_instruction") val ttsInstruction: String = "",
    @SerialName("tts_clone_sample") val ttsCloneSample: String = "",
    @SerialName("tts_rate") val ttsRate: Double = 1.0,
    @SerialName("tts_pitch") val ttsPitch: Double = 0.0,
    @SerialName("tts_timeout_seconds") val ttsTimeoutSeconds: Double = 60.0,
)

/** PUT /api/settings/connections 请求体（ConnectionsUpdate，字段全量覆盖以匹配 extra="forbid"）。 */
@Serializable
data class ConnectionsUpdateRequest(
    @SerialName("voice_mode") val voiceMode: String = "realtime",
    @SerialName("rt_provider") val rtProvider: String = "bailian",
    @SerialName("rt_endpoint") val rtEndpoint: String = "",
    @SerialName("rt_workspace") val rtWorkspace: String = "",
    @SerialName("rt_model") val rtModel: String = "qwen-audio-3.1-realtime-flash",
    @SerialName("rt_voice") val rtVoice: String = "Tina",
    @SerialName("rt_asr_model") val rtAsrModel: String = "whisper-1",
    @SerialName("rt_api_key") val rtApiKey: String? = null,
    @SerialName("rt_max_continuous_turns") val rtMaxContinuousTurns: Int? = null,
    @SerialName("rt_max_continuous_seconds") val rtMaxContinuousSeconds: Int? = null,
    @SerialName("rt_silence_gate_enabled") val rtSilenceGateEnabled: Boolean? = null,
    @SerialName("rt_silence_gate_rms") val rtSilenceGateRms: Double? = null,
    @SerialName("rt_defer_response_until_transcript") val rtDeferResponseUntilTranscript: Boolean? = null,
    @SerialName("rt_ack_enabled") val rtAckEnabled: Boolean? = null,
    @SerialName("asr_provider") val asrProvider: String = "openai",
    @SerialName("asr_base_url") val asrBaseUrl: String = "",
    @SerialName("asr_api_key") val asrApiKey: String? = null,
    @SerialName("asr_use_text_connection") val asrUseTextConnection: Boolean? = null,
    @SerialName("asr_model") val asrModel: String = "whisper-1",
    @SerialName("asr_language") val asrLanguage: String = "zh",
    @SerialName("base_url") val baseUrl: String? = null,
    @SerialName("api_key") val apiKey: String? = null,
    @SerialName("web_search_api_key") val webSearchApiKey: String? = null,
    @SerialName("models_protocol") val modelsProtocol: String = "auto",
    @SerialName("tts_provider") val ttsProvider: String = "mimo",
    @SerialName("tts_base_url") val ttsBaseUrl: String? = null,
    @SerialName("tts_api_key") val ttsApiKey: String? = null,
    @SerialName("tts_use_text_connection") val ttsUseTextConnection: Boolean? = null,
    val provider: String = "tokendance",
    @SerialName("timeout_seconds") val timeoutSeconds: Double = 30.0,
    @SerialName("max_tokens") val maxTokens: Int? = null,
    @SerialName("input_price_per_million") val inputPricePerMillion: Double? = null,
    @SerialName("output_price_per_million") val outputPricePerMillion: Double? = null,
    val currency: String = "CNY",
    @SerialName("m5stack_enabled") val m5stackEnabled: Boolean = true,
    @SerialName("personal_kb_enabled") val personalKbEnabled: Boolean = true,
    @SerialName("tts_timeout_seconds") val ttsTimeoutSeconds: Double = 60.0,
    @SerialName("desktop_vision_model") val desktopVisionModel: String? = null,
    @SerialName("desktop_planner_model") val desktopPlannerModel: String? = null,
)

/** PUT /api/settings/assistant 请求体（AssistantUpdate）。 */
@Serializable
data class AssistantUpdateRequest(
    @SerialName("system_prompt") val systemPrompt: String? = null,
    @SerialName("agent_profile") val agentProfile: String? = null,
    val model: String = "",
    @SerialName("tts_provider") val ttsProvider: String? = null,
    @SerialName("tts_model") val ttsModel: String = "mimo-v2.5-tts",
    @SerialName("tts_voice") val ttsVoice: String = "mimo_default",
    @SerialName("tts_instruction") val ttsInstruction: String = "",
    @SerialName("tts_clone_sample") val ttsCloneSample: String = "",
    @SerialName("tts_rate") val ttsRate: Double = 1.0,
    @SerialName("tts_pitch") val ttsPitch: Double = 0.0,
    @SerialName("tts_timeout_seconds") val ttsTimeoutSeconds: Double = 60.0,
    @SerialName("weather_enabled") val weatherEnabled: Boolean? = null,
    @SerialName("weather_default_city") val weatherDefaultCity: String? = null,
)

/** PUT /api/assistant/selection 请求体（AssistantSelectionUpdate）。 */
@Serializable
data class AssistantSelectionUpdateRequest(
    @SerialName("selected_tool_ids") val selectedToolIds: List<String> = emptyList(),
    @SerialName("selected_kb_ids") val selectedKbIds: List<String> = emptyList(),
)

/** POST /api/settings/test 请求体（SettingsUpdate）。base_url 必填。 */
@Serializable
data class SettingsUpdateRequest(
    val provider: String = "tokendance",
    @SerialName("base_url") val baseUrl: String,
    val model: String = "",
    @SerialName("models_protocol") val modelsProtocol: String = "auto",
    @SerialName("api_key") val apiKey: String? = null,
    @SerialName("timeout_seconds") val timeoutSeconds: Double = 30.0,
    @SerialName("max_tokens") val maxTokens: Int? = null,
    @SerialName("input_price_per_million") val inputPricePerMillion: Double? = null,
    @SerialName("output_price_per_million") val outputPricePerMillion: Double? = null,
    val currency: String = "CNY",
    @SerialName("m5stack_enabled") val m5stackEnabled: Boolean = true,
)

/** POST /api/settings/desktop-model/test 请求体（DesktopModelTestRequest）。 */
@Serializable
data class DesktopModelTestRequest(
    @SerialName("desktop_planner_model") val desktopPlannerModel: String? = null,
)

/** POST /api/voices/qwen/preview 请求体（QwenVoicePreview）。 */
@Serializable
data class QwenVoicePreviewRequest(
    val voice: String,
    val text: String = "你好，我是你的个人助理。",
    val rate: Double? = null,
    val pitch: Double? = null,
)

/** PUT /api/tools/{name}/enabled 请求体（ToolEnabledUpdate）。 */
@Serializable
data class ToolEnabledUpdateRequest(
    val enabled: Boolean,
)

// ============================ 设置相关响应体 ============================

/** GET /api/settings 响应（取关键字段；voice_profiles 为按 scope 字符串索引的对象）。 */
@Serializable
data class SettingsResponse(
    val provider: String? = null,
    @SerialName("base_url") val baseUrl: String? = null,
    val model: String? = null,
    @SerialName("models_protocol") val modelsProtocol: String? = null,
    @SerialName("timeout_seconds") val timeoutSeconds: Double? = null,
    @SerialName("max_tokens") val maxTokens: Int? = null,
    val currency: String? = null,
    @SerialName("m5stack_enabled") val m5stackEnabled: Boolean? = null,
    @SerialName("personal_kb_enabled") val personalKbEnabled: Boolean? = null,
    @SerialName("weather_enabled") val weatherEnabled: Boolean? = null,
    @SerialName("web_search_enabled") val webSearchEnabled: Boolean? = null,
    @SerialName("embedding_enabled") val embeddingEnabled: Boolean? = null,
    @SerialName("desktop_enabled") val desktopEnabled: Boolean? = null,
    @SerialName("desktop_vision_model") val desktopVisionModel: String? = null,
    @SerialName("desktop_planner_model") val desktopPlannerModel: String? = null,
    @SerialName("system_prompt") val systemPrompt: String? = null,
    @SerialName("agent_profile") val agentProfile: String? = null,
    @SerialName("voice_mode") val voiceMode: String? = null,
    @SerialName("rt_provider") val rtProvider: String? = null,
    @SerialName("rt_endpoint") val rtEndpoint: String? = null,
    @SerialName("rt_workspace") val rtWorkspace: String? = null,
    @SerialName("rt_model") val rtModel: String? = null,
    @SerialName("rt_voice") val rtVoice: String? = null,
    @SerialName("rt_asr_model") val rtAsrModel: String? = null,
    @SerialName("asr_provider") val asrProvider: String? = null,
    @SerialName("asr_base_url") val asrBaseUrl: String? = null,
    @SerialName("asr_model") val asrModel: String? = null,
    @SerialName("asr_language") val asrLanguage: String? = null,
    @SerialName("tts_provider") val ttsProvider: String? = null,
    @SerialName("tts_model") val ttsModel: String? = null,
    @SerialName("tts_voice") val ttsVoice: String? = null,
    @SerialName("tts_rate") val ttsRate: Double? = null,
    @SerialName("tts_pitch") val ttsPitch: Double? = null,
    @SerialName("tts_timeout_seconds") val ttsTimeoutSeconds: Double? = null,
    @SerialName("selected_tool_ids") val selectedToolIds: List<String> = emptyList(),
    @SerialName("selected_kb_ids") val selectedKbIds: List<String> = emptyList(),
    @SerialName("active_model") val activeModel: String? = null,
    @SerialName("active_provider") val activeProvider: String? = null,
    val configured: Boolean? = null,
    @SerialName("voice_profiles") val voiceProfiles: Map<String, JsonObject> = emptyMap(),
)

/** GET /api/settings/tts 响应。 */
@Serializable
data class TtsSettingsResponse(
    @SerialName("tts_provider") val ttsProvider: String? = null,
    @SerialName("tts_base_url") val ttsBaseUrl: String? = null,
    @SerialName("tts_model") val ttsModel: String? = null,
    @SerialName("tts_voice") val ttsVoice: String? = null,
    @SerialName("tts_instruction") val ttsInstruction: String? = null,
    @SerialName("tts_clone_sample") val ttsCloneSample: String? = null,
    @SerialName("tts_rate") val ttsRate: Double? = null,
    @SerialName("tts_pitch") val ttsPitch: Double? = null,
    @SerialName("tts_timeout_seconds") val ttsTimeoutSeconds: Double? = null,
    val configured: Boolean? = null,
    @SerialName("voice_profiles") val voiceProfiles: Map<String, JsonObject> = emptyMap(),
)

/** POST /api/settings/desktop-model/test 响应。 */
@Serializable
data class DesktopModelTestResult(
    val ok: Boolean = false,
    val model: String? = null,
    val provider: String? = null,
    @SerialName("native_vision") val nativeVision: Boolean? = null,
    @SerialName("latency_ms") val latencyMs: Long? = null,
    val reply: String? = null,
)

/** GET /api/tools 与 PUT /api/tools/{name}/enabled 响应。 */
@Serializable
data class ToolsResponse(
    val tools: List<JsonObject> = emptyList(),
    @SerialName("conversation_integration") val conversationIntegration: Boolean? = null,
    @SerialName("automatic_permissions") val automaticPermissions: List<String> = emptyList(),
    @SerialName("supported_file_types") val supportedFileTypes: List<String> = emptyList(),
)

/** GET /api/voices/qwen 响应。 */
@Serializable
data class QwenVoicesResponse(
    val voices: List<JsonObject> = emptyList(),
)
