package com.ryan406.xiaoyuan.ui.drawer

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.data.model.SessionSummary
import com.ryan406.xiaoyuan.ui.components.XyAvatar
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyDangerGhostButton
import com.ryan406.xiaoyuan.ui.components.XyIconBadge
import com.ryan406.xiaoyuan.ui.components.XyIconButton
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XySecondaryButton
import com.ryan406.xiaoyuan.ui.components.XyTextField
import com.ryan406.xiaoyuan.ui.components.xyStickerSurface
import com.ryan406.xiaoyuan.ui.navigation.Routes
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle
import com.ryan406.xiaoyuan.ui.util.formatSessionTime

/**
 * 左侧会话抽屉（v2）：暖纸侧栏 + 黄带品牌头 + 圆脸头像 + 主黄「新对话」贴纸 + 彩底徽章会话项。
 */
@Composable
fun SessionDrawer(
    sessions: List<SessionSummary>,
    currentSessionId: String?,
    onNewChat: () -> Unit,
    onSelectSession: (String) -> Unit,
    onRenameSession: (String, String) -> Unit,
    onDeleteSession: (String) -> Unit,
    onNavigate: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    var renameTarget by remember { mutableStateOf<SessionSummary?>(null) }
    var deleteTarget by remember { mutableStateOf<SessionSummary?>(null) }

    Column(modifier = modifier.fillMaxSize().background(colors.sidebar)) {
        // 品牌头
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(colors.yellowBand)
                .padding(start = 16.dp, end = 14.dp, top = 18.dp, bottom = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(9.dp),
        ) {
            XyAvatar(online = true)
            Text(
                text = "小圆",
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f),
            )
        }
        if (style.showTopBarDivider) {
            Box(Modifier.fillMaxWidth().height(style.borderWidth).background(colors.lineSoft))
        }

        XyPrimaryButton(
            text = "新对话",
            onClick = onNewChat,
            modifier = Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 10.dp, bottom = 8.dp),
            icon = XyIcons.MessageSquarePlus,
        )

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 2.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            DrawerNavItem("记录", XyIcons.Activity) { onNavigate(Routes.INSIGHTS) }
            DrawerNavItem("知识库", XyIcons.BookOpen) { onNavigate(Routes.KNOWLEDGE) }
            DrawerNavItem("设备", XyIcons.MonitorSmartphone) { onNavigate(Routes.DEVICES) }
            DrawerNavItem("设置", XyIcons.Settings) { onNavigate(Routes.SETTINGS) }
        }

        Box(
            Modifier
                .fillMaxWidth()
                .padding(top = 8.dp)
                .height(1.dp)
                .background(colors.lineSoft),
        )
        Text(
            text = "最近对话",
            color = colors.muted,
            fontSize = 12.sp,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.padding(start = 14.dp, top = 10.dp, bottom = 6.dp),
        )

        Column(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(start = 10.dp, end = 10.dp, bottom = 12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            sessions.forEachIndexed { index, session ->
                val id = session.sessionId ?: return@forEachIndexed
                SessionRow(
                    session = session,
                    index = index,
                    active = id == currentSessionId,
                    onClick = { onSelectSession(id) },
                    onRename = { renameTarget = session },
                    onDelete = { deleteTarget = session },
                )
            }
        }
    }

    renameTarget?.let { target ->
        val sid = target.sessionId
        if (sid != null) {
            RenameDialog(
                initial = target.title.orEmpty(),
                onDismiss = { renameTarget = null },
                onConfirm = { title -> onRenameSession(sid, title); renameTarget = null },
            )
        }
    }
    deleteTarget?.let { target ->
        val sid = target.sessionId
        if (sid != null) {
            DeleteDialog(onDismiss = { deleteTarget = null }, onConfirm = { onDeleteSession(sid); deleteTarget = null })
        }
    }
}

private data class SessionVisual(val icon: androidx.compose.ui.graphics.vector.ImageVector, val tone: XyBadgeTone)

