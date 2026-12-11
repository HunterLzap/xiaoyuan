package com.ryan406.xiaoyuan.data.model

import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 写接口请求 DTO 的“extra=\"forbid\" 防 422”守卫测试。
 *
 * 用与生产一致的请求编码器（ApiClientFactory.json + encodeDefaults=true、explicitNulls=false）
 * 序列化每个 Request DTO，断言产出的 JSON key 集合是后端 Pydantic 模型字段集的子集
 * （绝不包含后端未声明的多余字段），并校验审批 decision 的取值约束。
 */
class DtoSerializationTest {

    /** 与 HttpSupport 请求编码一致：包含默认值、忽略 null。 */
    private val requestJson = Json(ApiClientFactory.json) { encodeDefaults = true }

    private fun <T> keys(s: kotlinx.serialization.SerializationStrategy<T>, v: T): Set<String> =
        requestJson.encodeToJsonElement(s, v).jsonObject.keys

    @Test
    fun `chat request keys are subset of backend ChatRequest`() {
        val k = keys(ChatRequest.serializer(), ChatRequest(message = "hi"))
        assertTrue(k.all { it in setOf("message", "session_id", "use_m5stack") })
        assertTrue("message" in k)
        // session_id 为 null 时不应出现（explicitNulls=false）
        assertFalse("session_id" in k)
    }

    @Test
    fun `approval decision only allows approve deny approve_desktop_lease`() {
        val deny = keys(
            ApprovalDecisionRequest.serializer(),
            ApprovalDecisionRequest(decision = ApprovalDecisionRequest.DENY, sessionId = "s1"),
        )
        assertTrue(deny.all { it in setOf("decision", "session_id") })
        assertEquals("deny", ApprovalDecisionRequest.DENY)
        // "reject" 必须被拒绝（构造期强校验）；拒绝只用 deny
        val threw = runCatching { ApprovalDecisionRequest(decision = "reject") }.isFailure
        assertTrue("decision=reject 必须抛异常", threw)
    }

    @Test
    fun `voice and cancel and stop request keys`() {
        val voice = keys(
            VoiceRequest.serializer(),
            VoiceRequest(text = "你好", sessionId = null, turnId = "t1"),
        )
        assertTrue(voice.all { it in setOf("text", "session_id", "turn_id") })
        assertTrue("turn_id" in voice)
        assertFalse("session_id" in voice)

        val cancel = keys(ChatCancelRequest.serializer(), ChatCancelRequest(sessionId = "s", turnId = null))
        assertTrue(cancel.all { it in setOf("session_id", "turn_id") })

        val stop = keys(VoiceStopRequest.serializer(), VoiceStopRequest(sessionId = "s", turnId = "t"))
        assertEquals(setOf("session_id", "turn_id"), stop)
    }

    @Test
    fun `device preferences keys exact`() {
        val k = keys(DevicePreferencesRequest.serializer(), DevicePreferencesRequest())
        assertEquals(setOf("text", "volume", "brightness", "theme"), k)
        // 非法 theme 必须被拒绝
        assertTrue(runCatching { DevicePreferencesRequest(theme = "purple") }.isFailure)
    }

    @Test
    fun `capability settings keys subset`() {
        val allowed = setOf(
            "m5stack_enabled", "personal_kb_enabled", "weather_enabled", "web_search_enabled",
            "embedding_enabled", "desktop_enabled", "desktop_vision_model", "desktop_planner_model",
        )
        val k = keys(CapabilitySettingsUpdateRequest.serializer(), CapabilitySettingsUpdateRequest())
        assertTrue(k.all { it in allowed })
    }

    @Test
    fun `tts settings keys subset`() {
        val allowed = setOf(
            "tts_provider", "tts_base_url", "tts_api_key", "tts_use_text_connection", "tts_model",
            "tts_voice", "tts_instruction", "tts_clone_sample", "tts_rate", "tts_pitch", "tts_timeout_seconds",
        )
        val k = keys(TTSSettingsUpdateRequest.serializer(), TTSSettingsUpdateRequest())
        assertTrue(k.all { it in allowed })
    }

    @Test
    fun `connections update keys subset of 39 backend fields`() {
        val allowed = setOf(
            "voice_mode", "rt_provider", "rt_endpoint", "rt_workspace", "rt_model", "rt_voice",
            "rt_asr_model", "rt_api_key", "rt_max_continuous_turns", "rt_max_continuous_seconds",
            "rt_silence_gate_enabled", "rt_silence_gate_rms", "rt_defer_response_until_transcript",
            "rt_ack_enabled", "asr_provider", "asr_base_url", "asr_api_key", "asr_use_text_connection",
            "asr_model", "asr_language", "base_url", "api_key", "web_search_api_key", "models_protocol",
            "tts_provider", "tts_base_url", "tts_api_key", "tts_use_text_connection", "provider",
            "timeout_seconds", "max_tokens", "input_price_per_million", "output_price_per_million",
            "currency", "m5stack_enabled", "personal_kb_enabled", "tts_timeout_seconds",
            "desktop_vision_model", "desktop_planner_model",
        )
        val k = keys(ConnectionsUpdateRequest.serializer(), ConnectionsUpdateRequest())
        assertTrue("多余的 Connections 字段: ${k - allowed}", k.all { it in allowed })
        // 代表性字段必须存在
        assertTrue("voice_mode" in k)
        assertTrue("rt_model" in k)
    }

    @Test
    fun `assistant update keys subset`() {
        val allowed = setOf(
            "system_prompt", "agent_profile", "model", "tts_provider", "tts_model", "tts_voice",
            "tts_instruction", "tts_clone_sample", "tts_rate", "tts_pitch", "tts_timeout_seconds",
            "weather_enabled", "weather_default_city",
        )
        val k = keys(AssistantUpdateRequest.serializer(), AssistantUpdateRequest())
        assertTrue(k.all { it in allowed })
    }

    @Test
    fun `knowledge and voice preview and library keys`() {
        val search = keys(
            PersonalKnowledgeSearchRequest.serializer(),
            PersonalKnowledgeSearchRequest(query = "q"),
        )
        assertTrue(search.all { it in setOf("query", "top_k", "group", "hybrid", "library_id") })

        val preview = keys(
            QwenVoicePreviewRequest.serializer(),
            QwenVoicePreviewRequest(voice = "Tina"),
        )
        assertTrue(preview.all { it in setOf("voice", "text", "rate", "pitch") })

        val lib = keys(LibraryCreateRequest.serializer(), LibraryCreateRequest(name = "库"))
        assertEquals(setOf("name"), lib)

        val rename = keys(SessionRenameRequest.serializer(), SessionRenameRequest(title = "t"))
        assertEquals(setOf("title"), rename)
    }
}
