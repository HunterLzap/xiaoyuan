package com.ryan406.xiaoyuan.ui.chat

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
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
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.data.model.ApprovalDecisionRequest
import com.ryan406.xiaoyuan.data.model.DesktopNode
import com.ryan406.xiaoyuan.ui.components.XyAvatar
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyDottedTextButton
import com.ryan406.xiaoyuan.ui.components.XyIconBadge
import com.ryan406.xiaoyuan.ui.components.XyIconButton
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.xyAccentSurface
import com.ryan406.xiaoyuan.ui.components.xySoftSurface
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle

/**
 * 对话主屏：顶栏（抽屉/标题/在线电脑胶囊/新建）、消息流、浮动条与底部输入区。
 *
 * 主对话页不设底部 Tab 栏，保持全屏极简结构。
 */
@Composable
fun ChatScreen(
    viewModel: ChatViewModel,
    onOpenDrawer: () -> Unit,
    onNavigateDevices: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()
    val amplitude by viewModel.amplitude.collectAsState()
    val context = LocalContext.current

    var detailMessage by remember { mutableStateOf<ChatMessage?>(null) }
    var hasRecordPermission by remember {
        mutableStateOf(
            context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
        )
    }
    val recordPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted -> hasRecordPermission = granted }
    val notificationLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { }

    fun requestNotificationIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    val listState = rememberLazyListState()
    LaunchedEffect(state.messages.size) {
        if (state.messages.isNotEmpty()) {
            listState.animateScrollToItem(state.messages.lastIndex)
        }
    }

    Box(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        Column(modifier = Modifier.fillMaxSize()) {
            ChatTopBar(
                onlineNode = state.onlineNode,
                onOpenDrawer = onOpenDrawer,
                onNavigateDevices = onNavigateDevices,
                onNewChat = { viewModel.newChat() },
            )

            Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                if (state.messages.isEmpty()) {
                    val style = LocalXiaoyuanStyle.current
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            Icon(
                                imageVector = XyIcons.XiaoyuanBrand,
                                contentDescription = "小圆",
                                tint = colors.ink,
                                modifier = Modifier.size(76.dp),
                            )
                            Text(
                                text = "小圆",
                                color = colors.ink,
                                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                                fontSize = 20.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }
                } else {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
                        verticalArrangement = Arrangement.spacedBy(16.dp),
                    ) {
                        items(state.messages, key = { it.id }) { message ->
                            ChatMessageItem(
                                message = message,
                                targetNode = state.onlineNode?.name,
                                onShowDetail = { detailMessage = message },
                                onApprove = { viewModel.decideApproval(message.id, ApprovalDecisionRequest.APPROVE) },
                                onLease = { viewModel.decideApproval(message.id, ApprovalDecisionRequest.APPROVE_DESKTOP_LEASE) },
                                onReject = { viewModel.decideApproval(message.id, ApprovalDecisionRequest.DENY) },
                            )
                        }
                    }
                }
            }

            FloatingBars(
                state = state,
                onStop = { viewModel.cancelTask() },
                onInterrupt = { viewModel.interruptVoice() },
            )

            ChatComposer(
                amplitude = amplitude,
                isSending = state.isSending,
                hasRecordPermission = hasRecordPermission,
                onRequestRecordPermission = { recordPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO) },
                onRequestNotification = ::requestNotificationIfNeeded,
                onSend = { viewModel.sendText(it) },
                onStartPtt = { viewModel.startPushToTalk() },
                onFinishPtt = { viewModel.finishPushToTalk() },
                onCancelPtt = { viewModel.cancelPushToTalk() },
            )
        }

        detailMessage?.let { message ->
            val detail = message.detail
            if (detail != null) {
                MessageDetailSheet(detail = detail, onDismiss = { detailMessage = null })
            }
        }
    }
}

// ---------------- 顶栏 ----------------

