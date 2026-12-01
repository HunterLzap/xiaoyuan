package com.ryan406.xiaoyuan.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight

/**
 * 小圆 v2 主题：注入暖纸色板并映射 Material 配色；
 * Typography：标题衬线（display）、正文系统无衬线。
 */
@Composable
fun XiaoyuanTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val colors = if (darkTheme) XiaoyuanColors.Dark else XiaoyuanColors.Light

    val scheme = if (darkTheme) {
        darkColorScheme(
            primary = colors.yellow,
            onPrimary = colors.onPrimary,
            secondary = colors.blue,
            onSecondary = colors.surface,
            background = colors.paper,
            onBackground = colors.ink,
            surface = colors.surface,
            onSurface = colors.ink,
            surfaceVariant = colors.surfaceAlt,
            onSurfaceVariant = colors.muted,
            outline = colors.lineSoft,
            outlineVariant = colors.lineSoft,
            error = colors.red,
            onError = Color.White,
            scrim = Color.Black,
        )
    } else {
        lightColorScheme(
            primary = colors.yellow,
            onPrimary = colors.onPrimary,
            secondary = colors.blue,
            onSecondary = Color.White,
            background = colors.paper,
            onBackground = colors.ink,
            surface = colors.surface,
            onSurface = colors.ink,
            surfaceVariant = colors.surfaceAlt,
            onSurfaceVariant = colors.muted,
            outline = colors.lineSoft,
            outlineVariant = colors.lineSoft,
            error = colors.red,
            onError = Color.White,
            scrim = Color.Black,
        )
    }

    CompositionLocalProvider(LocalXiaoyuanColors provides colors) {
        MaterialTheme(colorScheme = scheme, typography = XiaoyuanTypography, content = content)
    }
}

private val SerifFamily = FontFamily.Serif
private val SansFamily = FontFamily.SansSerif

private fun TextStyle.serif(): TextStyle = copy(fontFamily = SerifFamily)

/** 标题衬线、正文无衬线。 */
val XiaoyuanTypography: Typography = Typography().run {
    copy(
        displayLarge = displayLarge.serif(),
        displayMedium = displayMedium.serif(),
        displaySmall = displaySmall.serif(),
        headlineLarge = headlineLarge.serif(),
        headlineMedium = headlineMedium.serif(),
        headlineSmall = headlineSmall.serif(),
        titleLarge = titleLarge.copy(fontFamily = SerifFamily, fontWeight = FontWeight.Bold),
        titleMedium = titleMedium.copy(fontFamily = SerifFamily, fontWeight = FontWeight.SemiBold),
        titleSmall = titleSmall.serif(),
        bodyLarge = bodyLarge.copy(fontFamily = SansFamily),
        bodyMedium = bodyMedium.copy(fontFamily = SansFamily),
        bodySmall = bodySmall.copy(fontFamily = SansFamily),
        labelLarge = labelLarge.copy(fontFamily = SansFamily),
        labelMedium = labelMedium.copy(fontFamily = SansFamily),
        labelSmall = labelSmall.copy(fontFamily = SansFamily),
    )
}
