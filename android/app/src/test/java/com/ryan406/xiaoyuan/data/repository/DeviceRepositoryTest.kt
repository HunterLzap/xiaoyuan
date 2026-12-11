package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.CapabilitySettingsUpdateRequest
import com.ryan406.xiaoyuan.data.model.DevicePreferencesRequest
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
 * [DeviceRepository] 下发顺序测试（MockWebServer）：
 * 必须“先 PUT /api/devices/preferences 保存，再 POST 无请求体下发”。
 * 同时验证 [SettingsRepository] PUT capabilities 的路由与请求头。
 */
class DeviceRepositoryTest {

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

    private fun provider() = object : BaseUrlProvider {
        override suspend fun baseUrl(): String = server.url("/").toString()
    }

    @Test
    fun `apply volume saves preferences then posts empty body`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("{}")) // PUT preferences -> public()
        server.enqueue(MockResponse().setResponseCode(200).setBody("{\"volume\":30,\"verified\":true}"))

        val repo = DeviceRepository(HttpSupport(baseUrlProvider = provider()))
        val result = repo.applyVolume(DevicePreferencesRequest(volume = 30))

        val save = server.takeRequest(2, TimeUnit.SECONDS)!!
        val apply = server.takeRequest(2, TimeUnit.SECONDS)!!

        assertEquals("PUT", save.method)
        assertEquals("/api/devices/preferences", save.path)
        val saveBody = save.body.readUtf8()
        assertTrue(saveBody.contains("\"volume\":30"))
        assertTrue(saveBody.contains("\"theme\":\"dark\""))
        assertEquals("1", save.getHeader("x-local-settings"))

        assertEquals("POST", apply.method)
        assertEquals("/api/devices/volume/apply", apply.path)
        assertEquals("无请求体", 0, apply.body.size)
        assertEquals("1", apply.getHeader("x-local-settings"))

        assertEquals(30, result.volume)
        assertEquals(true, result.verified)
    }

    @Test
    fun `apply screen saves preferences then posts apply`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("{}"))
        server.enqueue(MockResponse().setResponseCode(200).setBody("{}"))

        val repo = DeviceRepository(HttpSupport(baseUrlProvider = provider()))
        repo.apply(DevicePreferencesRequest(brightness = 80, theme = "light"))

        val save = server.takeRequest(2, TimeUnit.SECONDS)!!
        val apply = server.takeRequest(2, TimeUnit.SECONDS)!!
        assertEquals("/api/devices/preferences", save.path)
        assertEquals("/api/devices/apply", apply.path)
        assertEquals(0, apply.body.size)
    }

    @Test
    fun `settings update capabilities route and header`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("{}"))
        val repo = SettingsRepository(HttpSupport(baseUrlProvider = provider()))
        repo.updateCapabilities(CapabilitySettingsUpdateRequest(m5stackEnabled = false))

        val req = server.takeRequest(2, TimeUnit.SECONDS)!!
        assertEquals("PUT", req.method)
        assertEquals("/api/settings/capabilities", req.path)
        val body = req.body.readUtf8()
        assertTrue(body.contains("\"m5stack_enabled\":false"))
        assertEquals("1", req.getHeader("x-local-settings"))
    }
}
