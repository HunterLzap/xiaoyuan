package com.ryan406.xiaoyuan.ui.theme

import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/**
 * 小圆薄壳极简浅色视觉令牌（供原生语音面板、离线兜底页与设置/更新弹窗使用）。
 */
@Immutable
data class XiaoyuanColors(
    val bg: Color,
    val surface: Color,
    val surfaceAlt: Color,
    val ink: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val lineSoft: Color,
    val inputBorder: Color,
    val inkBorder: Color,
    val primary: Color,
    val onPrimary: Color,
    val amberAccent: Color,
    val amberSoft: Color,
    val blue: Color,
    val success: Color,
    val successBg: Color,
    val error: Color,
    val errorBg: Color,
) {
    companion object {
        val Light = XiaoyuanColors(
            bg = Color(0xFFF6F4EE),
            surface = Color(0xFFFFFFFF),
            surfaceAlt = Color(0xFFFAF8F2),
            ink = Color(0xFF1C1B18),
            textPrimary = Color(0xFF1C1B18),
            textMuted = Color(0xFF6B6860),
            lineSoft = Color(0xFFDDD9CE),
            inputBorder = Color(0xFFDDD9CE),
            inkBorder = Color(0xFF1C1B18),
            primary = Color(0xFFFBEA5A),
            onPrimary = Color(0xFF1C1B18),
            amberAccent = Color(0xFFD99A1E),
            amberSoft = Color(0xFFFEF9D8),
            blue = Color(0xFF1C55C4),
            success = Color(0xFF2D8A3E),
            successBg = Color(0xFFEAF7EE),
            error = Color(0xFFD12A22),
            errorBg = Color(0xFFFDECEC),
        )
    }
}

val LocalXiaoyuanColors = staticCompositionLocalOf { XiaoyuanColors.Light }