private fun visualFor(index: Int): SessionVisual = when (index % 4) {
    0 -> SessionVisual(XyIcons.Terminal, XyBadgeTone.YELLOW)
    1 -> SessionVisual(XyIcons.CloudSun, XyBadgeTone.BLUE)
    2 -> SessionVisual(XyIcons.FolderKanban, XyBadgeTone.GREEN)
    else -> SessionVisual(XyIcons.Cpu, XyBadgeTone.NEUTRAL)
}

@Composable
private fun SessionRow(
    session: SessionSummary,
    index: Int,
    active: Boolean,
    onClick: () -> Unit,
    onRename: () -> Unit,
    onDelete: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    var menuOpen by remember(session.sessionId) { mutableStateOf(false) }
    val title = session.title?.takeIf { it.isNotBlank() } ?: "新对话"
    val time = formatSessionTime(session.updatedAt)
    val visual = visualFor(index)
    val shape = RoundedCornerShape(8.dp)

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .then(
                if (active) {
                    Modifier.xyStickerSurface(
                        shape = shape,
                        backgroundColor = colors.yellowTint,
                        borderColor = colors.inkBorder,
                        shadowColor = colors.hardShadow,
                        shadowOffset = 2.dp,
                    )
                } else {
                    Modifier
                },
            )
            .clickable(onClick = onClick)
            .padding(start = 8.dp, end = 2.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(9.dp),
    ) {
        XyIconBadge(icon = visual.icon, tone = visual.tone)
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                color = colors.ink,
                fontSize = 13.sp,
                fontWeight = if (active) FontWeight.Bold else FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (time != null) {
                Text(text = time, color = colors.muted, fontSize = 11.sp, maxLines = 1)
            }
        }
        Box {
            XyIconButton(
                icon = XyIcons.MoreHorizontal,
                contentDescription = "更多",
                onClick = { menuOpen = true },
                tint = colors.muted,
                modifier = Modifier.size(28.dp),
            )
            DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                DropdownMenuItem(text = { Text("重命名", color = colors.ink, fontSize = 13.sp) }, onClick = { menuOpen = false; onRename() })
                DropdownMenuItem(text = { Text("删除", color = colors.red, fontSize = 13.sp) }, onClick = { menuOpen = false; onDelete() })
            }
        }
    }
}

@Composable
private fun DrawerNavItem(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, onClick: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val shape = RoundedCornerShape(8.dp)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 38.dp)
            .clip(shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = colors.muted,
            modifier = Modifier.size(18.dp),
        )
        Text(
            text = label,
            color = colors.ink,
            fontSize = 14.sp,
            fontWeight = FontWeight.Medium,
            maxLines = 1,
        )
    }
}

@Composable
private fun RenameDialog(initial: String, onDismiss: () -> Unit, onConfirm: (String) -> Unit) {
    val colors = LocalXiaoyuanColors.current
    var text by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = colors.surface,
        title = { Text("重命名对话", color = colors.ink, fontFamily = FontFamily.Serif, fontSize = 18.sp, fontWeight = FontWeight.Bold) },
        text = { XyTextField(value = text, onValueChange = { text = it }, placeholder = "输入对话名称") },
        confirmButton = { XyPrimaryButton("保存", { if (text.isNotBlank()) onConfirm(text) }) },
        dismissButton = { XySecondaryButton("取消", onDismiss) },
    )
}

@Composable
private fun DeleteDialog(onDismiss: () -> Unit, onConfirm: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = colors.surface,
        title = { Text("删除对话", color = colors.ink, fontFamily = FontFamily.Serif, fontSize = 18.sp, fontWeight = FontWeight.Bold) },
        text = { Text("确定删除这个对话吗？", color = colors.muted, fontSize = 14.sp) },
        confirmButton = { XyDangerGhostButton("删除", onConfirm) },
        dismissButton = { XySecondaryButton("取消", onDismiss) },
    )
}
