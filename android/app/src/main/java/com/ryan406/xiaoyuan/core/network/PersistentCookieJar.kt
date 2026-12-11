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
        internal fun cookieKey(cookie: Cookie): String =
            "${cookie.domain}|${cookie.path}|${cookie.name}"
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
