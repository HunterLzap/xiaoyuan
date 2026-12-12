package com.ryan406.xiaoyuan.data.repository

import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** 启动会话校验结果。 */
sealed interface SessionAuthCheck {
    /** 已通过校验（已有有效 30 天 Cookie，或后端未启用口令）。 */
    data object Authenticated : SessionAuthCheck

    /** 服务端要求先输入访问口令（401 passcode_required）。 */
    data object PasscodeRequired : SessionAuthCheck

    /** 网络或地址异常，无法完成校验。 */
    data class NetworkError(val message: String) : SessionAuthCheck
}

/**
 * 访问口令认证仓库（对齐 backend/app/main.py `/api/auth/login` 与 `/api/auth/logout`）。
 */
class AuthRepository(private val http: HttpSupport) {

    /**
     * 探测当前 Cookie 是否已可访问受保护接口。
     * 使用轻量的 `GET /sessions?limit=1`（对应后端 `@app.get("/sessions")`）：200 即已放行，401 即需要口令。
     */
    suspend fun checkSession(): SessionAuthCheck = try {
        http.getText("/sessions", listOf("limit" to "1"))
        SessionAuthCheck.Authenticated
    } catch (e: ApiException) {
        if (e.status == 401) {
            SessionAuthCheck.PasscodeRequired
        } else {
            SessionAuthCheck.NetworkError(e.message ?: "连接服务器失败（HTTP ${e.status}）")
        }
    } catch (e: Exception) {
        SessionAuthCheck.NetworkError(e.message ?: "无法连接到服务器")
    }

    /** 提交访问口令；验证成功后服务端通过 Set-Cookie 下发 30 天会话凭证。 */
    suspend fun login(passcode: String) {
        val body = buildJsonObject { put("passcode", passcode) }
        http.sendJson("POST", "/api/auth/login", body)
    }

    /** 主动登出并请求服务端清除 Cookie。 */
    suspend fun logout() {
        runCatching { http.sendJson("POST", "/api/auth/logout") }
    }
}
