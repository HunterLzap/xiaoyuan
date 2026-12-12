package com.ryan406.xiaoyuan.ui.insights

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyCard
import com.ryan406.xiaoyuan.ui.components.XyDottedTextButton
import com.ryan406.xiaoyuan.ui.components.XyIconBadge
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XySegmentedTabs
import com.ryan406.xiaoyuan.ui.components.XyStatusTag
import com.ryan406.xiaoyuan.ui.components.XyTagTone
import com.ryan406.xiaoyuan.ui.components.XyTopBar
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.util.firstObjects
import com.ryan406.xiaoyuan.ui.util.formatSessionTime
import com.ryan406.xiaoyuan.ui.util.pickBool
import com.ryan406.xiaoyuan.ui.util.pickInt
import com.ryan406.xiaoyuan.ui.util.pickLong
import com.ryan406.xiaoyuan.ui.util.pickString
import kotlinx.serialization.json.JsonObject

/** 记录与轨迹：对话历史 / 知识库 / 工具调用 / 异常。 */
@Composable
fun InsightsScreen(viewModel: InsightsViewModel, onBack: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        XyTopBar(title = "记录与轨迹", onBack = onBack, band = XyBand.SAND)
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            XySegmentedTabs(
                labels = listOf("对话历史", "知识库", "工具调用", "异常"),
                selectedIndex = state.tab,
                onSelect = viewModel::selectTab,
                icons = listOf(XyIcons.GitBranch, XyIcons.Search, XyIcons.Wrench, XyIcons.ShieldAlert),
            )
            state.error?.let { Text(it, color = colors.error, fontSize = 12.sp) }
            when (state.tab) {
                0 -> SessionsTab(state, viewModel)
                1 -> KbTab(state)
                2 -> ToolsTab(state)
                else -> ErrorsTab(state, viewModel)
            }
        }
    }
}

@Composable
private fun SessionsTab(state: InsightsUiState, viewModel: InsightsViewModel) {
    val colors = LocalXiaoyuanColors.current
    if (state.sessions.isEmpty()) {
        EmptyHint(if (state.loading) "加载中…" else "暂无记录")
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        state.sessions.forEach { obj ->
            val key = viewModel.sessionKey(obj)
            val expanded = key != null && key == state.expandedSessionId
            XyCard(modifier = Modifier.clickable { key?.let(viewModel::toggleSession) }) {
                val title = obj.pickString("title", "session_id", "id") ?: "对话"
                val time = formatSessionTime(obj.pickString("updated_at", "created_at", "started_at", "ts", "time"))
                val count = obj.pickInt("message_count", "turns", "messages")
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    XyIconBadge(icon = XyIcons.GitBranch, tone = XyBadgeTone.BLUE)
                    Column(modifier = Modifier.weight(1f)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = title,
                                color = colors.textPrimary,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f),
                            )
                            if (time != null) {
                                Text(text = time, color = colors.textMuted, fontSize = 11.5.sp)
                            }
                        }
                        if (count != null) {
                            Text(text = "$count 条消息", color = colors.textMuted, fontSize = 11.5.sp)
                        }
                    }
                }
                if (expanded) {
                    SessionTree(detail = state.sessionDetail)
                }
            }
        }
    }
}

@Composable
private fun SessionTree(detail: JsonObject?) {
    val colors = LocalXiaoyuanColors.current
    if (detail == null) {
        Text("加载中…", color = colors.textSubtle, fontSize = 12.sp)
        return
    }
    val steps = detail.firstObjects("steps", "events", "turns", "tool_calls", "messages")
    if (steps.isEmpty()) return
    Row(modifier = Modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
        Box(Modifier.width(2.dp).fillMaxHeight().background(colors.border))
        Column(
            modifier = Modifier.fillMaxWidth().padding(start = 10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            steps.forEachIndexed { index, step ->
                val label = step.pickString("tool_name", "tool", "model", "type", "role", "name") ?: "步骤"
                val usage = step["usage"] as? JsonObject
                val prompt = usage?.pickInt("prompt_tokens") ?: step.pickInt("prompt_tokens")
                val completion = usage?.pickInt("completion_tokens") ?: step.pickInt("completion_tokens")
                val elapsed = step.pickLong("elapsed_ms", "duration_ms", "ms", "latency_ms")
                val status = step.pickString("status", "outcome")
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text("${index + 1}.", color = colors.textMuted, fontSize = 12.sp)
                    Text(
                        text = label,
                        color = colors.textPrimary,
                        fontSize = 11.5.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier
                            .clip(RoundedCornerShape(4.dp))
                            .background(colors.surfaceAlt)
                            .padding(horizontal = 5.dp, vertical = 1.dp),
                    )
                    Spacer(Modifier.weight(1f))
                    Text(
                        text = when {
                            prompt != null || completion != null -> "${prompt ?: 0} / ${completion ?: 0} tokens"
                            elapsed != null -> "$elapsed ms"
                            !status.isNullOrBlank() -> status
                            else -> ""
                        },
                        color = colors.textSubtle,
                        fontSize = 11.5.sp,
                    )
                }
            }
        }
    }
}

