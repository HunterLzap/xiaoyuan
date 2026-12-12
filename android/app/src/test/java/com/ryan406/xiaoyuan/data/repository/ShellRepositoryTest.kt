package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import java.util.concurrent.TimeUnit

/**
 * [ShellRepository] 单元测试：验证 `voice_mode` 读取与 Android 版本发布查询。
 */
class ShellRepositoryTest {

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

    private fun repo(): ShellRepository {
        val provider = object : BaseUrlProvider {
            override suspend fun baseUrl(): String = server.url("/").toString()
        }
        return ShellRepository(HttpSupport(baseUrlProvider = provider))
    }

    @Test
    fun `getVoiceMode parses server setting and falls back to realtime`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"voice_mode":"pipeline"}"""))
        assertEquals("pipeline", repo().getVoiceMode())
        assertEquals("/api/settings", server.takeRequest(2, TimeUnit.SECONDS)!!.path)

        server.enqueue(MockResponse().setResponseCode(200).setBody("""{}"""))
        assertEquals(VoiceTurnClient.MODE_REALTIME, repo().getVoiceMode())
    }

    @Test
    fun `getLatestAndroidRelease parses latest release payload`() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """
                {
                  "platform": "android",
                  "latest": {
                    "version": "0.1.8",
                    "download_url": "/xiaoyuan/downloads/android/0.1.8/xiaoyuan-0.1.8-android.apk?ticket=abc",
                    "notes": "Hybrid WebView shell"
                  }
                }
                """.trimIndent(),
            ),
        )

        val info = repo().getLatestAndroidRelease()
        val req = server.takeRequest(2, TimeUnit.SECONDS)!!
        assertEquals("/api/releases/latest?platform=android", req.path)
        assertNotNull(info)
        assertEquals("0.1.8", info!!.version)
        assertEquals("/xiaoyuan/downloads/android/0.1.8/xiaoyuan-0.1.8-android.apk?ticket=abc", info.downloadUrl)
        assertEquals("Hybrid WebView shell", info.notes)
    }

    @Test
    fun `getLatestAndroidRelease returns null when no release exists`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"platform":"android","latest":null}"""))
        assertNull(repo().getLatestAndroidRelease())
    }
}
