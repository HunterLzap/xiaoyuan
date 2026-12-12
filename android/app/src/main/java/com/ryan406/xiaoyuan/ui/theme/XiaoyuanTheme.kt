package com.ryan406.xiaoyuan.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color

/** 小圆薄壳统一浅色主题。 */
@Composable
fun XiaoyuanTheme(content: @Composable () -> Unit) {
    val colors = XiaoyuanColors.Light
    val scheme = lightColorScheme(
        primary = colors.primary,
        onPrimary = colors.onPrimary,
        secondary = colors.blue,
        onSecondary = Color.White,
        background = colors.bg,
        onBackground = colors.ink,
        surface = colors.surface,
        onSurface = colors.ink,
        surfaceVariant = colors.surfaceAlt,
        onSurfaceVariant = colors.textMuted,
        outline = colors.lineSoft,
        error = colors.error,
        onError = Color.White,
    )
    CompositionLocalProvider(LocalXiaoyuanColors provides colors) {
        MaterialTheme(colorScheme = scheme, content = content)
    }
}
