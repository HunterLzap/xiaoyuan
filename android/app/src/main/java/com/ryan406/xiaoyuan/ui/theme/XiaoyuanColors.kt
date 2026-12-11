package com.ryan406.xiaoyuan.ui.theme

import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.ryan406.xiaoyuan.core.config.AppAppearance

/**
 * 小圆 v2 视觉令牌：柔和暖纸 + 主次分层描边 + 柔彩章节色带。
 *
 * 旧字段名（bg/hover/selected/amberAccent 等）保留并映射到 v2 等价色，兼容既有调用点。
 */
@Immutable
data class XiaoyuanColors(
    val isDark: Boolean,
    val paper: Color,
    val sidebar: Color,
    val surface: Color,
    val surfaceAlt: Color,
    val surfaceMint: Color,
    val ink: Color,
    val muted: Color,
    val lineSoft: Color,
    val inkBorder: Color,
    val yellow: Color,
    val yellowBand: Color,
    val yellowTint: Color,
    val blue: Color,
    val blueBand: Color,
    val blueTint: Color,
    val green: Color,
    val mintBand: Color,
    val greenTint: Color,
    val red: Color,
    val redTint: Color,
    val sandBand: Color,
    val track: Color,
    // ---- 兼容旧字段 ----
    val bg: Color,
    val hover: Color,
    val selected: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val textSubtle: Color,
    val border: Color,
    val inputBorder: Color,
    val primary: Color,
    val onPrimary: Color,
    val userBubble: Color,
    val amberAccent: Color,
    val amberSoft: Color,
    val brandYellow: Color,
    val brandBlue: Color,
    val error: Color,
    val errorBg: Color,
    val success: Color,
    val successBg: Color,
    val hardBorder: Color,
    val hardShadow: Color,
) {
    companion object {
        private val InkOnYellow = Color(0xFF1C1B18)

        val Light = XiaoyuanColors(
            isDark = false,
            paper = Color(0xFFF6F4EE),
            sidebar = Color(0xFFFBF9F4),
            surface = Color(0xFFFFFFFF),
            surfaceAlt = Color(0xFFFAF8F2),
            surfaceMint = Color(0xFFEDF8F0),
            ink = Color(0xFF1C1B18),
            muted = Color(0xFF6B6860),
            lineSoft = Color(0xFFDDD9CE),
            inkBorder = Color(0xFF1C1B18),
            yellow = Color(0xFFFBEA5A),
            yellowBand = Color(0xFFFDF4B8),
            yellowTint = Color(0xFFFEF9D8),
            blue = Color(0xFF1C55C4),
            blueBand = Color(0xFFEAF1FD),
            blueTint = Color(0xFFEEF4FF),
            green = Color(0xFF2D8A3E),
            mintBand = Color(0xFFEDF8F0),
            greenTint = Color(0xFFEAF7EE),
            red = Color(0xFFD12A22),
            redTint = Color(0xFFFDECEC),
            sandBand = Color(0xFFEFECE4),
            track = Color(0xFFE5E1D6),
            bg = Color(0xFFF6F4EE),
            hover = Color(0xFFFAF8F2),
            selected = Color(0xFFFEF9D8),
            textPrimary = Color(0xFF1C1B18),
            textMuted = Color(0xFF6B6860),
            textSubtle = Color(0xFF8A877C),
            border = Color(0xFFDDD9CE),
            inputBorder = Color(0xFFDDD9CE),
            primary = Color(0xFFFBEA5A),
            onPrimary = InkOnYellow,
            userBubble = Color(0xFF1C55C4),
            amberAccent = Color(0xFFFBEA5A),
            amberSoft = Color(0xFFFEF9D8),
            brandYellow = Color(0xFFFBEA5A),
            brandBlue = Color(0xFF1C55C4),
            error = Color(0xFFD12A22),
            errorBg = Color(0xFFFDECEC),
            success = Color(0xFF2D8A3E),
            successBg = Color(0xFFEAF7EE),
            hardBorder = Color(0xFF1C1B18),
            hardShadow = Color(0xFF1C1B18),
        )

        val Dark = XiaoyuanColors(
            isDark = true,
            paper = Color(0xFF171715),
            sidebar = Color(0xFF1D1D1A),
            surface = Color(0xFF22221F),
            surfaceAlt = Color(0xFF282824),
            surfaceMint = Color(0xFF18291E),
            ink = Color(0xFFF2F0E8),
            muted = Color(0xFF9E9B91),
            lineSoft = Color(0xFF363632),
            inkBorder = Color(0xFF55534B),
            yellow = Color(0xFFFBEA5A),
            yellowBand = Color(0xFF2E2B16),
            yellowTint = Color(0xFF2B2918),
            blue = Color(0xFF6B9EFF),
            blueBand = Color(0xFF1B253A),
            blueTint = Color(0xFF1E283D),
            green = Color(0xFF4ADE80),
            mintBand = Color(0xFF18291E),
            greenTint = Color(0xFF192C20),
            red = Color(0xFFF87171),
            redTint = Color(0xFF381D1D),
            sandBand = Color(0xFF22221E),
            track = Color(0xFF353530),
            bg = Color(0xFF171715),
            hover = Color(0xFF282824),
            selected = Color(0xFF2B2918),
            textPrimary = Color(0xFFF2F0E8),
            textMuted = Color(0xFF9E9B91),
            textSubtle = Color(0xFF7C7A72),
            border = Color(0xFF363632),
            inputBorder = Color(0xFF363632),
            primary = Color(0xFFFBEA5A),
            onPrimary = InkOnYellow,
            userBubble = Color(0xFF6B9EFF),
            amberAccent = Color(0xFFFBEA5A),
            amberSoft = Color(0xFF2B2918),
            brandYellow = Color(0xFFFBEA5A),
            brandBlue = Color(0xFF6B9EFF),
            error = Color(0xFFF87171),
            errorBg = Color(0xFF381D1D),
            success = Color(0xFF4ADE80),
            successBg = Color(0xFF192C20),
            hardBorder = Color(0xFF55534B),
            hardShadow = Color(0xFF0A0A09),
        )

        /** 悬浮岛（浅色）：无分割线、圆润悬浮胶囊与冷浅灰底。 */
        val IslandLight = Light.copy(
            paper = Color(0xFFF4F4F6),
            sidebar = Color(0xFFF4F4F6),
            surface = Color(0xFFFFFFFF),
            surfaceAlt = Color(0xFFF0F0F4),
            surfaceMint = Color(0xFFEDF8F0),
            ink = Color(0xFF1D1D1F),
            muted = Color(0xFF6E6E73),
            lineSoft = Color(0x12000000),
            inkBorder = Color(0x29000000),
            yellow = Color(0xFF1D1D1F),
            yellowBand = Color(0xFFF4F4F6),
            yellowTint = Color(0x141D1D1F),
            blueBand = Color(0xFFF4F4F6),
            mintBand = Color(0xFFF4F4F6),
            sandBand = Color(0xFFF4F4F6),
            track = Color(0xFFE5E5EC),
            bg = Color(0xFFF4F4F6),
            hover = Color(0x0B000000),
            selected = Color(0xFFFFFFFF),
            textPrimary = Color(0xFF1D1D1F),
            textMuted = Color(0xFF6E6E73),
            textSubtle = Color(0xFF98989D),
            border = Color(0x12000000),
            inputBorder = Color(0x1C000000),
            primary = Color(0xFF1D1D1F),
            onPrimary = Color(0xFFFFFFFF),
            amberAccent = Color(0xFF1D1D1F),
            amberSoft = Color(0x141D1D1F),
            brandYellow = Color(0xFF1D1D1F),
            hardBorder = Color(0x29000000),
            hardShadow = Color(0x1A000000),
        )

        /** 悬浮岛（深色适配）。 */
        val IslandDark = Dark.copy(
            paper = Color(0xFF141416),
            sidebar = Color(0xFF141416),
            surface = Color(0xFF1F1F23),
            surfaceAlt = Color(0xFF28282E),
            ink = Color(0xFFF5F5F7),
            muted = Color(0xFF98989D),
            lineSoft = Color(0x1FFFFFFF),
            inkBorder = Color(0x3DFFFFFF),
            yellow = Color(0xFFF5F5F7),
            yellowBand = Color(0xFF141416),
            yellowTint = Color(0x1FF5F5F7),
            blueBand = Color(0xFF141416),
            mintBand = Color(0xFF141416),
            sandBand = Color(0xFF141416),
            track = Color(0xFF34343B),
            bg = Color(0xFF141416),
            hover = Color(0xFF28282E),
            selected = Color(0xFF2C2C32),
            textPrimary = Color(0xFFF5F5F7),
            textMuted = Color(0xFF98989D),
            textSubtle = Color(0xFF787880),
            border = Color(0x1FFFFFFF),
            inputBorder = Color(0x2EFFFFFF),
            primary = Color(0xFFF5F5F7),
            onPrimary = Color(0xFF141416),
            amberAccent = Color(0xFFF5F5F7),
            amberSoft = Color(0x1FF5F5F7),
            brandYellow = Color(0xFFF5F5F7),
            hardBorder = Color(0x3DFFFFFF),
            hardShadow = Color(0x33000000),
        )

        /** 瑞士网格（浅色）：锐利 1px 墨黑网格线与安全橙点缀。 */
        val SwissLight = Light.copy(
            paper = Color(0xFFF7F7F5),
            sidebar = Color(0xFFEFEFEB),
            surface = Color(0xFFFFFFFF),
            surfaceAlt = Color(0xFFEAEAE4),
            ink = Color(0xFF111111),
            muted = Color(0xFF555550),
            lineSoft = Color(0xFF111111),
            inkBorder = Color(0xFF111111),
            yellow = Color(0xFFFF4D00),
            yellowBand = Color(0xFFFFFFFF),
            yellowTint = Color(0xFFFFF1EB),
            blueBand = Color(0xFFEAEAE4),
            mintBand = Color(0xFFEAEAE4),
            sandBand = Color(0xFFEAEAE4),
            track = Color(0xFFEAEAE4),
            bg = Color(0xFFF7F7F5),
            hover = Color(0xFFE7E7E2),
            selected = Color(0xFFFFFFFF),
            textPrimary = Color(0xFF111111),
            textMuted = Color(0xFF555550),
            textSubtle = Color(0xFF888882),
            border = Color(0xFF111111),
            inputBorder = Color(0xFF111111),
            primary = Color(0xFFFF4D00),
            onPrimary = Color(0xFFFFFFFF),
            amberAccent = Color(0xFFFF4D00),
            amberSoft = Color(0x1FFF4D00),
            brandYellow = Color(0xFFFF4D00),
            hardBorder = Color(0xFF111111),
            hardShadow = Color.Transparent,
        )

        /** 瑞士网格（深色适配）。 */
        val SwissDark = Dark.copy(
            paper = Color(0xFF121211),
            sidebar = Color(0xFF181816),
            surface = Color(0xFF1C1C1A),
            surfaceAlt = Color(0xFF262623),
            ink = Color(0xFFF5F5F2),
            muted = Color(0xFFA0A098),
            lineSoft = Color(0xFF4A4A44),
            inkBorder = Color(0xFF6B6B62),
            yellow = Color(0xFFFF5A14),
            yellowBand = Color(0xFF1C1C1A),
            yellowTint = Color(0xFF331C12),
            blueBand = Color(0xFF262623),
            mintBand = Color(0xFF262623),
            sandBand = Color(0xFF262623),
            track = Color(0xFF32322D),
            bg = Color(0xFF121211),
            hover = Color(0xFF262623),
            selected = Color(0xFF2A2A26),
            textPrimary = Color(0xFFF5F5F2),
            textMuted = Color(0xFFA0A098),
            textSubtle = Color(0xFF787872),
            border = Color(0xFF4A4A44),
            inputBorder = Color(0xFF4A4A44),
            primary = Color(0xFFFF5A14),
            onPrimary = Color(0xFFFFFFFF),
            amberAccent = Color(0xFFFF5A14),
            amberSoft = Color(0x29FF5A14),
            brandYellow = Color(0xFFFF5A14),
            hardBorder = Color(0xFF6B6B62),
            hardShadow = Color.Transparent,
        )

        fun forAppearance(appearance: AppAppearance, darkTheme: Boolean): XiaoyuanColors = when (appearance) {
            AppAppearance.CLASSIC -> if (darkTheme) Dark else Light
            AppAppearance.ISLAND -> if (darkTheme) IslandDark else IslandLight
            AppAppearance.SWISS -> if (darkTheme) SwissDark else SwissLight
        }
    }
}

