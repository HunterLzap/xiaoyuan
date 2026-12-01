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
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors


/** 柔和贴纸开关（44x24，1.5dp 描边 + 白色圆点）。 */
@Composable
fun XySwitch(
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    Box(
        modifier = modifier
            .width(44.dp)
            .height(24.dp)
            .background(if (checked) colors.yellow else colors.track, RoundedCornerShape(999.dp))
            .drawBehind {
                drawRoundRect(
                    color = if (checked) colors.inkBorder else colors.lineSoft,
                    cornerRadius = androidx.compose.ui.geometry.CornerRadius(12.dp.toPx(), 12.dp.toPx()),
                    style = Stroke(width = 1.5.dp.toPx()),
                )
            }
            .clickable { onCheckedChange(!checked) },
    ) {
        Box(
            modifier = Modifier
                .align(if (checked) Alignment.CenterEnd else Alignment.CenterStart)
                .padding(horizontal = 2.dp)
                .size(18.dp)
                .background(Color.White, CircleShape)
                .border(1.5.dp, colors.inkBorder, CircleShape),
        )
    }
}

/** 柔和输入框（1.5dp line-soft，无硬投影）。 */
@Composable
fun XyTextField(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    placeholder: String = "",
    singleLine: Boolean = true,
) {
    val colors = LocalXiaoyuanColors.current
    BasicTextField(
        value = value,
        onValueChange = onValueChange,
        singleLine = singleLine,
        cursorBrush = SolidColor(colors.blue),
        textStyle = TextStyle(color = colors.ink, fontSize = 13.sp),
        modifier = modifier
            .fillMaxWidth()
            .xySoftSurface(RoundedCornerShape(10.dp), colors.surface, colors.lineSoft)
            .padding(horizontal = 10.dp, vertical = 8.dp),
        decorationBox = { inner ->
            if (value.isEmpty() && placeholder.isNotEmpty()) {
                Text(placeholder, color = colors.muted, fontSize = 13.sp)
            }
            inner()
        },
    )
}

/** 横向标签（柔和胶囊；选中主黄贴纸）。 */
@Composable
fun XyChip(
    text: String,
    active: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val colors = LocalXiaoyuanColors.current
    Row(
        modifier = modifier
            .then(
                if (active) {
                    Modifier.xyStickerSurface(
                        shape = RoundedCornerShape(999.dp),
                        backgroundColor = colors.yellow,
                        borderColor = colors.inkBorder,
                        shadowColor = colors.hardShadow,
                        shadowOffset = 2.dp,
                    )
                } else {
                    Modifier.xySoftSurface(RoundedCornerShape(999.dp), colors.surface, colors.lineSoft)
                },
            )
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
