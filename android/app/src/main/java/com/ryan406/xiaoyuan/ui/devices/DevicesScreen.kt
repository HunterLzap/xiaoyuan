package com.ryan406.xiaoyuan.ui.devices

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.data.model.DesktopNode
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyDottedTextButton
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XySectionCard
import com.ryan406.xiaoyuan.ui.components.XySegmentedTabs
import com.ryan406.xiaoyuan.ui.components.XyStatusTag
import com.ryan406.xiaoyuan.ui.components.XyTagTone
import com.ryan406.xiaoyuan.ui.components.XyTopBar
import com.ryan406.xiaoyuan.ui.components.XyFeedbackDialog
import com.ryan406.xiaoyuan.ui.components.xyAccentSurface
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanStyle
import com.ryan406.xiaoyuan.ui.util.pickInt
import kotlin.math.roundToInt

/** 设备页（v2）：电脑 / 硬件 两页签，柔彩头带 + 彩底徽章卡片。 */
@Composable
fun DevicesScreen(viewModel: DevicesViewModel, onBack: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()
    val feedbackMessage = state.error ?: state.message
    val feedbackIsError = state.error != null

    Column(modifier = Modifier.fillMaxSize().background(colors.paper)) {
        XyTopBar(title = "设备", onBack = onBack, band = XyBand.BLUE)
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            XySegmentedTabs(
                labels = listOf("电脑", "硬件"),
                selectedIndex = state.tab,
                onSelect = viewModel::selectTab,
                icons = listOf(XyIcons.Laptop, XyIcons.Cpu),
            )

            if (state.tab == 0) {
                DesktopTab(state)
            } else {
                HardwareTab(state, viewModel)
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
private fun DesktopTab(state: DevicesUiState) {
    val colors = LocalXiaoyuanColors.current
    if (state.nodes.isEmpty()) {
        Text(if (state.loading) "加载中…" else "暂无电脑", color = colors.muted, fontSize = 12.5.sp)
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        state.nodes.forEach { node ->
            XySectionCard(
                title = node.name ?: "电脑",
                icon = XyIcons.Laptop,
                tone = if (node.online) XyBadgeTone.BLUE else XyBadgeTone.NEUTRAL,
                trailing = {
                    XyStatusTag(
                        text = if (node.online) "在线" else "离线",
                        tone = if (node.online) XyTagTone.SUCCESS else XyTagTone.NEUTRAL,
                    )
                },
            ) {
                Text(text = subtitleOf(node), color = colors.muted, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
            }
        }
    }
}

@Composable
private fun HardwareTab(state: DevicesUiState, viewModel: DevicesViewModel) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        XySectionCard(
            title = "AtomS3R",
            icon = XyIcons.Cpu,
            tone = XyBadgeTone.GREEN,
            band = XyBand.MINT,
            trailing = {
                XyStatusTag(text = "固件版本 ${state.firmware ?: "—"}", tone = XyTagTone.NEUTRAL)
                Spacer(Modifier.width(6.dp))
                XyStatusTag(
                    text = if (state.device?.connected == true) "在线" else "未连接",
                    tone = if (state.device?.connected == true) XyTagTone.SUCCESS else XyTagTone.NEUTRAL,
                )
            },
        ) {
            // 迷你设备行
            val badgeShape = RoundedCornerShape(style.buttonRadius)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(colors.surfaceAlt, RoundedCornerShape(style.inputRadius))
                    .border(style.borderWidth, colors.lineSoft, RoundedCornerShape(style.inputRadius))
                    .padding(10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(42.dp)
                        .xyAccentSurface(
                            style = style,
                            shape = badgeShape,
                            backgroundColor = colors.yellow,
                            borderColor = colors.inkBorder,
                            shadowColor = colors.hardShadow,
                        ),
                    contentAlignment = Alignment.Center,
                ) {
                    Row(
                        modifier = Modifier
                            .size(width = 24.dp, height = 24.dp)
                            .background(colors.ink, RoundedCornerShape(5.dp)),
                        horizontalArrangement = Arrangement.spacedBy(3.dp, Alignment.CenterHorizontally),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(Modifier.size(width = 3.5.dp, height = 5.dp).background(colors.yellow, RoundedCornerShape(999.dp)))
                        Box(Modifier.size(width = 3.5.dp, height = 5.dp).background(colors.yellow, RoundedCornerShape(999.dp)))
                    }
                }
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text("AtomS3R 桌面终端", color = colors.ink, fontSize = 13.5.sp, fontWeight = FontWeight.Bold)
                    Text("固件版本 ${state.firmware ?: "—"}", color = colors.muted, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                }
            }

            XySliderRow(
                label = "音量",
                icon = XyIcons.Volume2,
                valueText = "${state.volume}%",
                value = state.volume.toFloat(),
                valueRange = 0f..100f,
                steps = 99,
                onValueChange = { viewModel.setVolume(it.roundToInt()) },
            )
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                XyPrimaryButton("应用", viewModel::applyVolume)
            }
        }

        XySectionCard(
            title = "声音调节",
            icon = XyIcons.Volume2,
            tone = XyBadgeTone.YELLOW,
            band = XyBand.YELLOW,
            trailing = { XyDottedTextButton(text = "恢复默认", onClick = { viewModel.resetTuning() }) },
        ) {
            XySliderRow(
                label = "语速",
                icon = XyIcons.Gauge,
                valueText = "%.2f".format(state.rate) + "x",
                value = state.rate.toFloat(),
                valueRange = 0.5f..2.0f,
                steps = 29,
                onValueChange = { viewModel.setRate((it * 100).roundToInt() / 100.0) },
            )
            XySliderRow(
                label = "音调",
                icon = XyIcons.AudioWaveform,
                valueText = if (state.pitch > 0) "+${state.pitch.roundToInt()}" else "${state.pitch.roundToInt()}",
                value = state.pitch.toFloat(),
                valueRange = -8f..8f,
                steps = 15,
                onValueChange = { viewModel.setPitch(it.toDouble()) },
            )
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                XyPrimaryButton("保存", viewModel::saveTuning)
            }
        }

        XySectionCard(title = "屏幕设置", icon = XyIcons.Sun, tone = XyBadgeTone.BLUE, band = XyBand.BLUE) {
            XySliderRow(
                label = "屏幕亮度",
                icon = XyIcons.Sun,
                valueText = "${state.brightness}%",
                value = state.brightness.toFloat(),
                valueRange = 10f..100f,
                steps = 89,
                onValueChange = { viewModel.setBrightness(it.roundToInt()) },
            )
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Text("屏幕主题", color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                Box(Modifier.width(150.dp)) {
                    XySegmentedTabs(
                        labels = listOf("深色", "浅色"),
                        selectedIndex = if (state.theme == "light") 1 else 0,
                        onSelect = { index -> viewModel.setThemeChoice(if (index == 1) "light" else "dark") },
                    )
                }
            }
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                XyPrimaryButton("应用到设备", viewModel::applyScreen)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun XySliderRow(
    label: String,
    icon: ImageVector,
    valueText: String,
    value: Float,
    valueRange: ClosedFloatingPointRange<Float>,
    steps: Int,
    onValueChange: (Float) -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, contentDescription = null, tint = colors.muted, modifier = Modifier.size(14.dp))
            Spacer(Modifier.width(6.dp))
            Text(label, color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
            Box(
                modifier = Modifier
                    .background(colors.yellowTint, RoundedCornerShape(6.dp))
                    .border(1.5.dp, colors.lineSoft, RoundedCornerShape(6.dp))
                    .padding(horizontal = 8.dp, vertical = 2.dp),
            ) {
                Text(valueText, color = colors.ink, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, fontFamily = FontFamily.Monospace)
            }
        }
        Slider(
            value = value,
            onValueChange = onValueChange,
            modifier = Modifier.fillMaxWidth().height(30.dp),
            valueRange = valueRange,
            steps = steps,
            thumb = { XySliderThumb(colors, style) },
            track = { sliderState -> XySliderTrack(sliderState, colors) },
        )
    }
}

