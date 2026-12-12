package com.ryan406.xiaoyuan.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanStyle


/** 柔彩章节色带。 */
enum class XyBand { NONE, YELLOW, BLUE, MINT, SAND }

fun XyBand.background(colors: XiaoyuanColors): Color = when (this) {
    XyBand.NONE -> colors.surfaceAlt
    XyBand.YELLOW -> colors.yellowBand
    XyBand.BLUE -> colors.blueBand
    XyBand.MINT -> colors.mintBand
    XyBand.SAND -> colors.sandBand
}

/** 彩底图标徽章色调。 */
enum class XyBadgeTone { BLUE, YELLOW, GREEN, RED, NEUTRAL }

/** 贴纸表面：2dp 墨黑硬描边 + 无模糊错位硬投影（仅主操作/焦点元素使用）。 */
fun Modifier.xyStickerSurface(
    shape: Shape,
    backgroundColor: Color,
    borderColor: Color,
    borderWidth: Dp = 2.dp,
    shadowColor: Color,
    shadowOffset: Dp = 2.dp,
): Modifier = drawBehind {
    val outline = shape.createOutline(size, layoutDirection, this)
    translate(left = shadowOffset.toPx(), top = shadowOffset.toPx()) {
        drawOutline(outline, color = shadowColor)
    }
    drawOutline(outline, color = backgroundColor)
    drawOutline(outline, color = borderColor, style = Stroke(width = borderWidth.toPx()))
}

/** 柔和表面：自动按当前外观切换描边与轻阴影。 */
fun Modifier.xySoftSurface(
    shape: Shape,
    backgroundColor: Color,
    borderColor: Color,
    borderWidth: Dp = 1.5.dp,
    softElevation: Dp = 0.dp,
): Modifier = this
    .then(
        if (softElevation > 0.dp) {
            Modifier.shadow(
                elevation = softElevation,
                shape = shape,
                ambientColor = Color(0x1A000000),
                spotColor = Color(0x1F000000),
            )
        } else {
            Modifier
        },
    )
    .drawBehind {
        val outline = shape.createOutline(size, layoutDirection, this)
        drawOutline(outline, color = backgroundColor)
        if (borderWidth > 0.dp) {
            drawOutline(outline, color = borderColor, style = Stroke(width = borderWidth.toPx()))
        }
    }

/** 按当前外观渲染主操作表面：经典用贴纸硬投影、悬浮岛用胶囊轻阴影、瑞士网格用锐利边框。 */
internal fun Modifier.xyAccentSurface(
    style: XiaoyuanStyle,
    shape: Shape,
    backgroundColor: Color,
    borderColor: Color,
    shadowColor: Color,
): Modifier = when (style.appearance) {
    AppAppearance.CLASSIC -> xyStickerSurface(
        shape = shape,
        backgroundColor = backgroundColor,
        borderColor = borderColor,
        shadowColor = shadowColor,
        shadowOffset = 2.dp,
    )
    AppAppearance.ISLAND -> xySoftSurface(
        shape = shape,
        backgroundColor = backgroundColor,
        borderColor = Color.Transparent,
        borderWidth = 0.dp,
        softElevation = 4.dp,
    )
    AppAppearance.SWISS -> xySoftSurface(
        shape = shape,
        backgroundColor = backgroundColor,
        borderColor = borderColor,
        borderWidth = style.borderWidth,
    )
}

/** 28dp 彩底圆角小图标徽章。 */
@Composable
fun XyIconBadge(
    icon: ImageVector,
    tone: XyBadgeTone,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val radius = when (style.appearance) {
        AppAppearance.CLASSIC -> 8.dp
        AppAppearance.ISLAND -> 10.dp
        AppAppearance.SWISS -> 2.dp
    }
    val bg: Color
    val fg: Color
    when (tone) {
        XyBadgeTone.BLUE -> { bg = colors.blueTint; fg = colors.blue }
        XyBadgeTone.YELLOW -> {
            bg = colors.yellowTint
            fg = if (style.appearance == AppAppearance.CLASSIC && !colors.isDark) colors.onPrimary else colors.yellow
        }
        XyBadgeTone.GREEN -> { bg = colors.greenTint; fg = colors.green }
        XyBadgeTone.RED -> { bg = colors.redTint; fg = colors.red }
        XyBadgeTone.NEUTRAL -> { bg = colors.surfaceAlt; fg = colors.ink }
    }
    Box(
        modifier = modifier
            .size(28.dp)
            .background(bg, RoundedCornerShape(radius))
            .drawBehind {
                drawRoundRect(
                    color = fg.copy(alpha = 0.35f),
                    cornerRadius = CornerRadius(radius.toPx(), radius.toPx()),
                    style = Stroke(width = style.borderWidth.toPx()),
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(15.dp))
    }
}

/** 小圆全端统一品牌剪影头像（纯透明无底板，可选在线状态绿点）。 */
@Composable
fun XyAvatar(online: Boolean = true, modifier: Modifier = Modifier) {
    val colors = LocalXiaoyuanColors.current
    Box(
        modifier = modifier.size(30.dp),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = XyIcons.XiaoyuanBrand,
            contentDescription = "小圆",
            tint = colors.ink,
            modifier = Modifier.size(28.dp),
        )
        if (online) {
            Box(
                modifier = Modifier
                    .align(Alignment.BottomEnd)
                    .offset(x = 1.dp, y = 1.dp)
                    .size(9.dp)
                    .background(colors.green, CircleShape)
                    .border(2.dp, colors.surface, CircleShape),
            )
        }
    }
}