/** 外观形态令牌：随 classic / island / swiss 同步切换圆角、描边、阴影与排版。 */
@Immutable
data class XiaoyuanStyle(
    val appearance: AppAppearance,
    val cardRadius: Dp,
    val buttonRadius: Dp,
    val inputRadius: Dp,
    val tagRadius: Dp,
    val segmentRadius: Dp,
    val segmentItemRadius: Dp,
    val borderWidth: Dp,
    val useHardShadow: Boolean,
    val useSoftElevation: Boolean,
    val showTopBarDivider: Boolean,
    val useSerifHeadings: Boolean,
) {
    companion object {
        val Classic = XiaoyuanStyle(
            appearance = AppAppearance.CLASSIC,
            cardRadius = 12.dp,
            buttonRadius = 8.dp,
            inputRadius = 10.dp,
            tagRadius = 6.dp,
            segmentRadius = 10.dp,
            segmentItemRadius = 7.dp,
            borderWidth = 1.5.dp,
            useHardShadow = true,
            useSoftElevation = false,
            showTopBarDivider = true,
            useSerifHeadings = true,
        )

        val Island = XiaoyuanStyle(
            appearance = AppAppearance.ISLAND,
            cardRadius = 20.dp,
            buttonRadius = 999.dp,
            inputRadius = 14.dp,
            tagRadius = 999.dp,
            segmentRadius = 999.dp,
            segmentItemRadius = 999.dp,
            borderWidth = 1.dp,
            useHardShadow = false,
            useSoftElevation = true,
            showTopBarDivider = false,
            useSerifHeadings = false,
        )

        val Swiss = XiaoyuanStyle(
            appearance = AppAppearance.SWISS,
            cardRadius = 2.dp,
            buttonRadius = 2.dp,
            inputRadius = 2.dp,
            tagRadius = 2.dp,
            segmentRadius = 2.dp,
            segmentItemRadius = 2.dp,
            borderWidth = 1.dp,
            useHardShadow = false,
            useSoftElevation = false,
            showTopBarDivider = true,
            useSerifHeadings = false,
        )

        fun of(appearance: AppAppearance): XiaoyuanStyle = when (appearance) {
            AppAppearance.CLASSIC -> Classic
            AppAppearance.ISLAND -> Island
            AppAppearance.SWISS -> Swiss
        }
    }
}

/** 当前生效色板，由 [XiaoyuanTheme] 注入。 */
val LocalXiaoyuanColors = staticCompositionLocalOf { XiaoyuanColors.Light }

/** 当前生效形态令牌，由 [XiaoyuanTheme] 注入。 */
val LocalXiaoyuanStyle = staticCompositionLocalOf { XiaoyuanStyle.Classic }
