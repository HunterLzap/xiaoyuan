package com.ryan406.xiaoyuan.ui.util

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppVersionUtilTest {

    @Test
    fun `isNewerVersion compares semantic versions accurately`() {
        assertTrue(AppVersionUtil.isNewerVersion("0.1.3", "0.1.2"))
        assertTrue(AppVersionUtil.isNewerVersion("v0.2.0", "0.1.9"))
        assertTrue(AppVersionUtil.isNewerVersion("0.1.2", "0.1.2-beta.1"))
        assertFalse(AppVersionUtil.isNewerVersion("0.1.2", "0.1.2"))
        assertFalse(AppVersionUtil.isNewerVersion("0.1.1", "0.1.2"))
        assertFalse(AppVersionUtil.isNewerVersion("0.1.2-beta.1", "0.1.2"))
    }

    @Test
    fun `resolveDownloadUrl avoids duplicating base path`() {
        assertEquals(
            "https://ryan406.online/xiaoyuan/downloads/android/0.1.3/xiaoyuan-0.1.3-android.apk",
            AppVersionUtil.resolveDownloadUrl(
                "https://ryan406.online/xiaoyuan",
                "/xiaoyuan/downloads/android/0.1.3/xiaoyuan-0.1.3-android.apk",
            ),
        )
        assertEquals(
            "https://example.com/pkg.apk",
            AppVersionUtil.resolveDownloadUrl(
                "https://ryan406.online/xiaoyuan",
                "https://example.com/pkg.apk",
            ),
        )
    }
}
