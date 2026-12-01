package com.ryan406.xiaoyuan.ui.settings

import android.content.Context
import android.media.MediaPlayer
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.ThemeMode
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyCard
import com.ryan406.xiaoyuan.ui.components.XyDottedTextButton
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
import kotlinx.coroutines.delay
import java.io.File

/** 设置页：模型 / 人设与声音 / 能力与联网 / 连接与外观。 */
@Composable
fun SettingsScreen(viewModel: SettingsViewModel, onBack: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()
    val context = LocalContext.current
    val settings = state.settings

    LaunchedEffect(state.message) {
        if (state.message != null) {
            delay(2500)
            viewModel.consumeMessage()
        }
    }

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
            state.message?.let { Text(it, color = colors.success, fontSize = 12.sp) }
            state.error?.let { Text(it, color = colors.error, fontSize = 12.sp) }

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
                    XyStatusTag("主线", XyTagTone.SUCCESS)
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
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("高级设置", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XyDottedTextButton(
                        text = if (state.advancedOpen) "收起" else "展开",
                        onClick = { viewModel.toggleAdvanced() },
                    )
                }
                if (state.advancedOpen) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("人声灵敏度阈值", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                        Text("—", color = colors.textMuted, fontSize = 12.5.sp)
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("按需发工具", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                        XySwitch(state.onDemandTools, viewModel::setOnDemandTools)
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("工具等待播报首响", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                        XySwitch(state.announceFirstResponse, viewModel::setAnnounceFirstResponse)
                    }
                }
            }

            // 人设与声音
            XySectionCard(title = "人设与声音", icon = XyIcons.AudioWaveform, tone = XyBadgeTone.YELLOW) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(viewModel.currentVoiceName(), color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    XySecondaryButton("试听", {
                        viewModel.previewVoice { bytes -> playWav(context, bytes) }
                    })
                }
            }

            // 能力与联网
            XySectionCard(title = "能力与联网", icon = XyIcons.Link2, tone = XyBadgeTone.GREEN) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("联网搜索", color = colors.textPrimary, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        XySecondaryButton("测试", viewModel::testWebSearch)
                        XySwitch(settings?.webSearchEnabled ?: false, viewModel::setWebSearch)
                    }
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

private fun playWav(context: Context, bytes: ByteArray) {
    runCatching {
        val file = File(context.cacheDir, "xiaoyuan_voice_preview.wav")
        file.writeBytes(bytes)
        MediaPlayer().apply {
            setDataSource(file.absolutePath)
            setOnCompletionListener { it.release() }
            setOnErrorListener { player, _, _ -> player.release(); true }
            prepare()
            start()
        }
    }
}
