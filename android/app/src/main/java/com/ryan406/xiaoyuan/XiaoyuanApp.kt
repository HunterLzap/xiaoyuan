package com.ryan406.xiaoyuan

import android.content.Context
import android.webkit.WebView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import com.ryan406.xiaoyuan.core.config.AppPreferences
import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import com.ryan406.xiaoyuan.core.network.PersistentCookieJar
import com.ryan406.xiaoyuan.data.repository.AndroidReleaseInfo
import com.ryan406.xiaoyuan.data.repository.BaseUrlProvider
import com.ryan406.xiaoyuan.data.repository.HttpSupport
import com.ryan406.xiaoyuan.data.repository.ShellRepository
import com.ryan406.xiaoyuan.ui.shell.NativeVoiceSheet
import com.ryan406.xiaoyuan.ui.shell.OfflineOverlayCard
import com.ryan406.xiaoyuan.ui.shell.ServerSettingsDialog
import com.ryan406.xiaoyuan.ui.shell.UpdateAvailableDialog
import com.ryan406.xiaoyuan.ui.shell.XiaoyuanWebView
import com.ryan406.xiaoyuan.ui.shell.clearAllCookies
import com.ryan406.xiaoyuan.ui.shell.openExternalUrl
import com.ryan406.xiaoyuan.ui.shell.refreshWebSession
import com.ryan406.xiaoyuan.ui.shell.syncCookiesFromWebView
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanTheme
import com.ryan406.xiaoyuan.ui.util.AppVersionUtil
import com.ryan406.xiaoyuan.voice.PcmRecorder
import com.ryan406.xiaoyuan.voice.PcmStreamPlayer
import com.ryan406.xiaoyuan.voice.VoicePlaybackService
import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

/**
 * 薄壳应用级依赖容器：
 * 持有服务器偏好、与 WebView 双向同步的持久化 CookieJar、精简网络仓库，以及完整原生语音链。
 */
class XiaoyuanAppContainer(context: Context) {

    val appContext: Context = context.applicationContext

    val preferences: AppPreferences = AppPreferences(appContext)

    val cookieJar: PersistentCookieJar = PersistentCookieJar(appContext)

    val httpClient: OkHttpClient = ApiClientFactory.createClient(cookieJar = cookieJar)

    private val baseUrlProvider: BaseUrlProvider = object : BaseUrlProvider {
        override suspend fun baseUrl(): String = preferences.serverUrl.first()
    }

    private val httpSupport: HttpSupport = HttpSupport(
        baseClient = httpClient,
        baseUrlProvider = baseUrlProvider,
    )

    val shellRepo: ShellRepository = ShellRepository(httpSupport)

    val recorder: PcmRecorder = PcmRecorder(appContext)

    val player: PcmStreamPlayer = PcmStreamPlayer()

    val voice: VoiceTurnClient = VoiceTurnClient(
        baseUrlProvider = baseUrlProvider,
        recorder = recorder,
        player = player,
        http = httpSupport,
        client = httpClient,
    ).apply {
        setPlaybackController(VoicePlaybackService.controller(appContext))
        bindStopRequestHandler()
    }

    /** 同步服务端 `voice_mode` 到原生语音客户端。 */
    suspend fun syncVoiceMode() {
        runCatching { shellRepo.getVoiceMode() }
            .onSuccess { mode -> voice.voiceMode = mode }
    }

    /** 切换服务器地址：停语音、清空双端 Cookie 与上次会话并保存新地址。 */
    suspend fun updateServerUrl(rawUrl: String): Boolean {
        val currentUrl = preferences.serverUrl.first()
        val normalized = AppPreferences.normalizeServerUrl(rawUrl)
        if (normalized == currentUrl) return false
        voice.interruptAndStop()
        clearAllCookies(cookieJar)
        preferences.setLastSessionId(null)
        preferences.setServerUrl(normalized)
        return true
    }

    /** 查询是否有高于当前 `BuildConfig.VERSION_NAME` 的新版 APK。 */
    suspend fun fetchNewerRelease(): Pair<AndroidReleaseInfo, String>? {
        val latest = shellRepo.getLatestAndroidRelease() ?: return null
        if (!AppVersionUtil.isNewerVersion(latest.version, BuildConfig.VERSION_NAME)) return null
        val serverUrl = preferences.serverUrl.first()
        val fullUrl = AppVersionUtil.resolveDownloadUrl(serverUrl, latest.downloadUrl)
        return latest to fullUrl
    }

    companion object {
        @Volatile
        private var instance: XiaoyuanAppContainer? = null

        fun getInstance(context: Context): XiaoyuanAppContainer =
            instance ?: synchronized(this) {
                instance ?: XiaoyuanAppContainer(context.applicationContext).also { instance = it }
            }
    }
}

/**
 * 根 Composable：全屏 WebView 承载云端工作台 + 原生语音面板 + 离线兜底与版本检查弹窗。
 */
