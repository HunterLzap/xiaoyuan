package com.ryan406.xiaoyuan.ui.knowledge

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.ui.components.XyBadgeTone
import com.ryan406.xiaoyuan.ui.components.XyBand
import com.ryan406.xiaoyuan.ui.components.XyCard
import com.ryan406.xiaoyuan.ui.components.XyChip
import com.ryan406.xiaoyuan.ui.components.XyFeedbackDialog
import com.ryan406.xiaoyuan.ui.components.XyIconBadge
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XySecondaryButton
import com.ryan406.xiaoyuan.ui.components.XySectionCard
import com.ryan406.xiaoyuan.ui.components.XySwitch
import com.ryan406.xiaoyuan.ui.components.XyTextField
import com.ryan406.xiaoyuan.ui.components.XyThemedDialog
import com.ryan406.xiaoyuan.ui.components.XyTopBar
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.util.pickString
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

/** 知识库：库标签、助手启用、搜索、文档上传与删除。 */
@Composable
fun KnowledgeScreen(viewModel: KnowledgeViewModel, onBack: () -> Unit) {
    val colors = LocalXiaoyuanColors.current
    val state by viewModel.state.collectAsState()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var showCreateDialog by remember { mutableStateOf(false) }

    val openDocument = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            scope.launch {
                when (val result = withContext(Dispatchers.IO) { readDocument(context, uri) }) {
                    is DocumentReadResult.Success -> viewModel.upload(result.bytes, result.name)
                    DocumentReadResult.TooLarge -> viewModel.reportError("文件超过 20MB 限制，请压缩或拆分后再上传。")
                    DocumentReadResult.Failed -> viewModel.reportError("读取文件失败，请重试。")
                }
            }
        }
    }

    val feedbackMessage = state.error ?: state.message
    val feedbackIsError = state.error != null

    Column(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        XyTopBar(
            title = "知识库",
            onBack = onBack,
            band = XyBand.MINT,
            trailing = {
                XyPrimaryButton(text = "上传", onClick = { openDocument.launch(arrayOf("*/*")) }, icon = XyIcons.Upload)
            },
        )
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(7.dp),
            ) {
                state.libraries.forEach { library ->
                    val id = library.id
                    XyChip(
                        text = library.name ?: "未命名",
                        active = id != null && id == state.selectedLibraryId,
                        onClick = { id?.let(viewModel::selectLibrary) },
                        icon = XyIcons.FolderOpen,
                    )
                }
                XyChip(text = "新建库", active = false, onClick = { showCreateDialog = true }, icon = XyIcons.Plus)
            }

            val active = state.libraries.firstOrNull { it.id == state.selectedLibraryId }
            XySectionCard(
                title = active?.name ?: "知识库",
                icon = XyIcons.FolderOpen,
                tone = XyBadgeTone.YELLOW,
                band = XyBand.YELLOW,
            ) {
                Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("助手启用此库", color = colors.textMuted, fontSize = 12.5.sp, modifier = Modifier.weight(1f))
                    XySwitch(
                        checked = active?.id?.let { state.selectedKbIds.contains(it) } ?: false,
                        onCheckedChange = { active?.id?.let(viewModel::toggleAssistant) },
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Box(Modifier.weight(1f)) {
                        XyTextField(
                            value = state.searchQuery,
                            onValueChange = viewModel::onSearchQueryChange,
                            placeholder = "搜索当前知识库片段...",
                        )
                    }
                    XySecondaryButton("搜索", viewModel::search)
                }
            }

            XySectionCard(
                title = "文档列表",
                icon = XyIcons.FileText,
                tone = XyBadgeTone.BLUE,
                trailing = { Text("${state.documents.size} 份文档", color = colors.muted, fontSize = 11.5.sp) },
            ) {
                if (state.documents.isEmpty()) {
                    Text(if (state.loading) "加载中…" else "暂无文档", color = colors.muted, fontSize = 12.sp)
                } else {
                    state.documents.forEach { document ->
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            XyIconBadge(icon = XyIcons.FileText, tone = XyBadgeTone.BLUE)
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = document.title ?: document.filename ?: "未命名文档",
                                    color = colors.textPrimary,
                                    fontSize = 13.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Text(
                                    text = "${document.chunks ?: 0} 切片 · ${document.status ?: "就绪"}",
                                    color = colors.textMuted,
                                    fontSize = 11.5.sp,
                                    maxLines = 1,
                                )
                            }
                            val docId = document.id
                            if (docId != null) {
                                Text(
                                    "删除",
                                    color = colors.error,
                                    fontSize = 12.sp,
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(6.dp))
                                        .clickable { viewModel.deleteDocument(docId) }
                                        .padding(horizontal = 6.dp, vertical = 2.dp),
                                )
                            }
                        }
                    }
                }
            }

            if (state.searchResults.isNotEmpty()) {
                XyCard {
                    Text("检索结果", color = colors.textPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    state.searchResults.forEach { match ->
                        Text(
                            text = match.pickString("text", "content", "snippet", "title") ?: "结果",
                            color = colors.textMuted,
                            fontSize = 12.5.sp,
                            maxLines = 3,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }

    if (showCreateDialog) {
        CreateLibraryDialog(
            onDismiss = { showCreateDialog = false },
            onConfirm = { name -> viewModel.createLibrary(name); showCreateDialog = false },
        )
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
private fun CreateLibraryDialog(onDismiss: () -> Unit, onConfirm: (String) -> Unit) {
    var name by remember { mutableStateOf("") }
    XyThemedDialog(
        title = "新建知识库",
        onDismiss = onDismiss,
        confirmButton = { XyPrimaryButton("创建", { if (name.isNotBlank()) onConfirm(name) }) },
        dismissButton = { XySecondaryButton("取消", onDismiss) },
    ) {
        XyTextField(value = name, onValueChange = { name = it }, placeholder = "输入知识库名称")
    }
}

private const val MAX_UPLOAD_BYTES = 20 * 1024 * 1024

private sealed interface DocumentReadResult {
    data class Success(val bytes: ByteArray, val name: String) : DocumentReadResult
    object TooLarge : DocumentReadResult
    object Failed : DocumentReadResult
}

private fun readDocument(context: Context, uri: Uri): DocumentReadResult {
    val meta = queryFileMeta(context, uri)
    if (meta.size != null && meta.size > MAX_UPLOAD_BYTES) {
        return DocumentReadResult.TooLarge
    }
    val name = meta.name ?: "上传文档"
    return runCatching {
        context.contentResolver.openInputStream(uri)?.use { input ->
            val out = ByteArrayOutputStream()
            val buf = ByteArray(16 * 1024)
            var total = 0
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                total += read
                if (total > MAX_UPLOAD_BYTES) {
                    return DocumentReadResult.TooLarge
                }
                out.write(buf, 0, read)
            }
            DocumentReadResult.Success(out.toByteArray(), name)
        } ?: DocumentReadResult.Failed
    }.getOrDefault(DocumentReadResult.Failed)
}

private data class FileMeta(val name: String?, val size: Long?)

private fun queryFileMeta(context: Context, uri: Uri): FileMeta =
    runCatching {
        context.contentResolver
            .query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
            ?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    val name = if (nameIdx >= 0) cursor.getString(nameIdx)?.substringAfterLast('/') else null
                    val size = if (sizeIdx >= 0 && !cursor.isNull(sizeIdx)) cursor.getLong(sizeIdx) else null
                    FileMeta(name, size)
                } else {
                    FileMeta(null, null)
                }
            } ?: FileMeta(null, null)
    }.getOrDefault(FileMeta(null, null))
