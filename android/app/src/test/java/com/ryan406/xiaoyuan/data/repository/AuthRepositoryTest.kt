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
 * [AuthRepository] 会话探测与登录登出契约回归：
 * - `checkSession()` 必须请求后端真实路由 `GET /sessions?limit=1`（而非不存在的 `/api/sessions`）；
 * - 200 返回 [SessionAuthCheck.Authenticated]，401 返回 [SessionAuthCheck.PasscodeRequired]，
 *   其余状态返回 [SessionAuthCheck.NetworkError]（不误判为口令失效）。
 */
class AuthRepositoryTest {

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

    private fun repo(): AuthRepository {
        val provider = object : BaseUrlProvider {
            override suspend fun baseUrl(): String = server.url("/").toString()
        }
        return AuthRepository(HttpSupport(baseUrlProvider = provider))
    }

    @Test
    fun `checkSession hits real sessions route and returns Authenticated on 200`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody("[]"))

        val result = repo().checkSession()
        val req = server.takeRequest(2, TimeUnit.SECONDS)!!

        assertEquals("GET", req.method)
        assertEquals("/sessions?limit=1", req.path)
        assertEquals(SessionAuthCheck.Authenticated, result)
    }

    @Test
    fun `checkSession returns PasscodeRequired on 401`() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(401)
                .setBody("""{"detail":{"code":"passcode_required","message":"请先输入访问口令。"}}"""),
        )

        val result = repo().checkSession()
        assertEquals(SessionAuthCheck.PasscodeRequired, result)
    }

    @Test
    fun `checkSession returns NetworkError on 503 without treating as passcode failure`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(503).setBody("Service Unavailable"))

        val result = repo().checkSession()
        assertTrue(result is SessionAuthCheck.NetworkError)
    }
}
