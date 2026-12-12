package com.ryan406.xiaoyuan.ui.auth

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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.ui.components.XyIcons
import com.ryan406.xiaoyuan.ui.components.XyPrimaryButton
import com.ryan406.xiaoyuan.ui.components.XySecondaryButton
import com.ryan406.xiaoyuan.ui.components.XyTextField
import com.ryan406.xiaoyuan.ui.components.xyAccentSurface
import com.ryan406.xiaoyuan.ui.components.xySoftSurface
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanStyle

/** 启动校验中的轻量占位屏（避免未鉴权前闪现主界面）。 */
@Composable
fun AuthCheckingScreen() {
    val colors = LocalXiaoyuanColors.current
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .systemBarsPadding(),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Icon(
                imageVector = XyIcons.XiaoyuanBrand,
                contentDescription = "小圆",
                tint = colors.ink,
                modifier = Modifier.size(48.dp),
            )
            CircularProgressIndicator(
                color = colors.ink,
                strokeWidth = 2.dp,
                modifier = Modifier.size(20.dp),
            )
        }
    }
}

/**
 * 网络异常 / 离线重试页：保留本地已登录 Cookie，不强制用户重新输入口令。
 */
@Composable
fun AuthOfflineScreen(
    serverUrl: String,
    error: String?,
    onRetry: () -> Unit,
    onSwitchToPasscode: () -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    val cardShape = RoundedCornerShape(style.cardRadius)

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
                .xySoftSurface(
                    shape = cardShape,
                    backgroundColor = colors.surface,
                    borderColor = colors.lineSoft,
                    borderWidth = style.borderWidth,
                    softElevation = if (style.useSoftElevation) 10.dp else 0.dp,
                )
                .padding(horizontal = 24.dp, vertical = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Icon(
                imageVector = XyIcons.XiaoyuanBrand,
                contentDescription = "小圆",
                tint = colors.ink,
                modifier = Modifier.size(44.dp),
            )
            Text(
                text = "暂时无法连接服务器",
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 18.sp,
                fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center,
            )
            Text(
                text = error?.takeIf { it.isNotBlank() } ?: "请检查网络后重试",
                color = colors.error,
                fontSize = 12.5.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
            Text(
                text = serverUrl,
                color = colors.muted,
                fontSize = 12.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                XyPrimaryButton(text = "重试连接", onClick = onRetry)
                XySecondaryButton(text = "更换地址 / 口令", onClick = onSwitchToPasscode)
            }
        }
    }
}

/**
 * 访问口令校验门禁页（对齐 backend/app/login.html，并自适应三套外观）。
 */
@Composable
fun PasscodeGateScreen(
    serverUrl: String,
    submitting: Boolean,
    error: String?,
    onSubmit: (passcode: String, serverUrl: String) -> Unit,
) {
    val colors = LocalXiaoyuanColors.current
    val style = LocalXiaoyuanStyle.current
    var passcode by remember { mutableStateOf("") }
    var urlInput by remember(serverUrl) { mutableStateOf(serverUrl) }
    var serverExpanded by remember { mutableStateOf(false) }

    val cardShape = RoundedCornerShape(style.cardRadius)
    val inputShape = RoundedCornerShape(style.inputRadius)
    val buttonShape = RoundedCornerShape(style.buttonRadius)
    val inputBg = if (style.appearance == AppAppearance.ISLAND) colors.surfaceAlt else colors.surface
    val buttonBorder = if (style.appearance == AppAppearance.SWISS) colors.yellow else colors.inkBorder

    fun triggerSubmit() {
        if (submitting) return
        val trimmed = passcode.trim()
        if (trimmed.isEmpty()) return
        onSubmit(trimmed, urlInput)
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.bg)
            .systemBarsPadding()
            .imePadding()
            .padding(horizontal = 24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .widthIn(max = 380.dp)
                .xySoftSurface(
                    shape = cardShape,
                    backgroundColor = colors.surface,
                    borderColor = colors.lineSoft,
                    borderWidth = style.borderWidth,
                    softElevation = if (style.useSoftElevation) 10.dp else 0.dp,
                )
                .padding(horizontal = 24.dp, vertical = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Icon(
                imageVector = XyIcons.XiaoyuanBrand,
                contentDescription = "小圆",
                tint = colors.ink,
                modifier = Modifier.size(44.dp),
            )
            Text(
                text = "进入小圆工作台",
                color = colors.ink,
                fontFamily = if (style.useSerifHeadings) FontFamily.Serif else FontFamily.SansSerif,
                fontSize = 19.sp,
                fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center,
            )

            BasicTextField(
                value = passcode,
                onValueChange = { passcode = it },
                singleLine = true,
                enabled = !submitting,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(
                    keyboardType = KeyboardType.Password,
                    imeAction = ImeAction.Done,
                ),
                keyboardActions = KeyboardActions(onDone = { triggerSubmit() }),
                cursorBrush = SolidColor(colors.ink),
                textStyle = TextStyle(
                    color = colors.ink,
                    fontSize = 15.sp,
                    textAlign = TextAlign.Center,
                    letterSpacing = 1.sp,
                ),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(44.dp)
                    .xySoftSurface(
                        shape = inputShape,
                        backgroundColor = inputBg,
                        borderColor = colors.inputBorder,
                        borderWidth = style.borderWidth,
                    )
                    .padding(horizontal = 14.dp),
                decorationBox = { inner ->
                    Box(
                        modifier = Modifier.fillMaxSize(),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (passcode.isEmpty()) {
                            Text(
                                text = "输入访问口令",
                                color = colors.muted,
                                fontSize = 14.sp,
                                textAlign = TextAlign.Center,
                            )
                        }
                        inner()
                    }
                },
            )

            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(44.dp)
                    .xyAccentSurface(
                        style = style,
                        shape = buttonShape,
                        backgroundColor = if (submitting || passcode.isBlank()) {
                            colors.yellow.copy(alpha = 0.55f)
                        } else {
                            colors.yellow
                        },
                        borderColor = buttonBorder,
                        shadowColor = colors.hardShadow,
                    )
                    .clip(buttonShape)
                    .clickable(enabled = !submitting && passcode.isNotBlank()) { triggerSubmit() },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = if (submitting) "验证中…" else "验证并进入",
                    color = colors.onPrimary,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold,
                )
            }

            if (!error.isNullOrBlank()) {
                Text(
                    text = error,
                    color = colors.error,
                    fontSize = 12.5.sp,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
            }

            Column(
                modifier = Modifier.fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .clickable { serverExpanded = !serverExpanded }
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = if (serverExpanded) "收起服务器地址" else "服务器地址",
                        color = colors.muted,
                        fontSize = 12.sp,
                    )
                }
                if (serverExpanded) {
                    Spacer(Modifier.height(2.dp))
                    XyTextField(
                        value = urlInput,
                        onValueChange = { urlInput = it },
                        placeholder = "https://",
                    )
                }
            }
        }
    }
}
