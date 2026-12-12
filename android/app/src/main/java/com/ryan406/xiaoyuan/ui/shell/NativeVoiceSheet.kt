package com.ryan406.xiaoyuan.ui.shell

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.chat.PttHoldButton
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.voice.VoiceEvent
import com.ryan406.xiaoyuan.voice.VoiceTurnClient

/**
 * 原生底部语音面板：承载 16kHz 采集 + 24kHz 流式播报 + 锁屏前台保活。
 *
 * 回合完成或关闭时通知外部刷新 WebView 会话，保证网页界面实时同步对话内容。
 */
@Composable
fun NativeVoiceSheet(
    voice: VoiceTurnClient,
    initialSessionId: String?,
    isPlaying: Boolean,
    onSessionUpdated: (String?) -> Unit,
    onOpenSettings: () -> Unit,
    onDismiss: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val context = LocalContext.current
    val amplitude by voice.amplitude.collectAsState()
    val isRecording by voice.isRecording.collectAsState()

    var activeSessionId by remember(initialSessionId) { mutableStateOf(initialSessionId) }
    var stageLabel by remember { mutableStateOf("按住下方按钮开始说话") }
    var userTranscript by remember { mutableStateOf("") }
    var assistantReply by remember { mutableStateOf("") }
    var toolHint by remember { mutableStateOf<String?>(null) }
    var errorText by remember { mutableStateOf<String?>(null) }
    var hasTurnActivity by remember { mutableStateOf(false) }

    var hasRecordPermission by remember {
        mutableStateOf(
            context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
        )
    }
    val recordLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        hasRecordPermission = granted
        if (!granted) errorText = "需要麦克风权限才能使用语音对话"
    }
    val notificationLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { }

    fun ensureNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    LaunchedEffect(voice) {
        voice.events.collect { event ->
            when (event) {
                is VoiceEvent.Ready -> {
                    event.sessionId?.takeIf { it.isNotBlank() }?.let { activeSessionId = it }
                    stageLabel = "正在聆听…"
                    errorText = null
                }
                is VoiceEvent.UserText -> {
                    if (event.text.isNotBlank()) {
                        userTranscript = event.text
                        assistantReply = ""
                        toolHint = null
                        hasTurnActivity = true
                        stageLabel = "正在思考…"
                    }
                }
                is VoiceEvent.Thinking -> {
                    stageLabel = "正在思考…"
                }
                is VoiceEvent.Activity -> {
                    stageLabel = when (event.state) {
                        "searching" -> "正在检索…"
                        "error" -> "处理出现异常"
                        else -> "正在处理…"
                    }
                }
                is VoiceEvent.Tool -> {
                    val name = event.data.toolName ?: "执行工具"
                    val detail = event.data.summary ?: event.data.detail
                    toolHint = if (!detail.isNullOrBlank()) "$name · $detail" else name
                    stageLabel = "正在执行步骤…"
                    hasTurnActivity = true
                }
                is VoiceEvent.Text -> {
                    assistantReply = mergeVoiceText(assistantReply, event.text)
                    stageLabel = "小圆回复中…"
                    hasTurnActivity = true
                }
                is VoiceEvent.Notice -> {
                    if (event.text.isNotBlank()) {
                        if (assistantReply.isBlank()) assistantReply = event.text
                        stageLabel = event.text
                    }
                }
                is VoiceEvent.Done -> {
                    event.sessionId?.takeIf { it.isNotBlank() }?.let { activeSessionId = it }
                    stageLabel = "回复完成"
                    toolHint = null
                    hasTurnActivity = true
                    onSessionUpdated(activeSessionId)
                }
                is VoiceEvent.RotateSession -> {
                    event.sessionId?.takeIf { it.isNotBlank() }?.let { activeSessionId = it }
                }
                is VoiceEvent.Interrupt -> {
                    stageLabel = "已打断"
                    toolHint = null
                }
                is VoiceEvent.Idle, is VoiceEvent.UpstreamClosed -> {
                    stageLabel = "按住下方按钮继续说话"
                    toolHint = null
                }
                is VoiceEvent.Error -> {
                    errorText = event.message
                    stageLabel = "语音连接异常"
                    toolHint = null
                }
            }
        }
    }

    fun closeSheet() {
        if (isRecording) voice.cancelPushToTalk()
        if (hasTurnActivity) onSessionUpdated(activeSessionId)
        onDismiss()
    }

    BackHandler(enabled = true) {
        closeSheet()
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.42f))
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = { closeSheet() },
            ),
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .background(colors.surface)
                .border(1.dp, colors.lineSoft, RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .pointerInput(Unit) { detectTapGestures { } }
                .navigationBarsPadding()
                .padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Box(
                modifier = Modifier
                    .width(36.dp)
                    .height(4.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(colors.lineSoft)
                    .align(Alignment.CenterHorizontally),
            )

            // 顶栏：品牌头像 + 状态 + 设置/关闭
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    imageVector = XyIcons.XiaoyuanBrand,
                    contentDescription = "小圆",
                    tint = colors.ink,
                    modifier = Modifier.size(26.dp),
                )
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "原生语音对话",
                        color = colors.ink,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = if (isPlaying) "语音播放中" else stageLabel,
                        color = colors.textMuted,
                        fontSize = 12.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .background(colors.surfaceAlt)
                        .clickable(onClick = onOpenSettings),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = XyIcons.Settings,
                        contentDescription = "服务器与版本",
                        tint = colors.ink,
                        modifier = Modifier.size(17.dp),
                    )
                }
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .background(colors.surfaceAlt)
                        .clickable(onClick = { closeSheet() }),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = XyIcons.X,
                        contentDescription = "关闭",
                        tint = colors.ink,
                        modifier = Modifier.size(17.dp),
                    )
                }
            }

            // 对话内容展示区（最大高度受控，支持滚动）
            if (userTranscript.isNotBlank() || assistantReply.isNotBlank() || !toolHint.isNullOrBlank() || !errorText.isNullOrBlank()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 220.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(colors.surfaceAlt)
                        .border(1.dp, colors.lineSoft, RoundedCornerShape(12.dp))
                        .verticalScroll(rememberScrollState())
                        .padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (userTranscript.isNotBlank()) {
                        Text(
                            text = "我：$userTranscript",
                            color = colors.textMuted,
                            fontSize = 13.sp,
                            lineHeight = 19.sp,
                        )
                    }
                    toolHint?.let { hint ->
                        Text(
                            text = hint,
                            color = colors.blue,
                            fontSize = 12.sp,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    if (assistantReply.isNotBlank()) {
                        Text(
                            text = assistantReply,
                            color = colors.textPrimary,
                            fontSize = 14.sp,
                            lineHeight = 21.sp,
                        )
                    }
                    errorText?.let { err ->
                        Text(
                            text = err,
                            color = colors.error,
                            fontSize = 12.5.sp,
                            lineHeight = 18.sp,
                        )
                    }
                }
            }

            // 底部控制行：按住说话 + 播报时显式打断按钮
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                PttHoldButton(
                    amplitude = amplitude,
                    hasPermission = hasRecordPermission,
                    onPermissionNeeded = {
                        ensureNotificationPermission()
                        recordLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    },
                    onStart = {
                        ensureNotificationPermission()
                        errorText = null
                        stageLabel = "正在聆听…"
                        voice.startPushToTalk(activeSessionId)
                    },
                    onFinish = {
                        stageLabel = "正在识别…"
                        voice.finishPushToTalk()
                    },
                    onCancel = {
                        stageLabel = "已取消"
                        voice.cancelPushToTalk()
                    },
                    modifier = Modifier.weight(1f),
                )
                if (isPlaying) {
                    Box(
                        modifier = Modifier
                            .height(48.dp)
                            .clip(RoundedCornerShape(24.dp))
                            .background(colors.errorBg)
                            .border(1.dp, colors.error, RoundedCornerShape(24.dp))
                            .clickable {
                                voice.interruptAndStop()
                                stageLabel = "已停止播放"
                            }
                            .padding(horizontal = 14.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = "停止",
                            color = colors.error,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                }
            }
            Spacer(Modifier.height(2.dp))
        }
    }
}

private fun mergeVoiceText(current: String, incoming: String): String = when {
    incoming.isEmpty() -> current
    current.isEmpty() -> incoming
    incoming.startsWith(current) -> incoming
    current.endsWith(incoming) -> current
    else -> current + incoming
}
