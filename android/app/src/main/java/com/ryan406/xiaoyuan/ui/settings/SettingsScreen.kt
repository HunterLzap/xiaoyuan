package com.ryan406.xiaoyuan.ui.settings

import android.content.Context
import android.content.Intent
import android.media.MediaPlayer
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.core.config.ThemeMode
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyFeedbackDialog
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XySecondaryButton
import com.ryan406.xiaoyuan.ui.components.XySectionCard
import com.ryan406.xiaoyuan.ui.components.XySegmentedTabs
import com.ryan406.xiaoyuan.ui.components.XyStatusTag
import com.ryan406.xiaoyuan.ui.components.XySwitch
import com.ryan406.xiaoyuan.ui.components.XyTagTone
import com.ryan406.xiaoyuan.ui.components.XyTextField
import com.ryan406.xiaoyuan.ui.components.XyTopBar
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicReference

/** 设置页：模型 / 人设与声音 / 能力与联网 / 连接与外观。 */
@Composable
fun SettingsScreen(viewModel: SettingsViewModel, onBack: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val previewPlayerRef = remember { AtomicReference<MediaPlayer?>(null) }
    DisposableEffect(Unit) {
        onDispose {
            previewPlayerRef.getAndSet(null)?.let { mp ->
                runCatching { mp.stop() }
                runCatching { mp.release() }
            }
        }
    }
    val settings = state.settings
    val appVersion = remember(context) {
        runCatching {
            @Suppress("DEPRECATION")
            context.packageManager.getPackageInfo(context.packageName, 0).versionName
        }.getOrNull()?.takeIf { it.isNotBlank() } ?: "0.1.2"
    }

    val feedbackMessage = state.error ?: state.message
    val feedbackIsError = state.error != null

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        XyTopBar(title = "设置", onBack = onBack, band = XyBand.YELLOW)
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            // 模型
            XySectionCard(title = "模型", icon = XyIcons.Cpu, tone = XyBadgeTone.BLUE, band = XyBand.BLUE) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("日常对话与语音", color = colors.textPrimary, fontSize = 13.sp)
                        Text(
                            settings?.activeModel ?: settings?.model ?: settings?.rtModel ?: "—",
                            color = colors.textMuted,
                            fontSize = 11.5.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        XyStatusTag("主线", XyTagTone.SUCCESS)
                        XySecondaryButton("测试", viewModel::testTextModel)
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("电脑操控模型", color = colors.textPrimary, fontSize = 13.sp)
                        Text(
                            settings?.desktopPlannerModel ?: settings?.desktopVisionModel ?: "—",
                            color = colors.textMuted,
                            fontSize = 11.5.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    XySecondaryButton("测试", viewModel::testDesktopModel)
                }
            }

            // 人设与声音
            XySectionCard(title = "人设与声音", icon = XyIcons.AudioWaveform, tone = XyBadgeTone.YELLOW) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(viewModel.currentVoiceName(), color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XySecondaryButton("试听", {
                        viewModel.previewVoice { bytes ->
                            scope.launch { playWavAsync(context, bytes, previewPlayerRef) }
                        }
                    })
                }
            }

            // 能力与联网
            XySectionCard(title = "能力与联网", icon = XyIcons.Link2, tone = XyBadgeTone.GREEN) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("联网搜索", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XySwitch(settings?.webSearchEnabled ?: false, viewModel::setWebSearch)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("个人电脑操控", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XySwitch(settings?.desktopEnabled ?: false, viewModel::setDesktop)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("M5Stack 官方资料", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XySwitch(settings?.m5stackEnabled ?: true, viewModel::setM5stack)
                }
            }

            // 连接与外观
            XySectionCard(title = "连接与外观", icon = XyIcons.Palette, tone = XyBadgeTone.NEUTRAL) {
                Text("界面外观", color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                AppearancePickerRow(
                    selected = state.appearance,
                    onSelect = viewModel::setAppearance,
                )
                Text("服务器地址", color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                XyTextField(
                    value = state.serverUrl,
                    onValueChange = viewModel::setServerUrl,
                    placeholder = "https://",
                )
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) {
                        XySegmentedTabs(
                            labels = listOf("跟随系统", "深色", "浅色"),
                            selectedIndex = themeIndex(state.themeMode),
                            onSelect = { viewModel.setThemeMode(modeOfIndex(it)) },
                        )
                    }
                    Spacer(Modifier.width(8.dp))
                    XyPrimaryButton("测试连接", viewModel::saveAndTestConnection)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("应用版本", color = colors.textPrimary, fontSize = 13.sp)
                        Text("v$appVersion", color = colors.textMuted, fontSize = 11.5.sp)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        XySecondaryButton(
                            text = if (state.checkingUpdate) "检查中…" else "检查更新",
                            onClick = { viewModel.checkForUpdate(appVersion) },
                        )
                        XySecondaryButton(
                            text = "重验口令",
                            onClick = viewModel::logout,
                        )
                    }
                }
                val latest = state.latestRelease
                val downloadUrl = state.updateDownloadUrl
                if (latest != null && !downloadUrl.isNullOrBlank()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "发现新版本 v${latest.version}",
                                color = colors.textPrimary,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            if (latest.notes.isNotBlank()) {
                                Text(
                                    text = latest.notes,
                                    color = colors.textMuted,
                                    fontSize = 11.5.sp,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                        Spacer(Modifier.width(8.dp))
                        XyPrimaryButton(
                            text = "下载更新",
                            onClick = {
                                runCatching {
                                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(downloadUrl)))
                                }
                            },
                        )
                    }
                }
            }
        }
    }

    if (!feedbackMessage.isNullOrBlank()) {
        XyFeedbackDialog(
            title = if (feedbackIsError) "操作未完成" else "提示",
            message = feedbackMessage,
            isError = feedbackIsError,
            onDismiss = viewModel::consumeMessage,
        )
    }
}

