package com.ryan406.xiaoyuan.ui.util

import com.ryan406.xiaoyuan.core.network.ApiClientFactory

/** 版本号比较与下载地址解析工具（对齐 backend/app/releases.py）。 */
object AppVersionUtil {

    private data class SemVer(val major: Int, val minor: Int, val patch: Int, val pre: String)

    private fun parseSemVer(raw: String): SemVer {
        val clean = raw.trim().removePrefix("v").removePrefix("V")
        val dashIdx = clean.indexOf('-')
        val main = if (dashIdx >= 0) clean.substring(0, dashIdx) else clean
        val pre = if (dashIdx >= 0) clean.substring(dashIdx + 1) else ""
        val parts = main.split(".")
        return SemVer(
            major = parts.getOrNull(0)?.toIntOrNull() ?: 0,
            minor = parts.getOrNull(1)?.toIntOrNull() ?: 0,
            patch = parts.getOrNull(2)?.toIntOrNull() ?: 0,
            pre = pre,
        )
    }

    /** 判断候选版本是否严格高于当前版本。 */
    fun isNewerVersion(candidate: String, current: String): Boolean {
        val c = parseSemVer(candidate)
        val cur = parseSemVer(current)
        if (c.major != cur.major) return c.major > cur.major
        if (c.minor != cur.minor) return c.minor > cur.minor
        if (c.patch != cur.patch) return c.patch > cur.patch
        if (cur.pre.isNotEmpty() && c.pre.isEmpty()) return true
        if (cur.pre.isEmpty() && c.pre.isNotEmpty()) return false
        return c.pre > cur.pre
    }

    /**
     * 将后端返回的 `download_url`（如 `/xiaoyuan/downloads/android/...`）解析为完整 URL。
     * 以 `/` 开头时拼接 origin，避免把 `serverUrl` 中的子路径（如 `/xiaoyuan`）重复拼接。
     */
    fun resolveDownloadUrl(serverUrl: String, downloadPath: String): String {
        val path = downloadPath.trim()
        if (path.startsWith("http://") || path.startsWith("https://")) return path
        val origin = ApiClientFactory.deriveOrigin(serverUrl)
        if (origin.isEmpty()) return path
        return if (path.startsWith("/")) "$origin$path" else "$origin/$path"
    }
}
