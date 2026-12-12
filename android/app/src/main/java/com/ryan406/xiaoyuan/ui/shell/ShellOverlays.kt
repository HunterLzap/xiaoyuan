package com.ryan406.xiaoyuan.ui.shell

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import com.ryan406.xiaoyuan.BuildConfig
import com.ryan406.xiaoyuan.data.repository.AndroidReleaseInfo
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors

/** 主文档断网/5xx 兜底卡片（保留本地 Cookie，提供重试与服务器地址入口）。 */
@Composable
fun OfflineOverlayCard(
    serverUrl: String,
    errorMessage: String,
    onRetry: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val shape = RoundedCornerShape(16.dp)
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .systemBarsPadding()
            .padding(horizontal = 24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .widthIn(max = 380.dp)
                .clip(shape)
                .background(colors.surface)
                .border(1.dp, colors.lineSoft, shape)
                .padding(horizontal = 22.dp, vertical = 26.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(
                imageVector = XyIcons.XiaoyuanBrand,
                contentDescription = "小圆",
                tint = colors.ink,
                modifier = Modifier.size(44.dp),
            )
            Text(
                text = "暂时无法连接工作台",
                color = colors.ink,
                fontSize = 17.sp,
                fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center,
            )
            Text(
                text = errorMessage,
                color = colors.error,
                fontSize = 12.5.sp,
                textAlign = TextAlign.Center,
            )
            Text(
                text = serverUrl,
                color = colors.textMuted,
                fontSize = 12.sp,
                textAlign = TextAlign.Center,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Row(
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ShellButton(text = "重试", primary = true, onClick = onRetry)
                ShellButton(text = "服务器地址", primary = false, onClick = onOpenSettings)
            }
        }
    }
}

/** 极简服务器地址与版本检查弹窗。 */
@Composable
fun ServerSettingsDialog(
    currentServerUrl: String,
    checkingUpdate: Boolean,
    statusMessage: String?,
    onSaveServerUrl: (String) -> Unit,
    onCheckUpdate: () -> Unit,
    onDismiss: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    var urlInput by remember(currentServerUrl) { mutableStateOf(currentServerUrl) }
    val cardShape = RoundedCornerShape(16.dp)
    val inputShape = RoundedCornerShape(10.dp)

    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(cardShape)
                .background(colors.surface)
                .border(1.dp, colors.lineSoft, cardShape)
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text(
                text = "连接与版本",
                color = colors.ink,
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
            )
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("服务器地址", color = colors.textMuted, fontSize = 12.5.sp)
                BasicTextField(
                    value = urlInput,
                    onValueChange = { urlInput = it },
                    singleLine = true,
                    cursorBrush = SolidColor(colors.ink),
                    textStyle = TextStyle(color = colors.ink, fontSize = 13.5.sp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(inputShape)
                        .background(colors.surfaceAlt)
                        .border(1.dp, colors.inputBorder, inputShape)
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "当前版本 v${BuildConfig.VERSION_NAME}",
                    color = colors.textMuted,
                    fontSize = 12.5.sp,
                )
                ShellButton(
                    text = if (checkingUpdate) "检查中…" else "检查更新",
                    primary = false,
                    enabled = !checkingUpdate,
                    onClick = onCheckUpdate,
                )
            }
            if (!statusMessage.isNullOrBlank()) {
                Text(
                    text = statusMessage,
                    color = colors.textPrimary,
                    fontSize = 12.5.sp,
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            ) {
                ShellButton(text = "取消", primary = false, onClick = onDismiss)
                ShellButton(
                    text = "保存并重新加载",
                    primary = true,
                    onClick = { onSaveServerUrl(urlInput) },
                )
            }
        }
    }
}

/** 发现新版本确认弹窗。 */
@Composable
fun UpdateAvailableDialog(
    release: AndroidReleaseInfo,
    onDownload: () -> Unit,
    onDismiss: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val cardShape = RoundedCornerShape(16.dp)
    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(cardShape)
                .background(colors.surface)
                .border(1.dp, colors.lineSoft, cardShape)
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                text = "发现新版本 v${release.version}",
                color = colors.ink,
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
            )
            Text(
                text = release.notes.ifBlank { "点击下载安装包完成覆盖升级。" },
                color = colors.textMuted,
                fontSize = 13.5.sp,
                lineHeight = 20.sp,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            ) {
                ShellButton(text = "稍后", primary = false, onClick = onDismiss)
                ShellButton(text = "下载更新", primary = true, onClick = onDownload)
            }
        }
    }
}

@Composable
private fun ShellButton(
    text: String,
    primary: Boolean,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val shape = RoundedCornerShape(10.dp)
    val bg = when {
        primary && enabled -> colors.primary
        primary -> colors.primary.copy(alpha = 0.5f)
        else -> colors.surfaceAlt
    }
    val borderColor = if (primary) colors.inkBorder else colors.lineSoft
    val fg = if (primary) colors.onPrimary else colors.ink
    Box(
        modifier = Modifier
            .clip(shape)
            .background(bg)
            .border(1.dp, borderColor, shape)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = text,
            color = fg,
            fontSize = 13.sp,
            fontWeight = if (primary) FontWeight.Bold else FontWeight.SemiBold,
            maxLines = 1,
        )
    }
}