/** 34dp 图标按钮（随当前外观切换描边与圆角；activeBlue 时为主蓝强调）。 */
@Composable
fun XyIconButton(
    icon: ImageVector,
    contentDescription: String?,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    tint: Color = LocalXiaoyuanColors.current.ink,
    activeBlue: Boolean = false,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.buttonRadius)
    Box(
        modifier = modifier
            .size(34.dp)
            .then(
                if (activeBlue) {
                    Modifier.xyAccentSurface(
                        style = style,
                        shape = shape,
                        backgroundColor = colors.blue,
                        borderColor = colors.inkBorder,
                        shadowColor = colors.hardShadow,
                    )
                } else {
                    Modifier.xySoftSurface(
                        shape = shape,
                        backgroundColor = colors.surface,
                        borderColor = colors.lineSoft,
                        borderWidth = style.borderWidth,
                        softElevation = if (style.useSoftElevation) 3.dp else 0.dp,
                    )
                },
            )
            .clip(shape)
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDescription,
            tint = if (activeBlue) Color.White else tint,
            modifier = Modifier.size(18.dp),
        )
    }
}

enum class XyTagTone { AMBER, SUCCESS, ERROR, NEUTRAL }

/** 状态胶囊徽章（柔和描边；AMBER 为主色强调）。 */
@Composable
fun XyStatusTag(text: String, tone: XyTagTone, modifier: Modifier = Modifier) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val fg: Color
    val bg: Color
    val border: Color
    when (tone) {
        XyTagTone.AMBER -> { fg = colors.onPrimary; bg = colors.yellow; border = colors.inkBorder }
        XyTagTone.SUCCESS -> { fg = colors.green; bg = colors.greenTint; border = colors.green.copy(alpha = 0.35f) }
        XyTagTone.ERROR -> { fg = colors.red; bg = colors.redTint; border = colors.red.copy(alpha = 0.35f) }
        XyTagTone.NEUTRAL -> { fg = colors.ink; bg = colors.surfaceAlt; border = colors.lineSoft }
    }
    val shape = RoundedCornerShape(style.tagRadius)
    Box(
        modifier = modifier
            .background(bg, shape)
            .drawBehind {
                val r = style.tagRadius.toPx().coerceAtMost(size.minDimension / 2f)
                drawRoundRect(
                    color = border,
                    cornerRadius = CornerRadius(r, r),
                    style = Stroke(width = style.borderWidth.toPx()),
                )
            }
            .padding(horizontal = 8.dp, vertical = 3.dp),
    ) {
        Text(text = text, color = fg, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

/** 柔和卡片容器（随外观切换圆角、描边与悬浮阴影）。 */
@Composable
fun XyCard(
    modifier: Modifier = Modifier,
    backgroundColor: Color? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.cardRadius)
    Column(
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(
                shape = shape,
                backgroundColor = backgroundColor ?: colors.surface,
                borderColor = colors.lineSoft,
                borderWidth = style.borderWidth,
                softElevation = if (style.useSoftElevation) 6.dp else 0.dp,
            )
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content,
    )
}

/** 章节卡片：头带 + 彩底图标徽章 + 标题 + 内容区。 */
@Composable
fun XySectionCard(
    title: String,
    icon: ImageVector,
    tone: XyBadgeTone,
    modifier: Modifier = Modifier,
    band: XyBand = XyBand.NONE,
    trailing: @Composable RowScope.() -> Unit = {},
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.cardRadius)
    val headerBg = when (style.appearance) {
        AppAppearance.CLASSIC -> band.background(colors)
        AppAppearance.ISLAND -> Color.Transparent
        AppAppearance.SWISS -> colors.surfaceAlt
    }
    Column(
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(
                shape = shape,
                backgroundColor = colors.surface,
                borderColor = colors.lineSoft,
                borderWidth = style.borderWidth,
                softElevation = if (style.useSoftElevation) 6.dp else 0.dp,
            )
            .clip(shape),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(headerBg)
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            XyIconBadge(icon = icon, tone = tone)
            Text(
                text = title,
                color = colors.ink,
                fontSize = 14.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            trailing()
        }
        Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))
        Column(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
            content = content,
        )
    }
}

