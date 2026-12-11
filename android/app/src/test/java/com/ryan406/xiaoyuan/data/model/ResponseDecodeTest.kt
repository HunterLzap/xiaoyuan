package com.ryan406.xiaoyuan.data.model

import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 真实后端格式反序列化回归测试（对应 voice_profiles 崩溃修复）。
 *
 * - `GET /api/settings`、`GET /api/settings/tts` 的 `voice_profiles` 实为按 scope 字符串索引的
 *   JSON 对象 `{scope_key: {...}}`（后端 `VoiceProfileStore.all_profiles() -> dict[str, dict]`），
 *   DTO 必须用 `Map<String, JsonObject>` 才能解析，且需忽略 `environment_overrides` 等额外字段。
 * - 个人资料 `_public` 行含 `group_name`（非 `group`），PersonalDocument 需按 `group_name` 映射。
 */
class ResponseDecodeTest {

    private val json = ApiClientFactory.json

    private val settingsPayload = """
        {
          "provider": "tokendance",
          "base_url": "https://api.example.com/v1",
          "model": "gpt-4o-mini",
          "models_protocol": "auto",
          "timeout_seconds": 30.0,
          "max_tokens": null,
          "currency": "CNY",
          "m5stack_enabled": true,
          "personal_kb_enabled": true,
          "weather_enabled": true,
          "web_search_enabled": false,
          "embedding_enabled": false,
          "desktop_enabled": true,
          "desktop_vision_model": null,
          "desktop_planner_model": "qwen3.5-plus",
          "system_prompt": "你是小圆",
          "agent_profile": null,
          "voice_mode": "realtime",
          "rt_provider": "bailian",
          "rt_model": "qwen-audio-3.1-realtime-flash",
          "tts_provider": "mimo",
          "tts_model": "mimo-v2.5-tts",
          "tts_voice": "mimo_default",
          "selected_tool_ids": ["web_search"],
          "selected_kb_ids": ["kb-1", "kb-2"],
          "active_model": "qwen-audio-3.1-realtime-flash",
          "active_provider": "bailian",
          "configured": true,
          "environment_overrides": [],
          "some_future_field": {"nested": true},
          "voice_profiles": {
            "realtime:bailian:qwen-audio-3.1-realtime-flash": {"voice": "Tina"},
            "tts:mimo:mimo-v2.5-tts": {"voice": "mimo_default"}
          }
        }
    """.trimIndent()

    @Test
    fun `SettingsResponse decodes voice_profiles as map and ignores extra fields`() {
        val settings = json.decodeFromString(SettingsResponse.serializer(), settingsPayload)

        assertEquals(2, settings.voiceProfiles.size)
        assertTrue(settings.voiceProfiles.containsKey("realtime:bailian:qwen-audio-3.1-realtime-flash"))
        assertEquals(
            "mimo_default",
            settings.voiceProfiles.getValue("tts:mimo:mimo-v2.5-tts")["voice"]?.jsonPrimitive?.content,
        )
        // 其它真实字段
        assertEquals("bailian", settings.activeProvider)
        assertEquals(listOf("kb-1", "kb-2"), settings.selectedKbIds)
        assertEquals(listOf("web_search"), settings.selectedToolIds)
        assertEquals(true, settings.configured)
    }

    private val ttsPayload = """
        {
          "tts_provider": "mimo",
          "tts_base_url": "https://tokendance.space/gateway/v1",
          "tts_model": "mimo-v2.5-tts",
          "tts_voice": "mimo_default",
          "tts_instruction": "",
          "tts_clone_sample": "",
          "tts_rate": 1.0,
          "tts_pitch": 0.0,
          "tts_timeout_seconds": 60.0,
          "configured": true,
          "environment_overrides": [],
          "voice_profiles": {
            "realtime:bailian:qwen-audio-3.1-realtime-flash": {"voice": "Tina"},
            "tts:mimo:mimo-v2.5-tts": {"voice": "mimo_default"}
          }
        }
    """.trimIndent()

    @Test
    fun `TtsSettingsResponse decodes voice_profiles as map`() {
        val tts = json.decodeFromString(TtsSettingsResponse.serializer(), ttsPayload)
        assertEquals(2, tts.voiceProfiles.size)
        assertEquals("mimo_default", tts.ttsVoice)
        assertEquals(1.0, tts.ttsRate ?: 0.0, 1e-9)
    }

    @Test
    fun `empty voice_profiles object decodes to empty map`() {
        val settings = json.decodeFromString(
            SettingsResponse.serializer(),
            """{"voice_profiles": {}}""",
        )
        assertTrue(settings.voiceProfiles.isEmpty())
    }

    @Test
    fun `PersonalDocument maps backend group_name key`() {
        val docJson = """
            {
              "id": "doc-1",
              "title": "设计说明",
              "filename": "design.md",
              "group_name": "研发资料",
              "library_id": "lib-1",
              "created_at": "2026-11-30T10:00:00Z",
              "updated_at": "2026-11-30T10:05:00Z",
              "chunks": 12,
              "status": "ready",
              "version": "2026-11-30T10:05:00Z",
              "size": 4096,
              "vector_count": 12
            }
        """.trimIndent()
        val doc = json.decodeFromString(PersonalDocument.serializer(), docJson)
        assertEquals("研发资料", doc.group)
        assertEquals("doc-1", doc.id)
        assertEquals(12, doc.chunks)
        assertEquals("ready", doc.status)
    }

    @Test
    fun `PersonalDocument group null when group_name absent`() {
        val doc = json.decodeFromString(PersonalDocument.serializer(), """{"id": "d2"}""")
        assertNull(doc.group)
    }
}
