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
import androidx.compose.ui.draw.drawBehind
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
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanColors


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

/** 柔和表面：1.5dp line-soft 描边、无硬投影（普通卡片/列表/输入）。 */
fun Modifier.xySoftSurface(
    shape: Shape,
    backgroundColor: Color,
    borderColor: Color,
    borderWidth: Dp = 1.5.dp,
): Modifier = drawBehind {
    val outline = shape.createOutline(size, layoutDirection, this)
    drawOutline(outline, color = backgroundColor)
    drawOutline(outline, color = borderColor, style = Stroke(width = borderWidth.toPx()))
}

/** 28dp 彩底圆角小图标徽章。 */
@Composable
fun XyIconBadge(
    icon: ImageVector,
    tone: XyBadgeTone,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    val bg: Color
    val fg: Color
    when (tone) {
        XyBadgeTone.BLUE -> { bg = colors.blueTint; fg = colors.blue }
        XyBadgeTone.YELLOW -> { bg = colors.yellowTint; fg = if (colors.isDark) colors.yellow else colors.onPrimary }
        XyBadgeTone.GREEN -> { bg = colors.greenTint; fg = colors.green }
        XyBadgeTone.RED -> { bg = colors.redTint; fg = colors.red }
        XyBadgeTone.NEUTRAL -> { bg = colors.surfaceAlt; fg = colors.ink }
    }
    Box(
        modifier = modifier
            .size(28.dp)
            .background(bg, RoundedCornerShape(8.dp))
            .drawBehind {
                drawRoundRect(
                    color = fg.copy(alpha = 0.35f),
                    cornerRadius = androidx.compose.ui.geometry.CornerRadius(8.dp.toPx(), 8.dp.toPx()),
                    style = Stroke(width = 1.5.dp.toPx()),
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(15.dp))
    }
}

/** 极简黄色圆脸「小圆」头像贴纸（带在线绿点）。 */
@Composable
fun XyAvatar(online: Boolean = true, modifier: Modifier = Modifier) {
    val colors = LocalXiaoyuanColors.current
    Box(
        modifier = modifier
            .size(30.dp)
            .xyStickerSurface(
                shape = CircleShape,
                backgroundColor = colors.yellow,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
                shadowOffset = 2.dp,
            ),
        contentAlignment = Alignment.Center,
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            Box(Modifier.size(width = 3.5.dp, height = 4.5.dp).background(colors.onPrimary, CircleShape))
            Box(Modifier.size(width = 3.5.dp, height = 4.5.dp).background(colors.onPrimary, CircleShape))
        }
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

/** 34dp 图标按钮（柔和 1.5dp 描边；activeBlue 时为主蓝贴纸）。 */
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
    val shape = RoundedCornerShape(8.dp)
    Box(
        modifier = modifier
            .size(34.dp)
            .then(
                if (activeBlue) {
                    Modifier.xyStickerSurface(
                        shape = shape,
                        backgroundColor = colors.blue,
                        borderColor = colors.inkBorder,
                        shadowColor = colors.hardShadow,
                        shadowOffset = 2.dp,
                    )
                } else {
                    Modifier.xySoftSurface(shape, colors.surface, colors.lineSoft)
                },
            )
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

/** 状态胶囊徽章（柔和描边；AMBER 为主黄贴纸）。 */
@Composable
fun XyStatusTag(text: String, tone: XyTagTone, modifier: Modifier = Modifier) {
    val colors = LocalXiaoyuanColors.current
    val fg: Color
    val bg: Color
    val border: Color
    when (tone) {
        XyTagTone.AMBER -> { fg = colors.onPrimary; bg = colors.yellow; border = colors.inkBorder }
        XyTagTone.SUCCESS -> { fg = colors.green; bg = colors.greenTint; border = colors.green.copy(alpha = 0.35f) }
        XyTagTone.ERROR -> { fg = colors.red; bg = colors.redTint; border = colors.red.copy(alpha = 0.35f) }
        XyTagTone.NEUTRAL -> { fg = colors.ink; bg = colors.surfaceAlt; border = colors.lineSoft }
    }
    Box(
        modifier = modifier
            .background(bg, RoundedCornerShape(6.dp))
            .drawBehind {
                drawRoundRect(
                    color = border,
                    cornerRadius = androidx.compose.ui.geometry.CornerRadius(6.dp.toPx(), 6.dp.toPx()),
                    style = Stroke(width = if (tone == XyTagTone.AMBER) 1.5.dp.toPx() else 1.5.dp.toPx()),
                )
            }
            .padding(horizontal = 8.dp, vertical = 3.dp),
    ) {
        Text(text = text, color = fg, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

/** 柔和卡片容器（1.5dp line-soft，无硬投影）。 */
@Composable
fun XyCard(
    modifier: Modifier = Modifier,
    backgroundColor: Color? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    Column(
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(RoundedCornerShape(12.dp), backgroundColor ?: colors.surface, colors.lineSoft)
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content,
    )
}

/** 章节卡片：柔彩头带 + 彩底图标徽章 + 标题 + 内容区。 */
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
    Column(
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(RoundedCornerShape(12.dp), colors.surface, colors.lineSoft),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(band.background(colors))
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
        Box(Modifier.fillMaxWidth().height(1.5.dp).background(colors.lineSoft))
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
    Row(
        modifier = modifier
            .xyStickerSurface(
                shape = RoundedCornerShape(8.dp),
                backgroundColor = colors.yellow,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
                shadowOffset = 2.dp,
            )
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
    Row(
        modifier = modifier
            .xySoftSurface(RoundedCornerShape(8.dp), colors.surface, colors.lineSoft)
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
    Row(
        modifier = modifier
            .xyStickerSurface(
                shape = RoundedCornerShape(8.dp),
                backgroundColor = colors.green,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
                shadowOffset = 2.dp,
            )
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
    Row(
        modifier = modifier
            .xyStickerSurface(
                shape = RoundedCornerShape(8.dp),
                backgroundColor = colors.red,
                borderColor = colors.inkBorder,
                shadowColor = colors.hardShadow,
                shadowOffset = 2.dp,
            )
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

/** 分段页签（柔和容器；选中主黄贴纸）。 */
@Composable
fun XySegmentedTabs(
    labels: List<String>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    icons: List<ImageVector?>? = null,
) {
    val colors = LocalXiaoyuanColors.current
    Row(
        modifier = modifier
            .xySoftSurface(RoundedCornerShape(10.dp), colors.surface, colors.lineSoft)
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
                            Modifier
                                .background(colors.yellow, RoundedCornerShape(7.dp))
                                .drawBehind {
                                    drawRoundRect(
                                        color = colors.inkBorder,
                                        cornerRadius = androidx.compose.ui.geometry.CornerRadius(7.dp.toPx(), 7.dp.toPx()),
                                        style = Stroke(width = 1.5.dp.toPx()),
                                    )
                                }
                        } else {
                            Modifier
                        },
                    )
                    .clickable { onSelect(index) }
                    .padding(vertical = 6.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (icon != null) {
                    Icon(
                        imageVector = icon,
                        contentDescription = null,
                        tint = if (active) colors.onPrimary else colors.muted,
                        modifier = Modifier.size(14.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                }
                Text(
                    text = label,
                    color = if (active) colors.onPrimary else colors.muted,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                )
            }
        }
    }
}

/** 通用顶栏：柔彩章节色带 + 衬线标题 + 1.5dp 底线。 */
@Composable
fun XyTopBar(
    title: String,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    band: XyBand = XyBand.NONE,
    trailing: @Composable RowScope.() -> Unit = {},
) {
    val colors = LocalXiaoyuanColors.current
    Column(modifier = modifier.fillMaxWidth().background(band.background(colors))) {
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
                fontFamily = FontFamily.Serif,
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            trailing()
        }
        Box(Modifier.fillMaxWidth().height(1.5.dp).background(colors.lineSoft))
    }
}