@Composable
fun XyPrimaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.buttonRadius)
    val border = if (style.appearance == AppAppearance.SWISS) colors.yellow else colors.inkBorder
    Row(
        modifier = modifier
            .xyAccentSurface(
                style = style,
                shape = shape,
                backgroundColor = colors.yellow,
                borderColor = border,
                shadowColor = colors.hardShadow,
            )
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, tint = colors.onPrimary, modifier = Modifier.size(15.dp))
        }
        Text(text = text, color = colors.onPrimary, fontSize = 13.sp, fontWeight = FontWeight.Bold, maxLines = 1)
    }
}

@Composable
fun XySecondaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.buttonRadius)
    Row(
        modifier = modifier
            .xySoftSurface(
                shape = shape,
                backgroundColor = colors.surface,
                borderColor = colors.lineSoft,
                borderWidth = style.borderWidth,
                softElevation = if (style.useSoftElevation) 3.dp else 0.dp,
            )
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, tint = colors.ink, modifier = Modifier.size(15.dp))
        }
        Text(text = text, color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

@Composable
fun XySuccessButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.buttonRadius)
    Row(
        modifier = modifier
            .xyAccentSurface(
                style = style,
                shape = shape,
                backgroundColor = colors.green,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
            )
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(15.dp))
        }
        Text(text = text, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold, maxLines = 1)
    }
}

@Composable
fun XyDangerGhostButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.buttonRadius)
    Row(
        modifier = modifier
            .xyAccentSurface(
                style = style,
                shape = shape,
                backgroundColor = colors.red,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
            )
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (icon != null) {
            Icon(icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(15.dp))
        }
        Text(text = text, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold, maxLines = 1)
    }
}

/** 次级文本按钮：文字底边绘制蓝色圆点虚线下划线。 */
@Composable
fun XyDottedTextButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    Text(
        text = text,
        color = colors.blue,
        fontSize = 12.sp,
        fontWeight = FontWeight.Bold,
        maxLines = 1,
        modifier = modifier
            .clickable(onClick = onClick)
            .drawBehind {
                val radius = 1.2.dp.toPx()
                val gap = 2.8.dp.toPx()
                val step = radius * 2 + gap
                val y = size.height - 1.dp.toPx()
                var x = radius
                while (x <= size.width - radius) {
                    drawCircle(color = colors.blue, radius = radius, center = Offset(x, y))
                    x += step
                }
            }
            .padding(bottom = 2.dp),
    )
}

