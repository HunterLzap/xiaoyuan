package com.ryan406.xiaoyuan.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle


/** 开关（随当前外观切换圆角与描边）。 */
@Composable
fun XySwitch(
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val trackRadius = if (style.appearance == AppAppearance.SWISS) 2.dp else 999.dp
    val thumbShape = if (style.appearance == AppAppearance.SWISS) RoundedCornerShape(2.dp) else CircleShape
    Box(
        modifier = modifier
            .width(44.dp)
            .height(24.dp)
            .background(if (checked) colors.yellow else colors.track, RoundedCornerShape(trackRadius))
            .drawBehind {
                val r = trackRadius.toPx().coerceAtMost(size.minDimension / 2f)
                drawRoundRect(
                    color = if (checked) colors.inkBorder else colors.lineSoft,
                    cornerRadius = CornerRadius(r, r),
                    style = Stroke(width = style.borderWidth.toPx()),
                )
            }
            .clip(RoundedCornerShape(trackRadius))
            .clickable { onCheckedChange(!checked) },
    ) {
        Box(
            modifier = Modifier
                .align(if (checked) Alignment.CenterEnd else Alignment.CenterStart)
                .padding(horizontal = 2.dp)
                .size(18.dp)
                .background(Color.White, thumbShape)
                .border(style.borderWidth, colors.inkBorder, thumbShape),
        )
    }
}

/** 输入框（随当前外观切换圆角与背景）。 */
@Composable
fun XyTextField(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    placeholder: String = "",
    singleLine: Boolean = true,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val fieldBg = if (style.appearance == AppAppearance.ISLAND) colors.surfaceAlt else colors.surface
    BasicTextField(
        value = value,
        onValueChange = onValueChange,
        singleLine = singleLine,
        cursorBrush = SolidColor(colors.blue),
        textStyle = TextStyle(color = colors.ink, fontSize = 13.sp),
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(
                shape = RoundedCornerShape(style.inputRadius),
                backgroundColor = fieldBg,
                borderColor = colors.inputBorder,
                borderWidth = style.borderWidth,
            )
            .padding(horizontal = 10.dp, vertical = 8.dp),
        decorationBox = { inner ->
            if (value.isEmpty() && placeholder.isNotEmpty()) {
                Text(placeholder, color = colors.muted, fontSize = 13.sp)
            }
            inner()
        },
    )
}

/** 横向标签（随当前外观切换圆角与选中态）。 */
@Composable
fun XyChip(
    text: String,
    active: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(if (style.appearance == AppAppearance.SWISS) 2.dp else 999.dp)
    Row(
        modifier = modifier
            .then(
                if (active) {
                    Modifier.xyAccentSurface(
                        style = style,
                        shape = shape,
                        backgroundColor = colors.yellow,
                        borderColor = if (style.appearance == AppAppearance.SWISS) colors.yellow else colors.inkBorder,
                        shadowColor = colors.hardShadow,
                    )
                } else {
                    Modifier.xySoftSurface(
                        shape = shape,
                        backgroundColor = colors.surface,
                        borderColor = colors.lineSoft,
                        borderWidth = style.borderWidth,
                        softElevation = if (style.useSoftElevation) 2.dp else 0.dp,
                    )
                },
            )
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = if (active) colors.onPrimary else colors.muted,
                modifier = Modifier.size(14.dp),
            )
        }
        Text(
            text = text,
            color = if (active) colors.onPrimary else colors.muted,
            fontSize = 13.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
        )
    }
}