@Composable
private fun AppearancePickerRow(
    selected: AppAppearance,
    onSelect: (AppAppearance) -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        AppAppearance.entries.forEach { option ->
            AppearanceCard(
                appearance = option,
                selected = option == selected,
                onClick = { onSelect(option) },
                modifier = Modifier.weight(1f),
            )
        }
    }
}

@Composable
private fun AppearanceCard(
    appearance: AppAppearance,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val cardRadius = when (style.appearance) {
        AppAppearance.CLASSIC -> 10.dp
        AppAppearance.ISLAND -> 14.dp
        AppAppearance.SWISS -> 2.dp
    }
    val shape = RoundedCornerShape(cardRadius)
    val borderColor = when {
        selected && style.appearance == AppAppearance.SWISS -> Color(0xFFFF4D00)
        selected -> colors.inkBorder
        else -> colors.lineSoft
    }
    val borderWidth = if (selected) 2.dp else style.borderWidth
    val cardBg = if (selected) colors.surface else colors.surfaceAlt

    val swatchBg: Color
    val swatchDot: Color
    val swatchCta: Color
    val swatchInk: Color
    val swatchBorder: Color
    val swatchRadius: androidx.compose.ui.unit.Dp
    val swatchCtaRadius: androidx.compose.ui.unit.Dp
    val dotShape = if (appearance == AppAppearance.SWISS) RoundedCornerShape(0.dp) else CircleShape
    when (appearance) {
        AppAppearance.CLASSIC -> {
            swatchBg = Color(0xFFF6F4EE)
            swatchDot = Color(0xFFFBEA5A)
            swatchCta = Color(0xFFFBEA5A)
            swatchInk = Color(0xFF1C1B18)
            swatchBorder = Color(0x1F000000)
            swatchRadius = 7.dp
            swatchCtaRadius = 5.dp
        }
        AppAppearance.ISLAND -> {
            swatchBg = Color(0xFFF4F4F6)
            swatchDot = Color(0xFF1D1D1F)
            swatchCta = Color(0xFF1D1D1F)
            swatchInk = Color(0xFF1D1D1F)
            swatchBorder = Color(0x14000000)
            swatchRadius = 8.dp
            swatchCtaRadius = 999.dp
        }
        AppAppearance.SWISS -> {
            swatchBg = Color(0xFFF7F7F5)
            swatchDot = Color(0xFFFF4D00)
            swatchCta = Color(0xFFFF4D00)
            swatchInk = Color(0xFF111111)
            swatchBorder = Color(0xFF111111)
            swatchRadius = 2.dp
            swatchCtaRadius = 2.dp
        }
    }

    Column(
        modifier = modifier
            .clip(shape)
            .background(cardBg, shape)
            .border(borderWidth, borderColor, shape)
            .clickable(onClick = onClick)
            .padding(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .height(42.dp)
                .clip(RoundedCornerShape(swatchRadius))
                .background(swatchBg, RoundedCornerShape(swatchRadius))
                .border(1.dp, swatchBorder, RoundedCornerShape(swatchRadius))
                .padding(6.dp),
            verticalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(7.dp)
                        .background(swatchDot, dotShape)
                        .then(
                            if (appearance == AppAppearance.CLASSIC) {
                                Modifier.border(1.dp, swatchInk, dotShape)
                            } else {
                                Modifier
                            },
                        ),
                )
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(5.dp)
                        .background(swatchInk.copy(alpha = 0.2f), RoundedCornerShape(3.dp)),
                )
            }
            Box(
                modifier = Modifier
                    .align(Alignment.End)
                    .fillMaxWidth(0.46f)
                    .height(10.dp)
                    .background(swatchCta, RoundedCornerShape(swatchCtaRadius))
                    .then(
                        if (appearance == AppAppearance.CLASSIC) {
                            Modifier.border(1.dp, swatchInk, RoundedCornerShape(swatchCtaRadius))
                        } else {
                            Modifier
                        },
                    ),
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = appearance.label,
                color = colors.ink,
                fontSize = 12.5.sp,
                fontWeight = if (selected) FontWeight.Bold else FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (selected) {
                Icon(
                    imageVector = XyIcons.Check,
                    contentDescription = null,
                    tint = if (style.appearance == AppAppearance.SWISS) Color(0xFFFF4D00) else colors.ink,
                    modifier = Modifier.size(14.dp),
                )
            }
        }
    }
}

