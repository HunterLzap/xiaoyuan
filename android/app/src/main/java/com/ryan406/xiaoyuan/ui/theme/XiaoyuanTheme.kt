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
import com.ryan406.xiaoyuan.core.config.AppAppearance

/**
 * 小圆主题：按外观（经典 / 悬浮岛 / 瑞士网格）与明暗模式注入色板和形态令牌。
 */
@Composable
fun XiaoyuanTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    appearance: AppAppearance = AppAppearance.CLASSIC,
    content: @Composable () -> Unit,
) {
    val colors = XiaoyuanColors.forAppearance(appearance, darkTheme)
    val style = XiaoyuanStyle.of(appearance)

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

    CompositionLocalProvider(
        LocalXiaoyuanColors provides colors,
        LocalXiaoyuanStyle provides style,
    ) {
        MaterialTheme(
            colorScheme = scheme,
            typography = if (style.useSerifHeadings) XiaoyuanTypography else XiaoyuanSansTypography,
            content = content,
        )
    }
}

private val SerifFamily = FontFamily.Serif
private val SansFamily = FontFamily.SansSerif

private fun TextStyle.serif(): TextStyle = copy(fontFamily = SerifFamily)
private fun TextStyle.sans(): TextStyle = copy(fontFamily = SansFamily)

/** 经典外观字体：标题衬线、正文无衬线。 */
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

/** 悬浮岛与瑞士网格字体：全无衬线。 */
val XiaoyuanSansTypography: Typography = Typography().run {
    copy(
        displayLarge = displayLarge.sans(),
        displayMedium = displayMedium.sans(),
        displaySmall = displaySmall.sans(),
        headlineLarge = headlineLarge.sans(),
        headlineMedium = headlineMedium.sans(),
        headlineSmall = headlineSmall.sans(),
        titleLarge = titleLarge.copy(fontFamily = SansFamily, fontWeight = FontWeight.Bold),
        titleMedium = titleMedium.copy(fontFamily = SansFamily, fontWeight = FontWeight.SemiBold),
        titleSmall = titleSmall.sans(),
        bodyLarge = bodyLarge.sans(),
        bodyMedium = bodyMedium.sans(),
        bodySmall = bodySmall.sans(),
        labelLarge = labelLarge.sans(),
        labelMedium = labelMedium.sans(),
        labelSmall = labelSmall.sans(),
    )
}
