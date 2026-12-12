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
}