@Composable
private fun ChatTopBar(
    onlineNode: DesktopNode?,
    onOpenDrawer: () -> Unit,
    onNavigateDevices: () -> Unit,
    onNewChat: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    Column(modifier = Modifier.fillMaxWidth().background(colors.yellowBand)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .height(56.dp)
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            XyIconButton(icon = XyIcons.Menu, contentDescription = "菜单", onClick = onOpenDrawer)
            Spacer(Modifier.width(9.dp))
            XyAvatar(online = onlineNode != null)
            Spacer(Modifier.width(8.dp))
            Text(
                text = "小圆",
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
            )
            if (onlineNode != null) {
                Spacer(Modifier.width(8.dp))
                NodePill(node = onlineNode, onClick = onNavigateDevices)
            }
            Spacer(Modifier.weight(1f))
            XyIconButton(icon = XyIcons.Plus, contentDescription = "新建对话", onClick = onNewChat)
        }
        if (style.showTopBarDivider) {
            Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))
        }
    }
}

@Composable
private fun NodePill(node: DesktopNode, onClick: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    Row(
        modifier = Modifier
            .widthIn(max = 150.dp)
            .clip(RoundedCornerShape(999.dp))
            .background(colors.surface)
            .border(1.5.dp, colors.lineSoft, RoundedCornerShape(999.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 9.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        PulseDot(color = colors.green)
        Spacer(Modifier.width(6.dp))
        Text(
            text = node.name ?: "电脑",
            color = colors.muted,
            fontSize = 11.sp,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun PulseDot(color: Color, size: Dp = 7.dp) {
    val transition = rememberInfiniteTransition(label = "pulse")
    val alpha by transition.animateFloat(
        initialValue = 1f,
        targetValue = 0.45f,
        animationSpec = infiniteRepeatable(tween(durationMillis = 1000), RepeatMode.Reverse),
        label = "alpha",
    )
    Box(
        Modifier
            .size(size)
            .clip(CircleShape)
            .background(color.copy(alpha = alpha)),
    )
}

// ---------------- 消息条目 ----------------

@Composable
private fun ChatMessageItem(
    message: ChatMessage,
    targetNode: String?,
    onShowDetail: () -> Unit,
    onApprove: () -> Unit,
    onLease: () -> Unit,
    onReject: () -> Unit,
) {
    when (message.role) {
        ChatRole.USER -> UserBubble(message.text)
        ChatRole.ASSISTANT -> AssistantBlock(
            message = message,
            targetNode = targetNode,
            onShowDetail = onShowDetail,
            onApprove = onApprove,
            onLease = onLease,
            onReject = onReject,
        )
    }
}

@Composable
private fun UserBubble(text: String) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val maxWidth = LocalConfiguration.current.screenWidthDp.dp * 0.82f
    val bubbleShape = RoundedCornerShape(style.cardRadius)
    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
        Box(
            modifier = Modifier
                .widthIn(max = maxWidth)
                .xyAccentSurface(
                    style = style,
                    shape = bubbleShape,
                    backgroundColor = colors.userBubble,
                    borderColor = colors.inkBorder,
                    shadowColor = colors.hardShadow,
                )
                .padding(horizontal = 14.dp, vertical = 10.dp),
        ) {
            Text(text = text, color = Color.White, fontSize = 14.sp, lineHeight = 21.sp)
        }
    }
}

@Composable
private fun AssistantBlock(
    message: ChatMessage,
    targetNode: String?,
    onShowDetail: () -> Unit,
    onApprove: () -> Unit,
    onLease: () -> Unit,
    onReject: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val cardShape = RoundedCornerShape(style.cardRadius)
    val headerBg = when (style.appearance) {
        AppAppearance.CLASSIC -> colors.mintBand
        AppAppearance.ISLAND -> Color.Transparent
        AppAppearance.SWISS -> colors.surfaceAlt
    }
    Column(modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .xySoftSurface(
                    shape = cardShape,
                    backgroundColor = colors.surface,
                    borderColor = colors.lineSoft,
                    borderWidth = style.borderWidth,
                    softElevation = if (style.useSoftElevation) 6.dp else 0.dp,
                )
                .clip(cardShape),
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(headerBg)
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                XyIconBadge(icon = XyIcons.Sparkles, tone = XyBadgeTone.GREEN)
                Text("小圆", color = colors.ink, fontSize = 13.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                if (message.detail != null && !message.streaming) {
                    XyDottedTextButton(text = "详情", onClick = onShowDetail)
                }
            }
            Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))
            Column(
                modifier = Modifier.fillMaxWidth().padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (message.toolSteps.isNotEmpty()) {
                    ToolCapsule(message.toolSteps)
                }
                if (message.text.isNotBlank()) {
                    RichText(message.text)
                } else if (message.streaming) {
                    Text("小圆正在回复…", color = colors.muted, fontSize = 13.sp)
                }
                message.error?.let { err ->
                    Text(text = err, color = colors.red, fontSize = 13.sp)
                }
                val detail = message.detail
                if (detail != null && !message.streaming) {
                    Text(
                        text = metaText(detail),
                        color = colors.muted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }
        message.approval?.let { approval ->
            ApprovalCard(
                approval = approval,
                targetNode = targetNode,
                onApprove = onApprove,
                onLease = onLease,
                onReject = onReject,
            )
        }
    }
}

private fun metaText(detail: MessageDetail): String {
    val parts = listOfNotNull(
        detail.waitMs?.let { "$it ms 首响" },
        detail.model?.takeIf { it.isNotBlank() },
    )
    return if (parts.isEmpty()) "已完成" else parts.joinToString(" · ")
}

// ---------------- 工具步骤胶囊 ----------------

@Composable
private fun ToolCapsule(steps: List<ToolStep>) {
    val colors = LocalXiaoyuanColors.current
    var expanded by remember { mutableStateOf(false) }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .xySoftSurface(RoundedCornerShape(10.dp), colors.surface, colors.lineSoft),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable { expanded = !expanded }
                .padding(horizontal = 11.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            XyIconBadge(icon = XyIcons.List, tone = XyBadgeTone.BLUE)
            Text(
                text = "已调用 ${steps.size} 个步骤",
                color = colors.ink,
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1f),
            )
            XyDottedTextButton(
                text = if (expanded) "收起" else "展开",
                onClick = { expanded = !expanded },
            )
        }
        if (expanded) {
            Box(Modifier.fillMaxWidth().height(1.dp).background(colors.border))
            Column(
                modifier = Modifier.fillMaxWidth().padding(11.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                steps.forEachIndexed { index, step ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("${index + 1}. ", color = colors.textMuted, fontSize = 12.sp)
                            Text(
                                text = step.label,
                                color = colors.textPrimary,
                                fontSize = 11.5.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(4.dp))
                                    .background(colors.surfaceAlt)
                                    .border(1.dp, colors.lineSoft, RoundedCornerShape(4.dp))
                                    .padding(horizontal = 5.dp, vertical = 1.dp),
                            )
                            if (!step.detail.isNullOrBlank()) {
                                Text(" ${step.detail}", color = colors.textMuted, fontSize = 12.sp, maxLines = 1)
                            }
                        }
                        Text(
                            text = step.elapsedMs?.let { "$it ms" } ?: stepStatus(step.status),
                            color = colors.textSubtle,
                            fontSize = 12.sp,
                        )
                    }
                }
            }
        }
    }
}

