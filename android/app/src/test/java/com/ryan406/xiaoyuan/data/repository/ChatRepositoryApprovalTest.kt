package com.ryan406.xiaoyuan.data.repository

import com.ryan406.xiaoyuan.data.model.ApprovalDecisionRequest
import com.ryan406.xiaoyuan.data.model.ChatStreamEvent
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.util.concurrent.TimeUnit

/**
 * [ChatRepository] 审批闭环测试（MockWebServer）：
 * - approve / approve_desktop_lease 成功后必须自动续发一条 `"确认执行"` 的 /chat/stream；
 * - deny 只提交审批，不续发；
 * - 写请求带 `x-local-settings: 1`。
 */
class ChatRepositoryApprovalTest {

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

    private fun repo(): ChatRepository {
        val provider = object : BaseUrlProvider {
            override suspend fun baseUrl(): String = server.url("/").toString()
        }
        return ChatRepository(HttpSupport(baseUrlProvider = provider))
    }

    private val approvalBody = """{"approval_id":"a1","session_id":"s1","status":"approved"}"""
    private val resumeStream = "event: done\ndata: {\"session_id\":\"s1\",\"reply\":\"ok\"}\n\n"

    @Test
    fun `approve sends confirm-execution continuation`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody(approvalBody))
        server.enqueue(MockResponse().setResponseCode(200).setBody(resumeStream))

        val events = repo().decideAndMaybeResume("a1", ApprovalDecisionRequest.APPROVE, "s1").toList()

        val approval = server.takeRequest(2, TimeUnit.SECONDS)!!
        val resume = server.takeRequest(2, TimeUnit.SECONDS)!!

        assertEquals("POST", approval.method)
        assertEquals("/api/approvals/a1", approval.path)
        assertTrue(approval.body.readUtf8().contains("\"decision\":\"approve\""))
        assertEquals("1", approval.getHeader("x-local-settings"))

        assertEquals("POST", resume.method)
        assertEquals("/chat/stream", resume.path)
        assertTrue("续发必须携带 确认执行", resume.body.readUtf8().contains("确认执行"))
        assertEquals("1", resume.getHeader("x-local-settings"))

        assertTrue(events.any { it is ChatStreamEvent.Done })
    }

    @Test
    fun `approve desktop lease also resumes`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody(approvalBody))
        server.enqueue(MockResponse().setResponseCode(200).setBody(resumeStream))

        repo().decideAndMaybeResume("a1", ApprovalDecisionRequest.APPROVE_DESKTOP_LEASE, "s1").toList()

        assertEquals("/api/approvals/a1", server.takeRequest(2, TimeUnit.SECONDS)!!.path)
        assertEquals("/chat/stream", server.takeRequest(2, TimeUnit.SECONDS)!!.path)
    }

    @Test
    fun `deny does not resume`() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(200).setBody(approvalBody))

        repo().decideAndMaybeResume("a1", ApprovalDecisionRequest.DENY, "s1").toList()

        val approval = server.takeRequest(2, TimeUnit.SECONDS)!!
        assertEquals("/api/approvals/a1", approval.path)
        assertTrue(approval.body.readUtf8().contains("\"decision\":\"deny\""))
        // 不应出现第二次请求（不续发）
        assertNull(server.takeRequest(1, TimeUnit.SECONDS))
    }
}