@Composable
private fun XySliderThumb(colors: XiaoyuanColors, style: XiaoyuanStyle) {
    val radius = if (style.tagRadius > 7.dp) 7.dp else style.tagRadius
    val shape = RoundedCornerShape(radius)
    Box(
        modifier = Modifier
            .size(21.dp)
            .then(
                if (style.useHardShadow) {
                    Modifier.drawBehind {
                        drawRoundRect(
                            color = colors.hardShadow,
                            topLeft = Offset(2.dp.toPx(), 2.dp.toPx()),
                            size = Size(size.width, size.height),
                            cornerRadius = CornerRadius(radius.toPx(), radius.toPx()),
                        )
                    }
                } else {
                    Modifier
                },
            )
            .background(colors.surface, shape)
            .border(style.borderWidth, colors.inkBorder, shape),
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun XySliderTrack(sliderState: SliderState, colors: XiaoyuanColors) {
    Canvas(modifier = Modifier.fillMaxWidth().height(11.dp)) {
        val start = sliderState.valueRange.start
        val end = sliderState.valueRange.endInclusive
        val span = end - start
        val fraction = if (span == 0f) 0f else ((sliderState.value - start) / span).coerceIn(0f, 1f)
        val h = size.height
        val radius = CornerRadius(h / 2f, h / 2f)
        drawRoundRect(color = colors.track, size = Size(size.width, h), cornerRadius = radius)
        if (fraction > 0f) {
            drawRoundRect(
                color = colors.yellow,
                size = Size(size.width * fraction, h),
                cornerRadius = radius,
            )
        }
        drawRoundRect(
            color = colors.inkBorder,
            size = Size(size.width, h),
            cornerRadius = radius,
            style = Stroke(width = 1.5.dp.toPx()),
        )
    }
}

private fun subtitleOf(node: DesktopNode): String {
    val os = node.os ?: "—"
    val screen = node.screen
    val resolution = if (screen != null) {
        val w = screen.pickInt("width", "w")
        val h = screen.pickInt("height", "h")
        if (w != null && h != null) "$w × $h" else null
    } else {
        null
    }
    return if (resolution != null) "$os · $resolution" else os
}
