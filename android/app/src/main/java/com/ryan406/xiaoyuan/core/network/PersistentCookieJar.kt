package com.ryan406.xiaoyuan.core.network

import android.content.Context
import android.content.SharedPreferences
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * 基于 SharedPreferences 的持久化 CookieJar：
 * - 保存服务端通过 Set-Cookie 下发的会话 Cookie（如 30 天访问口令 Cookie）。
 * - App 重启后自动恢复，过期自动清理，支持清空（退出登录 / 切换服务器）。
 */
class PersistentCookieJar(
    private val store: CookieStore,
) : CookieJar {

    constructor(context: Context) : this(SharedPrefsCookieStore(context.applicationContext))

    private val lock = Any()
    private val cache: MutableMap<String, StoredCookie> = LinkedHashMap()

    init {
        synchronized(lock) {
            cache.putAll(store.loadAll())
            purgeExpiredLocked(System.currentTimeMillis())
        }
    }

    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        if (cookies.isEmpty()) return
        val now = System.currentTimeMillis()
        synchronized(lock) {
            var changed = false
            for (cookie in cookies) {
                val key = cookieKey(cookie)
                if (cookie.expiresAt <= now) {
                    if (cache.remove(key) != null) changed = true
                } else {
                    cache[key] = StoredCookie(url.toString(), cookie)
                    changed = true
                }
            }
            if (changed) store.saveAll(cache)
        }
    }

    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val now = System.currentTimeMillis()
        synchronized(lock) {
            val purged = purgeExpiredLocked(now)
            if (purged) store.saveAll(cache)
            return cache.values
                .asSequence()
                .map { it.cookie }
                .filter { it.matches(url) }
                .toList()
        }
    }

    /** 清空全部已存 Cookie。 */
    fun clear() {
        synchronized(lock) {
            cache.clear()
            store.saveAll(cache)
        }
    }

    /**
     * 导出匹配目标 [url] 的 Cookie（名称、值与 Set-Cookie 头），用于在 WebView 加载前同步写入 `CookieManager`。
     */
    fun exportCookiesFor(url: HttpUrl): List<Cookie> = loadForRequest(url)

    /**
     * 导出匹配目标 [url] 的 Set-Cookie 头字符串，用于在 WebView 加载前同步写入 `CookieManager`。
     */
    fun exportCookieHeadersFor(url: HttpUrl): List<String> =
        loadForRequest(url).map { it.toString() }

    /**
     * 将 WebView `CookieManager.getCookie(url)` 返回的 `"k1=v1; k2=v2"` 反向同步到 OkHttp 持久化库：
     * - 调用方应传入规范化的服务器基址（如 `https://ryan406.online/xiaoyuan`），使写入路径与后端 `Path=/xiaoyuan` 一致；
     * - 新增或变更的 Cookie 以 30 天有效期写入（`xy_access` 保留 `HttpOnly`）；
     * - 已在 WebView 中登出/清除的 Cookie 同步从本地移除。
     */
    fun importFromWebViewCookieHeader(url: HttpUrl, cookieHeader: String?, now: Long = System.currentTimeMillis()) {
        val parsedPairs = parseCookieHeader(cookieHeader)
        val cookiePath = url.encodedPath.trimEnd('/').ifEmpty { "/" }
        synchronized(lock) {
            var changed = purgeExpiredLocked(now)
            val validNames = parsedPairs.keys

            // 移除已在 WebView 中消失的同源 Cookie（如网页端主动登出）
            val iterator = cache.entries.iterator()
            while (iterator.hasNext()) {
                val entry = iterator.next()
                if (entry.value.cookie.matches(url) && entry.value.cookie.name !in validNames) {
                    iterator.remove()
                    changed = true
                }
            }

            // 写入或更新 WebView 现有 Cookie
            for ((name, value) in parsedPairs) {
                val existing = cache.values.firstOrNull { it.cookie.matches(url) && it.cookie.name == name }
                if (existing != null &&
                    existing.cookie.value == value &&
                    existing.cookie.path == cookiePath &&
                    existing.cookie.expiresAt > now
                ) {
                    continue
                }
                val builder = Cookie.Builder()
                    .name(name)
                    .value(value)
                    .hostOnlyDomain(url.host)
                    .path(cookiePath)
                    .expiresAt(now + DEFAULT_WEBVIEW_COOKIE_TTL_MS)
                if (url.isHttps) builder.secure()
                if (name == PASSCODE_COOKIE_NAME) builder.httpOnly()
                val cookie = builder.build()
                val key = cookieKey(cookie)
                if (existing != null) {
                    val oldKey = cookieKey(existing.cookie)
                    if (oldKey != key) cache.remove(oldKey)
                }
                cache[key] = StoredCookie(url.toString(), cookie)
                changed = true
            }

            if (changed) store.saveAll(cache)
        }
    }

    private fun purgeExpiredLocked(now: Long): Boolean {
        val before = cache.size
        val iterator = cache.entries.iterator()
        while (iterator.hasNext()) {
            val entry = iterator.next()
            if (entry.value.cookie.expiresAt <= now) {
                iterator.remove()
            }
        }
        return cache.size != before
    }

    companion object {
        private const val DEFAULT_WEBVIEW_COOKIE_TTL_MS: Long = 30L * 24 * 60 * 60 * 1000
        private const val PASSCODE_COOKIE_NAME: String = "xy_access"

        internal fun cookieKey(cookie: Cookie): String =
            "${cookie.domain}|${cookie.path}|${cookie.name}"

        /** 解析 RFC 6265 Cookie 头；同名多值按最前（最长路径优先）保留，不被旧路径值覆盖。 */
        internal fun parseCookieHeader(header: String?): Map<String, String> {
            if (header.isNullOrBlank()) return emptyMap()
            val result = LinkedHashMap<String, String>()
            for (part in header.split(';')) {
                val trimmed = part.trim()
                val eq = trimmed.indexOf('=')
                if (eq <= 0) continue
                val name = trimmed.substring(0, eq).trim()
                val value = trimmed.substring(eq + 1).trim()
                if (name.isNotEmpty()) {
                    result.putIfAbsent(name, value)
                }
            }
            return result
        }
    }
}

data class StoredCookie(
    val originUrl: String,
    val cookie: Cookie,
)

/** 可替换的 Cookie 存储接口，便于单测注入内存实现。 */
interface CookieStore {
    fun loadAll(): Map<String, StoredCookie>
    fun saveAll(cookies: Map<String, StoredCookie>)
}

private class SharedPrefsCookieStore(context: Context) : CookieStore {

    private val prefs: SharedPreferences =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    override fun loadAll(): Map<String, StoredCookie> {
        val result = LinkedHashMap<String, StoredCookie>()
        val entries = prefs.all
        for ((key, raw) in entries) {
            val line = raw as? String ?: continue
            val sep = line.indexOf('\n')
            if (sep <= 0) continue
            val originUrl = line.substring(0, sep)
            val setCookieHeader = line.substring(sep + 1)
            val parsedUrl = originUrl.toHttpUrlOrNull() ?: continue
            val cookie = Cookie.parse(parsedUrl, setCookieHeader) ?: continue
            result[key] = StoredCookie(originUrl, cookie)
        }
        return result
    }

    override fun saveAll(cookies: Map<String, StoredCookie>) {
        val editor = prefs.edit().clear()
        for ((key, stored) in cookies) {
            editor.putString(key, "${stored.originUrl}\n${stored.cookie}")
        }
        editor.apply()
    }

    companion object {
        private const val PREFS_NAME = "xiaoyuan_cookies"
    }
}
