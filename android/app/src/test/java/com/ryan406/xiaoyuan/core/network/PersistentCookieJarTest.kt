package com.ryan406.xiaoyuan.core.network

import okhttp3.Cookie
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PersistentCookieJarTest {

    private class InMemoryCookieStore : CookieStore {
        private var snapshot: Map<String, StoredCookie> = emptyMap()
        override fun loadAll(): Map<String, StoredCookie> = snapshot
        override fun saveAll(cookies: Map<String, StoredCookie>) {
            snapshot = LinkedHashMap(cookies)
        }
    }

    @Test
    fun `persists and restores valid passcode cookie across instances`() {
        val store = InMemoryCookieStore()
        val loginUrl = "https://ryan406.online/xiaoyuan/api/auth/login".toHttpUrl()
        val apiUrl = "https://ryan406.online/xiaoyuan/sessions?limit=1".toHttpUrl()
        val cookie = Cookie.parse(
            loginUrl,
            "xy_passcode=signed-token; Path=/xiaoyuan; Max-Age=2592000; HttpOnly; Secure",
        )!!

        val jar1 = PersistentCookieJar(store)
        jar1.saveFromResponse(loginUrl, listOf(cookie))
        assertEquals(1, jar1.loadForRequest(apiUrl).size)
        assertEquals("signed-token", jar1.loadForRequest(apiUrl).first().value)

        // 模拟 App 重启后重建 CookieJar
        val jar2 = PersistentCookieJar(store)
        val restored = jar2.loadForRequest(apiUrl)
        assertEquals(1, restored.size)
        assertEquals("xy_passcode", restored.first().name)
        assertEquals("signed-token", restored.first().value)
    }

    @Test
    fun `expired cookie removes previous entry and clear wipes store`() {
        val store = InMemoryCookieStore()
        val loginUrl = "https://ryan406.online/xiaoyuan/api/auth/login".toHttpUrl()
        val apiUrl = "https://ryan406.online/xiaoyuan/sessions?limit=1".toHttpUrl()
        val valid = Cookie.parse(loginUrl, "xy_passcode=abc; Path=/xiaoyuan; Max-Age=3600")!!
        val expired = Cookie.parse(loginUrl, "xy_passcode=; Path=/xiaoyuan; Max-Age=0")!!

        val jar = PersistentCookieJar(store)
        jar.saveFromResponse(loginUrl, listOf(valid))
        assertEquals(1, jar.loadForRequest(apiUrl).size)

        jar.saveFromResponse(loginUrl, listOf(expired))
        assertTrue(jar.loadForRequest(apiUrl).isEmpty())

        jar.saveFromResponse(loginUrl, listOf(valid))
        jar.clear()
        assertTrue(jar.loadForRequest(apiUrl).isEmpty())
    }

    @Test
    fun `imports WebView cookie header for OkHttp with base path, HttpOnly, and first-wins precedence`() {
        val store = InMemoryCookieStore()
        val baseUrl = "https://ryan406.online/xiaoyuan".toHttpUrl()
        val wsUrl = "https://ryan406.online/xiaoyuan/api/voice/realtime".toHttpUrl()

        val jar = PersistentCookieJar(store)
        // RFC 6265：更长路径（最新 Cookie）排在前面，同名旧值在后不得覆盖新值
        jar.importFromWebViewCookieHeader(baseUrl, "xy_access=new-token-456; xy_access=old-token-123; theme=light")

        val wsCookies = jar.loadForRequest(wsUrl)
        assertEquals(2, wsCookies.size)
        val accessCookie = wsCookies.first { it.name == "xy_access" }
        assertEquals("new-token-456", accessCookie.value)
        assertEquals("/xiaoyuan", accessCookie.path)
        assertTrue(accessCookie.httpOnly)
        assertTrue(accessCookie.secure)

        val exported = jar.exportCookieHeadersFor(baseUrl)
        assertEquals(2, exported.size)
        assertTrue(
            exported.any { header ->
                val lower = header.lowercase()
                header.startsWith("xy_access=new-token-456") &&
                    lower.contains("path=/xiaoyuan") &&
                    lower.contains("httponly")
            },
        )

        // 模拟网页端退出登录（CookieManager 返回空）
        jar.importFromWebViewCookieHeader(baseUrl, "")
        assertTrue(jar.loadForRequest(wsUrl).isEmpty())
    }
}