@Composable
private fun KbTab(state: InsightsUiState) {
    if (state.kb.isEmpty()) {
        EmptyHint(if (state.loading) "加载中…" else "暂无记录")
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        state.kb.forEach { obj ->
            val title = obj.pickString("query", "question", "text", "title") ?: "检索记录"
            val sub = obj.pickString("answer_type", "source") ?: formatSessionTime(obj.pickString("created_at", "ts", "time"))
            val hit = obj.pickBool("hit")
            SimpleItemCard(
                title = title,
                subtitle = sub,
                tagText = hit?.let { if (it) "命中" else "未命中" },
                tagTone = if (hit == true) XyTagTone.SUCCESS else XyTagTone.NEUTRAL,
                icon = XyIcons.Search,
                badgeTone = XyBadgeTone.BLUE,
            )
        }
    }
}

@Composable
private fun ToolsTab(state: InsightsUiState) {
    if (state.tools.isEmpty()) {
        EmptyHint(if (state.loading) "加载中…" else "暂无记录")
        return
    }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        state.tools.forEach { obj ->
            val title = obj.pickString("tool_name", "tool", "name") ?: "工具调用"
            val elapsed = obj.pickLong("elapsed_ms", "duration_ms", "ms", "latency_ms")
            SimpleItemCard(
                title = title,
                subtitle = elapsed?.let { "$it ms" } ?: formatSessionTime(obj.pickString("created_at", "ts", "time")),
                tagText = obj.pickString("status", "outcome"),
                tagTone = tagToneOf(obj.pickString("status", "outcome")),
                icon = XyIcons.Wrench,
                badgeTone = XyBadgeTone.GREEN,
            )
        }
    }
}

@Composable
private fun ErrorsTab(state: InsightsUiState, viewModel: InsightsViewModel) {
    val colors = LocalXiaoyuanColors.current
    XyCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("系统异常", color = colors.textPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
            XyDottedTextButton(text = "清空", onClick = { viewModel.clearErrors() })
        }
        if (state.errors.isEmpty()) {
            Text(if (state.loading) "加载中…" else "暂无记录", color = colors.textMuted, fontSize = 12.sp)
        } else {
            state.errors.forEach { obj ->
                val title = obj.pickString("code", "error_code", "source", "name") ?: "异常"
                val sub = obj.pickString("message", "detail") ?: formatSessionTime(obj.pickString("created_at", "ts", "time"))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    XyIconBadge(icon = XyIcons.ShieldAlert, tone = XyBadgeTone.RED)
                    Column(modifier = Modifier.weight(1f)) {
                        Text(title, color = colors.textPrimary, fontSize = 13.sp, fontFamily = FontFamily.Monospace, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (!sub.isNullOrBlank()) {
                            Text(sub, color = colors.textMuted, fontSize = 11.5.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    val sourceTag = errorSourceLabel(obj.pickString("source", "status"))
                    XyStatusTag(text = sourceTag, tone = XyTagTone.ERROR)
                }
            }
        }
    }
}

@Composable
private fun SimpleItemCard(
    title: String,
    subtitle: String?,
    tagText: String?,
    tagTone: XyTagTone,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    badgeTone: XyBadgeTone,
) {
    val colors = LocalXiaoyuanColors.current
    XyCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            XyIconBadge(icon = icon, tone = badgeTone)
            Column(modifier = Modifier.weight(1f)) {
                Text(title, color = colors.textPrimary, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (!subtitle.isNullOrBlank()) {
                    Text(subtitle, color = colors.textMuted, fontSize = 11.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            if (!tagText.isNullOrBlank()) {
                XyStatusTag(text = tagText, tone = tagTone)
            }
        }
    }
}

@Composable
private fun EmptyHint(text: String) {
    val colors = LocalXiaoyuanColors.current
    Text(text = text, color = colors.textSubtle, fontSize = 12.5.sp, modifier = Modifier.padding(top = 8.dp))
}

private fun errorSourceLabel(raw: String?): String = when (raw?.lowercase()) {
    "desktop" -> "操控"
    "device" -> "设备"
    "tool" -> "工具"
    "model" -> "模型"
    "system" -> "系统"
    "blocked", "denied" -> "已拦截"
    else -> raw?.takeIf { it.isNotBlank() } ?: "异常"
}

private fun tagToneOf(status: String?): XyTagTone = when (status?.lowercase()) {
    "success", "ok", "done", "成功", "完成" -> XyTagTone.SUCCESS
    "error", "failed", "失败" -> XyTagTone.ERROR
    "pending", "blocked", "待确认" -> XyTagTone.AMBER
    else -> XyTagTone.NEUTRAL
}
