package com.ryan406.xiaoyuan.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.components.XyDottedTextButton
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle

/**
 * 回复详情底部弹窗：仅展示等待耗时 / 模型来源 / Token 明细。
 */
@Composable
fun MessageDetailSheet(detail: MessageDetail, onDismiss: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val waitLabel = detail.waitMs?.let { "$it ms" } ?: "—"
    val modelLabel = listOfNotNull(detail.model, detail.source)
        .filter { it.isNotBlank() }
        .joinToString(" · ")
        .ifBlank { "—" }
    val tokenLabel = if (detail.promptTokens != null || detail.completionTokens != null) {
        "输入 ${detail.promptTokens ?: 0} / 输出 ${detail.completionTokens ?: 0}"
    } else {
        "—"
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.45f))
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onDismiss,
            ),
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(topStart = style.cardRadius, topEnd = style.cardRadius))
                .background(colors.surface)
                .border(style.borderWidth, colors.inkBorder, RoundedCornerShape(topStart = style.cardRadius, topEnd = style.cardRadius))
                .pointerInput(Unit) { detectTapGestures { } }
                .navigationBarsPadding()
                .padding(top = 12.dp, bottom = 22.dp)
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Box(
                modifier = Modifier
                    .width(36.dp)
                    .height(4.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(colors.border)
                    .align(Alignment.CenterHorizontally),
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "回复详情",
                    color = colors.ink,
                    fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                    fontSize = 17.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.weight(1f),
                )
                XyDottedTextButton(text = "关闭", onClick = onDismiss)
            }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                KvRow("等待耗时", waitLabel)
                KvRow("模型 / 来源", modelLabel)
                KvRow("Token 明细", tokenLabel)
            }
        }
    }
}

@Composable
private fun KvRow(key: String, value: String) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = RoundedCornerShape(style.inputRadius)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(colors.surfaceAlt)
            .border(style.borderWidth, colors.lineSoft, shape)
            .padding(horizontal = 11.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text = key, color = colors.textMuted, fontSize = 13.sp, modifier = Modifier.weight(1f))
        Text(text = value, color = colors.textPrimary, fontSize = 13.sp)
    }
}
