package com.ryan406.xiaoyuan.core.config

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * [AppPreferences] 静态逻辑单元测试：仅覆盖不依赖 Android Context 的
 * [AppPreferences.normalizeServerUrl] 与默认地址常量。
 */
class AppPreferencesTest {

    @Test
    fun `default server url matches blueprint`() {
        assertEquals("https://ryan406.online/xiaoyuan", AppPreferences.DEFAULT_SERVER_URL)
    }

    @Test
    fun `normalizeServerUrl removes trailing slash`() {
        assertEquals(
            "https://ryan406.online/xiaoyuan",
            AppPreferences.normalizeServerUrl("https://ryan406.online/xiaoyuan/")
        )
    }

    @Test
    fun `normalizeServerUrl blank falls back to default`() {
        assertEquals(AppPreferences.DEFAULT_SERVER_URL, AppPreferences.normalizeServerUrl("   "))
        assertEquals(AppPreferences.DEFAULT_SERVER_URL, AppPreferences.normalizeServerUrl(""))
    }

    @Test
    fun `normalizeServerUrl trims whitespace`() {
        assertEquals(
            "http://127.0.0.1:8000",
            AppPreferences.normalizeServerUrl("  http://127.0.0.1:8000  ")
        )
    }

    @Test
    fun `parseAppearance resolves classic island swiss and falls back to classic`() {
        assertEquals(AppAppearance.CLASSIC, AppPreferences.parseAppearance(null))
        assertEquals(AppAppearance.CLASSIC, AppPreferences.parseAppearance("classic"))
        assertEquals(AppAppearance.ISLAND, AppPreferences.parseAppearance("island"))
        assertEquals(AppAppearance.ISLAND, AppPreferences.parseAppearance("ISLAND"))
        assertEquals(AppAppearance.SWISS, AppPreferences.parseAppearance("swiss"))
        assertEquals(AppAppearance.CLASSIC, AppPreferences.parseAppearance("unknown"))
    }
}
