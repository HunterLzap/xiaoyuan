package com.ryan406.xiaoyuan.ui.chat

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import kotlin.math.PI
import kotlin.math.sin

/**
 * 全宽「按住说话」按钮：
 * - 按住触发触感与暖琥珀金描边 + 实时音量波纹；
 * - 上滑超过 64dp 切换红色取消态并丢弃本次录音；
 * - 松手发送并播报。
 */
@Composable
fun PttHoldButton(
    amplitude: Float,
    hasPermission: Boolean,
    onPermissionNeeded: () -> Unit,
    onStart: () -> Boolean,
    onFinish: () -> Unit,
    onCancel: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    var pressed by remember { mutableStateOf(false) }
    var cancelling by remember { mutableStateOf(false) }
    val thresholdPx = with(LocalDensity.current) { 64.dp.toPx() }
    val haptic = LocalHapticFeedback.current

    DisposableEffect(Unit) {
        onDispose {
            if (pressed) {
                pressed = false
                cancelling = false
                onCancel()
            }
        }
    }

    val label = when {
        cancelling -> "松开取消发送"
        pressed -> "松开发送 · 上滑取消"
        else -> "按住说话"
    }
    val borderColor = when {
        cancelling -> colors.error
        pressed -> colors.amberAccent
        else -> colors.inputBorder
    }
    val background = when {
        cancelling -> colors.errorBg
        pressed -> colors.amberSoft
        else -> colors.surface
    }
    val textColor = if (cancelling) colors.error else colors.textPrimary

    Box(
        modifier = modifier
            .fillMaxWidth()
            .height(48.dp)
            .clip(RoundedCornerShape(24.dp))
            .background(background)
            .border(1.dp, borderColor, RoundedCornerShape(24.dp))
            .pointerInput(hasPermission) {
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    if (!hasPermission) {
                        onPermissionNeeded()
                        return@awaitEachGesture
                    }
                    if (!onStart()) {
                        return@awaitEachGesture
                    }
                    var completed = false
                    haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                    pressed = true
                    cancelling = false
                    val startY = down.position.y
                    try {
                        var releasedNaturally = false
                        while (true) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id } ?: break
                            if (change.pressed) {
                                val dy = startY - change.position.y
                                cancelling = dy > thresholdPx
                                change.consume()
                            } else {
                                change.consume()
                                releasedNaturally = true
                                break
                            }
                        }
                        val wasCancelling = cancelling
                        pressed = false
                        cancelling = false
                        completed = true
                        if (wasCancelling || !releasedNaturally) onCancel() else onFinish()
                    } finally {
                        if (!completed) {
                            pressed = false
                            cancelling = false
                            onCancel()
                        }
                    }
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (pressed) {
                WaveBars(
                    amplitude = amplitude,
                    active = !cancelling,
                    color = if (cancelling) colors.error else colors.amberAccent,
                )
            }
            Text(text = label, color = textColor, fontSize = 14.sp, fontWeight = FontWeight.Medium)
        }
    }
}

@Composable
private fun WaveBars(amplitude: Float, active: Boolean, color: Color) {
    val transition = rememberInfiniteTransition(label = "wave")
    val phase by transition.animateFloat(
        initialValue = 0f,
        targetValue = (2 * PI).toFloat(),
        animationSpec = infiniteRepeatable(tween(durationMillis = 700, easing = LinearEasing), RepeatMode.Restart),
        label = "phase",
    )
    val level = amplitude.coerceIn(0f, 1f)
    Row(
        modifier = Modifier.height(16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        for (i in 0 until 4) {
            val wave = if (active) 0.5f + 0.5f * sin(phase + i * 1.2f) else 0.35f
            val h = (4 + 11 * wave * (0.45f + 0.55f * level)).coerceIn(3f, 16f)
            Box(
                modifier = Modifier
                    .width(3.dp)
                    .height(h.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(color),
            )
        }
    }
}