private fun stepStatus(status: String?): String = when (status) {
    "pending", "blocked" -> "待确认"
    "error", "failed" -> "失败"
    else -> "完成"
}

// ---------------- 富文本 + 代码块 ----------------

private sealed interface RichSegment {
    data class Plain(val text: String) : RichSegment
    data class Code(val code: String) : RichSegment
}

private fun parseRich(text: String): List<RichSegment> {
    if (!text.contains("```")) return listOf(RichSegment.Plain(text))
    val result = ArrayList<RichSegment>()
    text.split("```").forEachIndexed { index, part ->
        if (index % 2 == 0) {
            if (part.isNotBlank()) result.add(RichSegment.Plain(part.trim('\n')))
        } else {
            val lines = part.trim('\n').lines()
            val first = lines.firstOrNull()?.trim().orEmpty()
            val looksLanguage = first.isNotEmpty() && first.length <= 12 &&
                first.none { it.isWhitespace() } &&
                first.all { it.isLetterOrDigit() || it in "+#.-_" }
            val code = if (looksLanguage && lines.size > 1) lines.drop(1).joinToString("\n") else part.trim('\n')
            result.add(RichSegment.Code(code))
        }
    }
    return if (result.isEmpty()) listOf(RichSegment.Plain(text)) else result
}

