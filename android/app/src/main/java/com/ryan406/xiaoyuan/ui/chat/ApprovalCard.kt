package com.ryan406.xiaoyuan.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyDangerGhostButton
import com.ryan406.xiaoyuan.ui.components.XyIconBadge
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XyStatusTag
import com.ryan406.xiaoyuan.ui.components.XySuccessButton
import com.ryan406.xiaoyuan.ui.components.XyTagTone
import com.ryan406.xiaoyuan.ui.components.xySoftSurface
import com.ryan406.xiaoyuan.ui.components.xyStickerSurface
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle

/**
 * 电脑操控确认卡片（v2 焦点卡片）：柔黄头带 + 彩底盾牌徽章 + 依赖徽章 + 三色决策按钮。
 */
@Composable
fun ApprovalCard(
    approval: ApprovalUi,
    targetNode: String?,
    onApprove: () -> Unit,
    onLease: () -> Unit,
    onReject: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current

    val statusText: String
    val statusTone: XyTagTone
    when (approval.status) {
        ApprovalStatus.PENDING -> { statusText = "需要确认"; statusTone = XyTagTone.AMBER }
        ApprovalStatus.APPROVED -> { statusText = "已允许本次"; statusTone = XyTagTone.SUCCESS }
        ApprovalStatus.LEASE -> { statusText = "10 分钟免问已生效"; statusTone = XyTagTone.SUCCESS }
        ApprovalStatus.REJECTED -> { statusText = "已拒绝"; statusTone = XyTagTone.ERROR }
        ApprovalStatus.STOPPED -> { statusText = "已停止"; statusTone = XyTagTone.ERROR }
    }

    val style = LocalXiaoyuanStyle.current
    val cardShape = RoundedCornerShape(style.cardRadius)
    val headerBg = when (style.appearance) {
        AppAppearance.CLASSIC -> colors.yellowBand
        AppAppearance.ISLAND -> Color.Transparent
        AppAppearance.SWISS -> colors.surfaceAlt
    }
    val cardModifier = when (style.appearance) {
        AppAppearance.CLASSIC -> Modifier.xyStickerSurface(
            shape = cardShape,
            backgroundColor = colors.surface,
            borderColor = colors.inkBorder,
            shadowColor = colors.hardShadow,
            shadowOffset = 3.dp,
        )
        AppAppearance.ISLAND -> Modifier.xySoftSurface(
            shape = cardShape,
            backgroundColor = colors.surface,
            borderColor = colors.lineSoft,
            borderWidth = style.borderWidth,
            softElevation = 6.dp,
        )
        AppAppearance.SWISS -> Modifier.xySoftSurface(
            shape = cardShape,
            backgroundColor = colors.surface,
            borderColor = colors.inkBorder,
            borderWidth = style.borderWidth,
        )
    }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .then(cardModifier)
            .clip(cardShape),
    ) {
        // 头带
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(headerBg)
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            XyIconBadge(icon = XyIcons.ShieldAlert, tone = XyBadgeTone.YELLOW)
            XyStatusTag(text = statusText, tone = statusTone)
            Text(
                text = "电脑操控",
                color = colors.ink,
                fontSize = 14.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                modifier = Modifier.weight(1f),
            )
            if (!targetNode.isNullOrBlank()) {
                val badgeShape = RoundedCornerShape(style.tagRadius)
                Row(
                    modifier = Modifier
                        .background(colors.blue, badgeShape)
                        .border(style.borderWidth, colors.inkBorder, badgeShape)
                        .padding(horizontal = 7.dp, vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Icon(XyIcons.Laptop, contentDescription = null, tint = Color.White, modifier = Modifier.size(13.dp))
                    Text(targetNode, color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))

        Column(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val summaryShape = RoundedCornerShape(style.inputRadius)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(colors.surfaceAlt, summaryShape)
                    .border(style.borderWidth, colors.lineSoft, summaryShape)
                    .padding(horizontal = 10.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(XyIcons.Terminal, contentDescription = null, tint = colors.muted, modifier = Modifier.size(15.dp))
                val summary = listOfNotNull(approval.toolLabel, approval.summary)
                    .filter { it.isNotBlank() }
                    .joinToString(" · ")
                Text(
                    text = summary.ifBlank { "桌面操作" },
                    color = colors.ink,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            if (approval.status == ApprovalStatus.PENDING) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    XySuccessButton(text = "允许本次", onClick = onApprove, icon = XyIcons.Check)
                    XyPrimaryButton(text = "10 分钟免问", onClick = onLease, icon = XyIcons.Clock3)
                    XyDangerGhostButton(text = "拒绝", onClick = onReject, icon = XyIcons.X)
                }
            }
        }
    }
}
