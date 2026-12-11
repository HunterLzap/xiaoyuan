package com.ryan406.xiaoyuan.core.network

import kotlinx.serialization.json.Json
import okhttp3.CookieJar
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.URI
import java.util.concurrent.TimeUnit

/**
 * 网络基础设施工厂。
 *
 * 统一约束：
 * - 所有非 GET / HEAD / OPTIONS 请求自动注入 Header `x-local-settings: 1`。
 * - 客户端关闭读超时以支持 SSE 长连接与 WebSocket。
 * - [json] 为全局唯一 Kotlinx Json 配置。
 */
object ApiClientFactory {

    /** 全局 JSON 配置：忽略未知字段、显式 null 不输出、默认值不编码。 */
    @JvmField
    val json: Json = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
        encodeDefaults = false
    }

    /** 非安全方法统一注入本地设置标识头。 */
    private val localSettingsInterceptor = Interceptor { chain ->
        val original = chain.request()
        val method = original.method
        val needsHeader = method != "GET" && method != "HEAD" && method != "OPTIONS"
        val request: Request = if (needsHeader) {
            original.newBuilder()
                .header(HEADER_LOCAL_SETTINGS, "1")
                .build()
        } else {
            original
        }
        chain.proceed(request)
    }

    /** 新建一个配置好的 OkHttpClient（SSE / WS 长连接友好，支持可选持久化 Cookie 与 401 回调）。 */
    fun createClient(
        cookieJar: CookieJar = CookieJar.NO_COOKIES,
        onAuthRequired: (() -> Unit)? = null,
    ): OkHttpClient = OkHttpClient.Builder()
        .cookieJar(cookieJar)
        .addInterceptor(localSettingsInterceptor)
        .apply {
            if (onAuthRequired != null) {
                addInterceptor { chain ->
                    val request = chain.request()
                    val response = chain.proceed(request)
                    if (response.code == 401 && !request.url.encodedPath.endsWith("/api/auth/login")) {
                        onAuthRequired()
                    }
                    response
                }
            }
        }
        .connectTimeout(30, TimeUnit.SECONDS)
        // 0 表示不设读超时，保证 SSE 与 WebSocket 持续可读
        .readTimeout(0, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        // WebSocket 心跳
        .pingInterval(20, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    /** 进程级默认客户端（懒加载单例）。 */
    val client: OkHttpClient by lazy { createClient() }

    /**
     * 规范化 BaseUrl：去除首尾空白与末尾多余斜杠。
     * 输入为空白时返回空串，交由调用方决定默认值。
     */
    fun normalizeBaseUrl(url: String): String {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) return ""
        val stripped = trimmed.trimEnd('/')
        // 避免把 "https://" 这类退化输入削成 "https:"
        return if (stripped.endsWith(":")) trimmed else stripped
    }

    /**
     * 从任意服务地址推导 Origin：`<scheme>://<host>[:port]`。
     * 默认端口（http:80 / https:443）不带端口号。
     */
    fun deriveOrigin(url: String): String {
        val normalized = normalizeBaseUrl(url)
        if (normalized.isEmpty()) return ""
        return try {
            val uri = URI(normalized)
            val scheme = uri.scheme?.lowercase() ?: return fallbackOrigin(normalized)
            val host = uri.host ?: return fallbackOrigin(normalized)
            val port = uri.port
            val isDefaultPort = port == -1 ||
                (scheme == "http" && port == 80) ||
                (scheme == "https" && port == 443)
            if (isDefaultPort) "$scheme://$host" else "$scheme://$host:$port"
        } catch (_: Exception) {
            fallbackOrigin(normalized)
        }
    }

    private fun fallbackOrigin(url: String): String {
        val schemeSep = url.indexOf("://")
        if (schemeSep <= 0) return ""
        val scheme = url.substring(0, schemeSep).lowercase()
        val authority = url.substring(schemeSep + 3)
            .substringBefore('/')
            .substringBefore('?')
            .substringBefore('#')
        return if (authority.isEmpty()) "" else "$scheme://$authority"
    }

    const val HEADER_LOCAL_SETTINGS = "x-local-settings"
}