@Composable
private fun RichText(text: String) {
    val colors = LocalXiaoyuanColors.current
    val segments = remember(text) { parseRich(text) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        segments.forEach { segment ->
            when (segment) {
                is RichSegment.Plain -> Text(
                    text = segment.text,
                    color = colors.textPrimary,
                    fontSize = 14.5.sp,
                    lineHeight = 23.sp,
                )
                is RichSegment.Code -> CodeBlock(segment.code)
            }
        }
    }
}

@Composable
private fun CodeBlock(code: String) {
    val colors = LocalXiaoyuanColors.current
    val clipboard = LocalClipboardManager.current
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(colors.surfaceAlt)
            .border(1.dp, colors.border, RoundedCornerShape(10.dp)),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(text = "代码", color = colors.textMuted, fontSize = 11.sp, modifier = Modifier.weight(1f))
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable { clipboard.setText(AnnotatedString(code)) }
                    .padding(horizontal = 6.dp, vertical = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(XyIcons.Copy, contentDescription = null, tint = colors.textMuted, modifier = Modifier.size(12.dp))
                Spacer(Modifier.width(4.dp))
                Text("复制", color = colors.textMuted, fontSize = 11.sp)
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(colors.border))
        Text(
            text = code,
            color = colors.textPrimary,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 10.dp, vertical = 9.dp),
        )
    }
}

// ---------------- 浮动条 ----------------

@Composable
private fun FloatingBars(state: ChatUiState, onStop: () -> Unit, onInterrupt: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val barShape = RoundedCornerShape(style.cardRadius)
    val btnShape = RoundedCornerShape(style.buttonRadius)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 14.dp)
            .padding(bottom = 8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (state.isTaskRunning) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .xySoftSurface(
                        shape = barShape,
                        backgroundColor = colors.errorBg,
                        borderColor = colors.error,
                        borderWidth = style.borderWidth,
                        softElevation = if (style.useSoftElevation) 4.dp else 0.dp,
                    )
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "正在执行任务…",
                    color = colors.error,
                    fontSize = 12.5.sp,
                    modifier = Modifier.weight(1f),
                )
                Box(
                    modifier = Modifier
                        .xyAccentSurface(
                            style = style,
                            shape = btnShape,
                            backgroundColor = colors.error,
                            borderColor = colors.hardBorder,
                            shadowColor = colors.hardShadow,
                        )
                        .clip(btnShape)
                        .clickable(onClick = onStop)
                        .padding(horizontal = 10.dp, vertical = 4.dp),
                ) {
                    Text("一键停止", color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
        if (state.isPlaying) {
            PlaybackBar(onInterrupt = onInterrupt)
        }
    }
}

@Composable
private fun PlaybackBar(onInterrupt: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val transition = rememberInfiniteTransition(label = "playback")
    val progress by transition.animateFloat(
        initialValue = 0.08f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(durationMillis = 1800), RepeatMode.Restart),
        label = "progress",
    )
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(colors.surface)
            .border(1.dp, colors.border, RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        PulseDot(color = colors.amberAccent)
        Text(text = "语音播放中", color = colors.textPrimary, fontSize = 12.sp)
        Box(
            modifier = Modifier
                .weight(1f)
                .height(3.dp)
                .clip(RoundedCornerShape(3.dp))
                .background(colors.border),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth(progress)
                    .height(3.dp)
                    .background(colors.amberAccent),
            )
        }
        Box(
            modifier = Modifier
                .clip(RoundedCornerShape(8.dp))
                .background(colors.errorBg)
                .clickable(onClick = onInterrupt)
                .padding(horizontal = 9.dp, vertical = 4.dp),
        ) {
            Text("打断", color = colors.error, fontSize = 11.5.sp)
        }
    }
}

// ---------------- 底部输入区 ----------------