@Composable
fun XiaoyuanApp(container: XiaoyuanAppContainer) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val serverUrl by container.preferences.serverUrl.collectAsState(initial = AppPreferences.DEFAULT_SERVER_URL)
    val isPlaying by container.player.isPlaying.collectAsState()

    var webView by remember { mutableStateOf<WebView?>(null) }
    var reloadToken by remember { mutableIntStateOf(0) }
    var offlineError by remember { mutableStateOf<String?>(null) }

    var voiceSheetVisible by remember { mutableStateOf(false) }
    var voiceSessionId by remember { mutableStateOf<String?>(null) }

    var settingsDialogVisible by remember { mutableStateOf(false) }
    var checkingUpdate by remember { mutableStateOf(false) }
    var settingsStatusMessage by remember { mutableStateOf<String?>(null) }
    var availableUpdate by remember { mutableStateOf<Pair<AndroidReleaseInfo, String>?>(null) }
    var autoUpdateChecked by remember { mutableStateOf(false) }

    fun triggerUpdateCheck(silent: Boolean) {
        if (checkingUpdate) return
        checkingUpdate = true
        if (!silent) settingsStatusMessage = null
        scope.launch {
            try {
                syncCookiesFromWebView(container.cookieJar, serverUrl)
                val found = runCatching { container.fetchNewerRelease() }
                found.onSuccess { pair ->
                    if (pair != null) {
                        availableUpdate = pair
                        if (!silent) settingsStatusMessage = "发现新版本 v${pair.first.version}"
                    } else if (!silent) {
                        settingsStatusMessage = "当前已是最新版本 (v${BuildConfig.VERSION_NAME})"
                    }
                }.onFailure { e ->
                    if (!silent) settingsStatusMessage = e.message ?: "检查更新失败"
                }
            } finally {
                checkingUpdate = false
            }
        }
    }

    // 启动 3 秒后静默检查一次更新（仅发现新版才弹窗，不打扰主屏）
    LaunchedEffect(container) {
        if (!autoUpdateChecked) {
            autoUpdateChecked = true
            delay(3000)
            triggerUpdateCheck(silent = true)
        }
    }

    XiaoyuanTheme {
        val colors = LocalXiaoyuanColors.current
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(colors.bg)
                .systemBarsPadding()
                .imePadding(),
        ) {
            XiaoyuanWebView(
                serverUrl = serverUrl,
                reloadToken = reloadToken,
                cookieJar = container.cookieJar,
                onWebViewReady = { webView = it },
                onPageLoaded = {
                    offlineError = null
                    scope.launch {
                        syncCookiesFromWebView(container.cookieJar, serverUrl)
                        container.syncVoiceMode()
                    }
                },
                onLoadError = { err ->
                    offlineError = err
                },
                onOpenNativeVoice = { sid ->
                    syncCookiesFromWebView(container.cookieJar, serverUrl)
                    scope.launch { container.syncVoiceMode() }
                    voiceSessionId = sid
                    voiceSheetVisible = true
                },
                onCheckAppUpdate = {
                    triggerUpdateCheck(silent = false)
                    settingsDialogVisible = true
                },
                onOpenServerSettings = {
                    settingsStatusMessage = null
                    settingsDialogVisible = true
                },
            )

            offlineError?.let { err ->
                OfflineOverlayCard(
                    serverUrl = serverUrl,
                    errorMessage = err,
                    onRetry = {
                        offlineError = null
                        reloadToken += 1
                    },
                    onOpenSettings = {
                        settingsStatusMessage = null
                        settingsDialogVisible = true
                    },
                )
            }

            if (voiceSheetVisible) {
                NativeVoiceSheet(
                    voice = container.voice,
                    initialSessionId = voiceSessionId,
                    isPlaying = isPlaying,
                    onSessionUpdated = { sid ->
                        voiceSessionId = sid
                        webView?.refreshWebSession(sid)
                    },
                    onOpenSettings = {
                        settingsStatusMessage = null
                        settingsDialogVisible = true
                    },
                    onDismiss = { voiceSheetVisible = false },
                )
            }

            if (settingsDialogVisible) {
                ServerSettingsDialog(
                    currentServerUrl = serverUrl,
                    checkingUpdate = checkingUpdate,
                    statusMessage = settingsStatusMessage,
                    onSaveServerUrl = { rawUrl ->
                        scope.launch {
                            container.updateServerUrl(rawUrl)
                            offlineError = null
                            settingsDialogVisible = false
                            reloadToken += 1
                        }
                    },
                    onCheckUpdate = { triggerUpdateCheck(silent = false) },
                    onDismiss = { settingsDialogVisible = false },
                )
            }

            availableUpdate?.let { (release, downloadUrl) ->
                UpdateAvailableDialog(
                    release = release,
                    onDownload = {
                        availableUpdate = null
                        openExternalUrl(context, downloadUrl)
                    },
                    onDismiss = { availableUpdate = null },
                )
            }
        }
    }
}