private fun themeIndex(mode: ThemeMode): Int = when (mode) {
    ThemeMode.SYSTEM -> 0
    ThemeMode.DARK -> 1
    ThemeMode.LIGHT -> 2
}

private fun modeOfIndex(index: Int): ThemeMode = when (index) {
    1 -> ThemeMode.DARK
    2 -> ThemeMode.LIGHT
    else -> ThemeMode.SYSTEM
}

private suspend fun playWavAsync(
    context: Context,
    bytes: ByteArray,
    playerRef: AtomicReference<MediaPlayer?>,
) {
    val file = withContext(Dispatchers.IO) {
        runCatching {
            File.createTempFile("xiaoyuan_voice_preview_", ".wav", context.cacheDir).apply {
                writeBytes(bytes)
            }
        }.getOrNull()
    } ?: return

    val player = MediaPlayer()
    var started = false
    try {
        withContext(Dispatchers.IO) {
            player.setDataSource(file.absolutePath)
            player.prepare()
        }
        player.setOnCompletionListener { mp ->
            playerRef.compareAndSet(mp, null)
            runCatching { mp.release() }
            runCatching { file.delete() }
        }
        player.setOnErrorListener { mp, _, _ ->
            playerRef.compareAndSet(mp, null)
            runCatching { mp.release() }
            runCatching { file.delete() }
            true
        }
        playerRef.getAndSet(player)?.let { prev ->
            runCatching { prev.stop() }
            runCatching { prev.release() }
        }
        player.start()
        started = true
    } catch (_: Exception) {
        // 清理失败的 MediaPlayer 与临时文件，防止句柄泄漏
    } finally {
        if (!started) {
            playerRef.compareAndSet(player, null)
            runCatching { player.release() }
            runCatching { file.delete() }
        }
    }
}