@Composable
private fun ChatComposer(
    amplitude: Float,
    isSending: Boolean,
    hasRecordPermission: Boolean,
    onRequestRecordPermission: () -> Unit,
    onRequestNotification: () -> Unit,
    onSend: (String) -> Unit,
    onStartPtt: () -> Boolean,
    onFinishPtt: () -> Unit,
    onCancelPtt: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val composerShape = RoundedCornerShape(
        when (style.appearance) {
            AppAppearance.CLASSIC -> 10.dp
            AppAppearance.ISLAND -> 999.dp
            AppAppearance.SWISS -> 2.dp
        },
    )
    val micShape = RoundedCornerShape(style.buttonRadius)
    val kbShape = if (style.appearance == AppAppearance.SWISS) RoundedCornerShape(2.dp) else CircleShape
    var voiceMode by remember { mutableStateOf(false) }
    var input by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(colors.bg)
            .navigationBarsPadding()
            .imePadding()
            .padding(horizontal = 14.dp)
            .padding(top = 4.dp, bottom = 10.dp),
    ) {
        if (!voiceMode) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 44.dp)
                    .xySoftSurface(
                        shape = composerShape,
                        backgroundColor = colors.surface,
                        borderColor = colors.lineSoft,
                        borderWidth = style.borderWidth,
                        softElevation = if (style.useSoftElevation) 6.dp else 0.dp,
                    )
                    .padding(start = 14.dp, end = 7.dp, top = 5.dp, bottom = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                BasicTextField(
                    value = input,
                    onValueChange = { input = it },
                    modifier = Modifier.weight(1f),
                    textStyle = TextStyle(color = colors.textPrimary, fontSize = 14.sp),
                    cursorBrush = SolidColor(colors.primary),
                    maxLines = 4,
                    decorationBox = { innerTextField ->
                        Box {
                            if (input.isEmpty()) {
                                Text("给小圆发消息...", color = colors.textSubtle, fontSize = 14.sp)
                            }
                            innerTextField()
                        }
                    },
                )
                Box(
                    modifier = Modifier
                        .size(36.dp)
                        .xyAccentSurface(
                            style = style,
                            shape = micShape,
                            backgroundColor = colors.brandYellow,
                            borderColor = if (style.appearance == AppAppearance.SWISS) colors.brandYellow else colors.hardBorder,
                            shadowColor = colors.hardShadow,
                        )
                        .clip(micShape)
                        .clickable {
                            onRequestNotification()
                            if (!hasRecordPermission) onRequestRecordPermission()
                            voiceMode = true
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(XyIcons.Mic, contentDescription = "切换到按住说话", tint = colors.onPrimary, modifier = Modifier.size(18.dp))
                }
                SendButton(
                    enabled = !isSending && input.isNotBlank(),
                    onClick = {
                        val text = input.trim()
                        if (text.isNotEmpty() && !isSending) {
                            onSend(text)
                            input = ""
                        }
                    },
                )
            }
        } else {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                PttHoldButton(
                    amplitude = amplitude,
                    hasPermission = hasRecordPermission,
                    onPermissionNeeded = onRequestRecordPermission,
                    onStart = onStartPtt,
                    onFinish = onFinishPtt,
                    onCancel = onCancelPtt,
                    modifier = Modifier.weight(1f),
                )
                Box(
                    modifier = Modifier
                        .size(44.dp)
                        .xySoftSurface(
                            shape = kbShape,
                            backgroundColor = colors.surface,
                            borderColor = colors.lineSoft,
                            borderWidth = style.borderWidth,
                            softElevation = if (style.useSoftElevation) 4.dp else 0.dp,
                        )
                        .clip(kbShape)
                        .clickable { voiceMode = false },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = XyIcons.Keyboard,
                        contentDescription = "切回文字输入",
                        tint = colors.textPrimary,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun SendButton(enabled: Boolean, onClick: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val shape = if (style.appearance == AppAppearance.SWISS) RoundedCornerShape(2.dp) else CircleShape
    val bg = if (enabled) colors.brandYellow else colors.brandYellow.copy(alpha = 0.45f)
    Box(
        modifier = Modifier
            .size(34.dp)
            .xyAccentSurface(
                style = style,
                shape = shape,
                backgroundColor = bg,
                borderColor = if (style.appearance == AppAppearance.SWISS) bg else colors.hardBorder,
                shadowColor = colors.hardShadow,
            )
            .clip(shape)
            .clickable(enabled = enabled, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            imageVector = XyIcons.ArrowUp,
            contentDescription = "发送",
            tint = colors.onPrimary,
            modifier = Modifier.size(16.dp),
        )
    }
}
