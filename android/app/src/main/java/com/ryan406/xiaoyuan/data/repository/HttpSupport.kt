package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import com.ryan406.xiaoyuan.core.network.SseEventParser
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationStrategy
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** 统一的接口异常，携带 HTTP 状态码与后端错误码。 */
class ApiException(
    val status: Int,
    val code: String?,
    message: String,
) : Exception(message)

/** 提供当前服务器 BaseUrl（可随用户设置变化）。 */
interface BaseUrlProvider {
    suspend fun baseUrl(): String
}

/** 一条原始 SSE 事件（event 名 + 拼接后的 data）。 */
data class SseRawEvent(val event: String?, val data: String)

/**
 * 数据层 HTTP 传输封装。
 *
 * - 复用 [ApiClientFactory.client]（已含 x-local-settings 注入与 SSE/WS 长连接配置）。
 * - 普通请求使用 30s 读超时；流式 SSE 使用无读超时的原始客户端。
 * - 请求体编码使用 encodeDefaults=true 的派生 Json，保证“部分更新回写默认值”不被省略，
 *   同时仍忽略 null（explicitNulls=false）。
 */
class HttpSupport(
    baseClient: OkHttpClient = ApiClientFactory.client,
    private val baseUrlProvider: BaseUrlProvider,
) {
    val json: Json = ApiClientFactory.json

    private val requestJson: Json = Json(ApiClientFactory.json) { encodeDefaults = true }

    private val jsonClient: OkHttpClient = baseClient.newBuilder()
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    private val streamClient: OkHttpClient = baseClient

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()
    private val octetMedia = "application/octet-stream".toMediaType()

    /** 将请求对象序列化为 JSON（包含默认值、忽略 null）。 */
    fun <T> encodeRequest(serializer: SerializationStrategy<T>, value: T): JsonElement =
        requestJson.encodeToJsonElement(serializer, value)

    private suspend fun resolveUrl(path: String, query: List<Pair<String, String?>>): HttpUrl {
        val base = ApiClientFactory.normalizeBaseUrl(baseUrlProvider.baseUrl())
        val url = ("$base$path").toHttpUrlOrNull()
            ?: throw ApiException(0, "invalid_base_url", "服务器地址无效：$base")
        val builder = url.newBuilder()
        for ((key, value) in query) {
            if (value != null) builder.addQueryParameter(key, value)
        }
        return builder.build()
    }

    private fun buildBody(body: JsonElement?): RequestBody =
        if (body == null) ByteArray(0).toRequestBody(null)
        else body.toString().toRequestBody(jsonMedia)

    // ---------------- GET ----------------

    suspend fun getText(
        path: String,
        query: List<Pair<String, String?>> = emptyList(),
    ): String = withContext(Dispatchers.IO) {
        val request = Request.Builder().url(resolveUrl(path, query)).get().build()
        jsonClient.newCall(request).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw toApiException(response.code, body)
            body
        }
    }

    suspend fun getJson(
        path: String,
        query: List<Pair<String, String?>> = emptyList(),
    ): JsonElement = json.parseToJsonElement(getText(path, query))

    // ---------------- 写请求 ----------------

    suspend fun sendJson(
        method: String,
        path: String,
        body: JsonElement? = null,
        query: List<Pair<String, String?>> = emptyList(),
    ): String = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url(resolveUrl(path, query))
            .method(method, buildBody(body))
            .build()
        jsonClient.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw toApiException(response.code, text)
            text
        }
    }

    suspend fun sendBytes(
        method: String,
        path: String,
        body: JsonElement? = null,
    ): ByteArray = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url(resolveUrl(path, emptyList()))
            .method(method, buildBody(body))
            .build()
        jsonClient.newCall(request).execute().use { response ->
            val bytes = response.body?.bytes() ?: ByteArray(0)
            if (!response.isSuccessful) {
                throw toApiException(response.code, String(bytes, Charsets.UTF_8))
            }
            bytes
        }
    }

    /**
     * 个人资料上传：后端按 raw body + X-Doc-* 头读取（非 multipart）。
     * 详见 backend/app/main.py personal_kb_upload。
     */
    suspend fun uploadRaw(
        path: String,
        bytes: ByteArray,
        filename: String,
        title: String? = null,
        group: String? = null,
        libraryId: String? = null,
    ): String = withContext(Dispatchers.IO) {
        val builder = Request.Builder()
            .url(resolveUrl(path, emptyList()))
            .header("Content-Type", "application/octet-stream")
            .header("X-Doc-Filename", percentEncode(filename))
        if (title != null) builder.header("X-Doc-Title", percentEncode(title))
        if (group != null) builder.header("X-Doc-Group", percentEncode(group))
        if (libraryId != null) builder.header("X-Doc-Library", percentEncode(libraryId))
        val request = builder.post(bytes.toRequestBody(octetMedia)).build()
        jsonClient.newCall(request).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw toApiException(response.code, text)
            text
        }
    }

    // ---------------- SSE 流 ----------------

    fun streamSse(path: String, body: JsonElement?): Flow<SseRawEvent> = flow {
        val url = resolveUrl(path, emptyList())
        val builder = Request.Builder().url(url).header("Accept", "text/event-stream")
        val request = if (body != null) {
            builder.post(body.toString().toRequestBody(jsonMedia)).build()
        } else {
            builder.get().build()
        }
        streamClient.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                val text = response.body?.string().orEmpty()
                throw toApiException(response.code, text)
            }
            val source = response.body?.source() ?: throw ApiException(0, "empty_body", "响应体为空")
            val parser = SseEventParser()
            val dispatched = ArrayList<SseRawEvent>(1)
            while (true) {
                val line = source.readUtf8Line() ?: break
                dispatched.clear()
                parser.feed(line) { event -> dispatched.add(SseRawEvent(event.event, event.data)) }
                for (event in dispatched) emit(event)
            }
        }
    }.flowOn(Dispatchers.IO)

    private fun percentEncode(value: String): String =
        URLEncoder.encode(value, "UTF-8").replace("+", "%20")

    private fun toApiException(status: Int, body: String): ApiException {
        if (body.isBlank()) return ApiException(status, null, "HTTP $status")
        return try {
            val element = json.parseToJsonElement(body)
            val detail = (element as? JsonObject)?.get("detail")
            when (detail) {
                is JsonObject -> ApiException(
                    status,
                    detail["code"]?.jsonPrimitive?.contentOrNull,
                    detail["message"]?.jsonPrimitive?.contentOrNull
                        ?: detail["code"]?.jsonPrimitive?.contentOrNull
                        ?: "HTTP $status",
                )
                is JsonPrimitive -> ApiException(status, null, detail.contentOrNull ?: "HTTP $status")
                else -> ApiException(status, null, "HTTP $status")
            }
        } catch (_: Exception) {
            ApiException(status, null, body.take(300).ifBlank { "HTTP $status" })
        }
    }
}
