package com.ryan406.xiaoyuan.data.repository

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.concurrent.TimeUnit

/**
 * 端到端反序列化回归：SettingsRepository.getSettings 解析真实 `GET /api/settings` 负载
 * （`voice_profiles` 为 JSON 对象），修复前会抛 “Expected start of the array”。
 */
class SettingsRepositoryDecodeTest {

    private lateinit var server: MockWebServer

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun repo(): SettingsRepository {
        val provider = object : BaseUrlProvider {
            override suspend fun baseUrl(): String = server.url("/").toString()
        }
        return SettingsRepository(HttpSupport(baseUrlProvider = provider))
    }

    @Test
    fun `getSettings decodes voice_profiles object`() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """
                {
                  "provider": "tokendance",
                  "active_model": "qwen",
                  "active_provider": "bailian",
                  "environment_overrides": [],
                  "voice_profiles": {
                    "realtime:bailian:qwen-audio-3.1-realtime-flash": {"voice": "Tina"},
                    "tts:mimo:mimo-v2.5-tts": {"voice": "mimo_default"}
                  }
                }
                """.trimIndent(),
            ),
        )

        val settings = repo().getSettings()

        val req = server.takeRequest(2, TimeUnit.SECONDS)!!
        assertEquals("/api/settings", req.path)
        assertEquals(2, settings.voiceProfiles.size)
        assertTrue(settings.voiceProfiles.containsKey("tts:mimo:mimo-v2.5-tts"))
    }
}
