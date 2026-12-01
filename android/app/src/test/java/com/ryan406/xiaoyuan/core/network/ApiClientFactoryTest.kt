package com.ryan406.xiaoyuan.core.network

import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * [ApiClientFactory] 单元测试：
 * - normalizeBaseUrl 去尾斜杠 / 去空白 / 空串；
 * - deriveOrigin 生成 `<scheme>://<host>[:port]`，默认端口不带端口；
 * - 拦截器对所有非 GET/HEAD/OPTIONS 请求注入 `x-local-settings: 1`，GET 不注入。
 */
class ApiClientFactoryTest {

    // ---- normalizeBaseUrl ----

    @Test
    fun `normalizeBaseUrl strips trailing slashes`() {
        assertEquals(
            "https://ryan406.online/xiaoyuan",
            ApiClientFactory.normalizeBaseUrl("https://ryan406.online/xiaoyuan///")
        )
    }

    @Test
    fun `normalizeBaseUrl trims whitespace`() {
        assertEquals(
            "https://ryan406.online/xiaoyuan",
            ApiClientFactory.normalizeBaseUrl("  https://ryan406.online/xiaoyuan  ")
        )
    }

    @Test
    fun `normalizeBaseUrl empty returns empty`() {
        assertEquals("", ApiClientFactory.normalizeBaseUrl("   "))
        assertEquals("", ApiClientFactory.normalizeBaseUrl(""))
    }

    // ---- deriveOrigin ----

    @Test
    fun `deriveOrigin default https port omitted`() {
        assertEquals("https://ryan406.online", ApiClientFactory.deriveOrigin("https://ryan406.online/xiaoyuan"))
        assertEquals("https://ryan406.online", ApiClientFactory.deriveOrigin("https://ryan406.online:443/xiaoyuan"))
    }

    @Test
    fun `deriveOrigin keeps non default port`() {
        assertEquals("http://127.0.0.1:8000", ApiClientFactory.deriveOrigin("http://127.0.0.1:8000/api"))
        assertEquals("https://ryan406.online:8443", ApiClientFactory.deriveOrigin("https://ryan406.online:8443/x"))
    }

    @Test
    fun `deriveOrigin default http port omitted`() {
        assertEquals("http://127.0.0.1", ApiClientFactory.deriveOrigin("http://127.0.0.1:80/api"))
    }

    @Test
    fun `deriveOrigin empty returns empty`() {
        assertEquals("", ApiClientFactory.deriveOrigin(""))
    }

    @Test
    fun `json config ignores unknown keys and omits nulls`() {
        assertEquals(true, ApiClientFactory.json.configuration.ignoreUnknownKeys)
        assertEquals(false, ApiClientFactory.json.configuration.explicitNulls)
        assertEquals(false, ApiClientFactory.json.configuration.encodeDefaults)
    }

    // ---- x-local-settings 拦截器 ----

    @Test
    fun `post request gets local settings header`() {
        val server = MockWebServer()
        server.enqueue(MockResponse().setResponseCode(200).setBody("ok"))
        server.start()
        try {
            val client = ApiClientFactory.createClient()
            val url = server.url("/api/approvals/1")
            client.newCall(
                Request.Builder().url(url).post(okhttp3.RequestBody.create(null, "{}")).build()
            ).execute().use { /* consume */ }

            val recorded = server.takeRequest()
            assertEquals("1", recorded.getHeader(ApiClientFactory.HEADER_LOCAL_SETTINGS))
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun `get request has no local settings header`() {
        val server = MockWebServer()
        server.enqueue(MockResponse().setResponseCode(200).setBody("ok"))
        server.start()
        try {
            val client = ApiClientFactory.createClient()
            client.newCall(Request.Builder().url(server.url("/health")).get().build())
                .execute().use { }

            val recorded = server.takeRequest()
            assertNull(recorded.getHeader(ApiClientFactory.HEADER_LOCAL_SETTINGS))
        } finally {
            server.shutdown()
        }
    }
}