/** 分段页签（随当前外观切换容器与选中态样式）。 */
@Composable
fun XySegmentedTabs(
    labels: List<String>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    icons: List<ImageVector?>? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val outerShape = RoundedCornerShape(style.segmentRadius)
    val itemShape = RoundedCornerShape(style.segmentItemRadius)
    val activeBg = when (style.appearance) {
        AppAppearance.CLASSIC -> colors.yellow
        AppAppearance.ISLAND -> colors.surface
        AppAppearance.SWISS -> colors.ink
    }
    val activeFg = when (style.appearance) {
        AppAppearance.CLASSIC -> colors.onPrimary
        AppAppearance.ISLAND -> colors.ink
        AppAppearance.SWISS -> colors.surface
    }
    Row(
        modifier = modifier
            .xySoftSurface(
                shape = outerShape,
                backgroundColor = if (style.appearance == AppAppearance.ISLAND) colors.surfaceAlt else colors.surface,
                borderColor = colors.lineSoft,
                borderWidth = style.borderWidth,
            )
            .padding(3.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        labels.forEachIndexed { index, label ->
            val active = index == selectedIndex
            val icon = icons?.getOrNull(index)
            Row(
                modifier = Modifier
                    .weight(1f)
                    .then(
                        if (active) {
                            when (style.appearance) {
                                AppAppearance.CLASSIC -> Modifier
                                    .background(activeBg, itemShape)
                                    .drawBehind {
                                        val r = style.segmentItemRadius.toPx().coerceAtMost(size.minDimension / 2f)
                                        drawRoundRect(
                                            color = colors.inkBorder,
                                            cornerRadius = CornerRadius(r, r),
                                            style = Stroke(width = style.borderWidth.toPx()),
                                        )
                                    }
                                AppAppearance.ISLAND -> Modifier.xySoftSurface(
                                    shape = itemShape,
                                    backgroundColor = activeBg,
                                    borderColor = Color.Transparent,
                                    borderWidth = 0.dp,
                                    softElevation = 3.dp,
                                )
                                AppAppearance.SWISS -> Modifier.background(activeBg, itemShape)
                            }
                        } else {
                            Modifier
                        },
                    )
                    .clip(itemShape)
                    .clickable { onSelect(index) }
                    .padding(vertical = 6.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (icon != null) {
                    Icon(
                        imageVector = icon,
                        contentDescription = null,
                        tint = if (active) activeFg else colors.muted,
                        modifier = Modifier.size(14.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                }
                Text(
                    text = label,
                    color = if (active) activeFg else colors.muted,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                )
            }
        }
    }
}

/** 通用顶栏：随外观切换色带、标题字体与底线。 */
@Composable
fun XyTopBar(
    title: String,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    band: XyBand = XyBand.NONE,
    trailing: @Composable RowScope.() -> Unit = {},
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val topBg = when (style.appearance) {
        AppAppearance.CLASSIC -> band.background(colors)
        AppAppearance.ISLAND -> colors.paper
        AppAppearance.SWISS -> colors.surface
    }
    Column(modifier = modifier.fillMaxWidth().background(topBg)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .height(56.dp)
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (onBack != null) {
                XyIconButton(
                    icon = XyIcons.ArrowLeft,
                    contentDescription = "返回",
                    onClick = onBack,
                )
            }
            Text(
                text = title,
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            trailing()
        }
        if (style.showTopBarDivider) {
            Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))
        }
    }
}

/** 按当前外观构建弹窗容器修饰符（经典硬投影、悬浮岛轻阴影、瑞士网格锐利边框无阴影）。 */
@Composable
private fun xyDialogModifier(
    colors: XiaoyuanColors,
    style: XiaoyuanStyle,
    shape: Shape,
): Modifier = when (style.appearance) {
    AppAppearance.CLASSIC -> Modifier.xyStickerSurface(
        shape = shape,
        backgroundColor = colors.surface,
        borderColor = colors.inkBorder,
        borderWidth = 2.dp,
        shadowColor = colors.hardShadow,
        shadowOffset = 3.dp,
    )
    AppAppearance.ISLAND -> Modifier.xySoftSurface(
        shape = shape,
        backgroundColor = colors.surface,
        borderColor = colors.lineSoft,
        borderWidth = style.borderWidth,
        softElevation = 14.dp,
    )
    AppAppearance.SWISS -> Modifier.xySoftSurface(
        shape = shape,
        backgroundColor = colors.surface,
        borderColor = colors.inkBorder,
        borderWidth = style.borderWidth,
    )
}

/** 随当前外观（经典 / 悬浮岛 / 瑞士网格）联动的通用居中弹窗。 */
@Composable
fun XyThemedDialog(
    title: String,
    onDismiss: () -> Unit,
    confirmButton: @Composable () -> Unit,
    dismissButton: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.cardRadius)

    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .then(xyDialogModifier(colors, style, shape))
                .padding(horizontal = 20.dp, vertical = 18.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text(
                text = title,
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 16.5.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            content()
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (dismissButton != null) dismissButton()
                confirmButton()
            }
        }
    }
}

/** 随当前外观（经典 / 悬浮岛 / 瑞士网格）联动的居中反馈弹窗。 */
@Composable
fun XyFeedbackDialog(
    title: String,
    message: String,
    isError: Boolean,
    onDismiss: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.cardRadius)

    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .then(xyDialogModifier(colors, style, shape))
                .padding(horizontal = 20.dp, vertical = 18.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                XyIconBadge(
                    icon = if (isError) XyIcons.ShieldAlert else XyIcons.Check,
                    tone = if (isError) XyBadgeTone.RED else XyBadgeTone.GREEN,
                )
                Text(
                    text = title,
                    color = colors.ink,
                    fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                    fontSize = 16.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Text(
                text = message,
                color = if (isError) colors.error else colors.textPrimary,
                fontSize = 13.5.sp,
                lineHeight = 20.sp,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
            ) {
                XyPrimaryButton(text = "知道了", onClick = onDismiss)
            }
        }
    }
}
