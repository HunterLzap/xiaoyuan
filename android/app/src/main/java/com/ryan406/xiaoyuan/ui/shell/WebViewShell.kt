package com.ryan406.xiaoyuan.ui.shell

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import com.ryan406.xiaoyuan.BuildConfig
import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import com.ryan406.xiaoyuan.core.network.PersistentCookieJar
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONObject

/**
 * 暴露给云端网页工作台的 JS 原生桥（`window.XiaoyuanAndroid`）。
 *
 * 所有回调均切回主线程派发，确保 Compose 状态更新线程安全。
 */
class XiaoyuanWebBridge(
    private val onOpenNativeVoice: (String?) -> Unit,
    private val onCheckAppUpdate: () -> Unit,
    private val onOpenServerSettings: () -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())

    @JavascriptInterface
    fun openNativeVoice(sessionId: String?) {
        val clean = sessionId?.trim()?.takeIf { it.isNotEmpty() }
        mainHandler.post { onOpenNativeVoice(clean) }
    }

    @JavascriptInterface
    fun checkAppUpdate() {
        mainHandler.post { onCheckAppUpdate() }
    }

    @JavascriptInterface
    fun getAppVersion(): String = BuildConfig.VERSION_NAME

    @JavascriptInterface
    fun openServerSettings() {
        mainHandler.post { onOpenServerSettings() }
    }
}

/** 将 `PersistentCookieJar` 中保存的 30 天 Cookie 同步写入 WebView `CookieManager`（已有同名同值则跳过，避免路径重复写入）。 */
fun syncCookiesToWebView(cookieJar: PersistentCookieJar, urlString: String) {
    val url = urlString.toHttpUrlOrNull() ?: return
    val cookies = cookieJar.exportCookiesFor(url)
    if (cookies.isEmpty()) return
    runCatching {
        val manager = CookieManager.getInstance()
        manager.setAcceptCookie(true)
        val existing = PersistentCookieJar.parseCookieHeader(manager.getCookie(urlString))
        var wrote = false
        for (cookie in cookies) {
            if (existing[cookie.name] == cookie.value) continue
            manager.setCookie(urlString, cookie.toString())
            wrote = true
        }
        if (wrote) manager.flush()
    }
}

/** 将 WebView `CookieManager` 中的会话 Cookie（含 HttpOnly）反向同步到 `PersistentCookieJar`。 */
fun syncCookiesFromWebView(cookieJar: PersistentCookieJar, urlString: String) {
    val url = urlString.toHttpUrlOrNull() ?: return
    runCatching {
        val manager = CookieManager.getInstance()
        val raw = manager.getCookie(urlString)
        cookieJar.importFromWebViewCookieHeader(url, raw)
        manager.flush()
    }
}

/** 清空 WebView 与 OkHttp 的全部会话 Cookie（切服时调用）。 */
fun clearAllCookies(cookieJar: PersistentCookieJar) {
    cookieJar.clear()
    runCatching {
        val manager = CookieManager.getInstance()
        manager.removeAllCookies(null)
        manager.flush()
    }
}

/** 调用网页端暴露的 `window.xiaoyuanRefreshSession(sessionId)` 刷新对话记录。 */
fun WebView.refreshWebSession(sessionId: String?) {
    val arg = JSONObject.quote(sessionId.orEmpty())
    post {
        evaluateJavascript("window.xiaoyuanRefreshSession && window.xiaoyuanRefreshSession($arg)", null)
    }
}

/**
 * 全屏云端工作台 WebView 宿主：
 * - 自动注入 `XiaoyuanAndroid/<version>` UA 与 `window.XiaoyuanAndroid` 原生桥；
 * - 双向同步 30 天口令 Cookie；
 * - 支持文件上传选择、网页麦克风权限兜底、外部下载跳转与物理返回键历史回退。
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun XiaoyuanWebView(
    serverUrl: String,
    reloadToken: Int,
    cookieJar: PersistentCookieJar,
    onWebViewReady: (WebView?) -> Unit,
    onPageLoaded: (String) -> Unit,
    onLoadError: (String) -> Unit,
    onOpenNativeVoice: (String?) -> Unit,
    onCheckAppUpdate: () -> Unit,
    onOpenServerSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val latestServerUrl by rememberUpdatedState(serverUrl)
    val latestOnPageLoaded by rememberUpdatedState(onPageLoaded)
    val latestOnLoadError by rememberUpdatedState(onLoadError)
    val latestOnOpenNativeVoice by rememberUpdatedState(onOpenNativeVoice)
    val latestOnCheckAppUpdate by rememberUpdatedState(onCheckAppUpdate)
    val latestOnOpenServerSettings by rememberUpdatedState(onOpenServerSettings)

    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var canGoBack by remember { mutableStateOf(false) }

    var pendingFileCallback by remember { mutableStateOf<ValueCallback<Array<Uri>>?>(null) }
    var pendingFileMultiple by remember { mutableStateOf(false) }
    val fileChooserLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        val callback = pendingFileCallback
        pendingFileCallback = null
        if (callback != null) {
            val result = when {
                uris.isEmpty() -> null
                pendingFileMultiple -> uris.toTypedArray()
                else -> arrayOf(uris.first())
            }
            callback.onReceiveValue(result)
        }
    }

    var pendingAudioPermission by remember { mutableStateOf<PermissionRequest?>(null) }
    val audioPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val req = pendingAudioPermission
        pendingAudioPermission = null
        if (req != null) {
            runCatching {
                if (granted) req.grant(req.resources) else req.deny()
            }
        }
    }

    BackHandler(enabled = canGoBack) {
        webViewRef?.goBack()
    }

    DisposableEffect(Unit) {
        onDispose {
            pendingFileCallback?.onReceiveValue(null)
            pendingFileCallback = null
            pendingAudioPermission?.let { runCatching { it.deny() } }
            pendingAudioPermission = null
            onWebViewReady(null)
            webViewRef?.let { wv ->
                wv.removeJavascriptInterface("XiaoyuanAndroid")
                wv.stopLoading()
                wv.destroy()
            }
            webViewRef = null
        }
    }

    LaunchedEffect(webViewRef, serverUrl, reloadToken) {
        val wv = webViewRef ?: return@LaunchedEffect
        syncCookiesToWebView(cookieJar, serverUrl)
        wv.loadUrl(serverUrl)
    }

    AndroidView(
        modifier = modifier.fillMaxSize(),
        factory = { ctx ->
            WebView(ctx).apply {
                settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = true
                    databaseEnabled = true
                    mediaPlaybackRequiresUserGesture = false
                    allowFileAccess = false
                    allowContentAccess = true
                    mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                    userAgentString = "$userAgentString XiaoyuanAndroid/${BuildConfig.VERSION_NAME}"
                }

                val webViewInstance = this
                CookieManager.getInstance().apply {
                    setAcceptCookie(true)
                    setAcceptThirdPartyCookies(webViewInstance, true)
                }

                val bridge = XiaoyuanWebBridge(
                    onOpenNativeVoice = { sid -> latestOnOpenNativeVoice(sid) },
                    onCheckAppUpdate = { latestOnCheckAppUpdate() },
                    onOpenServerSettings = { latestOnOpenServerSettings() },
                )
                addJavascriptInterface(bridge, "XiaoyuanAndroid")

                setDownloadListener { url, _, _, _, _ ->
                    openExternalUrl(ctx, url)
                }

                webViewClient = object : WebViewClient() {
                    private var mainFrameFailed = false

                    override fun shouldOverrideUrlLoading(
                        view: WebView?,
                        request: WebResourceRequest?,
                    ): Boolean {
                        val target = request?.url?.toString() ?: return false
                        syncCookiesFromWebView(cookieJar, latestServerUrl)
                        val scheme = request.url?.scheme?.lowercase()
                        if (scheme != "http" && scheme != "https") {
                            openExternalUrl(ctx, target)
                            return true
                        }
                        val targetOrigin = ApiClientFactory.deriveOrigin(target)
                        val serverOrigin = ApiClientFactory.deriveOrigin(latestServerUrl)
                        val isDownload = target.contains("/downloads/")
                        val isExternalOrigin = targetOrigin.isNotEmpty() &&
                            serverOrigin.isNotEmpty() &&
                            targetOrigin != serverOrigin
                        if (isDownload || isExternalOrigin) {
                            openExternalUrl(ctx, target)
                            return true
                        }
                        return false
                    }

                    override fun onPageStarted(
                        view: WebView?,
                        url: String?,
                        favicon: android.graphics.Bitmap?,
                    ) {
                        mainFrameFailed = false
                    }

                    override fun onPageFinished(view: WebView?, url: String?) {
                        canGoBack = view?.canGoBack() == true
                        // 统一按 serverUrl 基路径（如 /xiaoyuan）做 Cookie 反向同步，避免深层子路径污染 Cookie path
                        syncCookiesFromWebView(cookieJar, latestServerUrl)
                        if (!mainFrameFailed) {
                            latestOnPageLoaded(latestServerUrl)
                        }
                    }

                    override fun onReceivedError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        error: WebResourceError?,
                    ) {
                        if (request?.isForMainFrame == true) {
                            mainFrameFailed = true
                            val desc = error?.description?.toString()?.takeIf { it.isNotBlank() }
                                ?: "无法连接到服务器"
                            latestOnLoadError(desc)
                        }
                    }

                    override fun onReceivedHttpError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        errorResponse: WebResourceResponse?,
                    ) {
                        val code = errorResponse?.statusCode ?: return
                        if (request?.isForMainFrame == true && code >= 500) {
                            mainFrameFailed = true
                            latestOnLoadError("服务器暂时异常（HTTP $code）")
                        }
                    }
                }

                webChromeClient = object : WebChromeClient() {
                    override fun onShowFileChooser(
                        webView: WebView?,
                        filePathCallback: ValueCallback<Array<Uri>>?,
                        fileChooserParams: FileChooserParams?,
                    ): Boolean {
                        pendingFileCallback?.onReceiveValue(null)
                        pendingFileCallback = filePathCallback
                        pendingFileMultiple = fileChooserParams?.mode == FileChooserParams.MODE_OPEN_MULTIPLE
                        val mimeTypes = fileChooserParams?.acceptTypes
                            ?.filter { it.isNotBlank() }
                            ?.takeIf { it.isNotEmpty() }
                            ?.toTypedArray()
                            ?: arrayOf("*/*")
                        return try {
                            fileChooserLauncher.launch(mimeTypes)
                            true
                        } catch (_: ActivityNotFoundException) {
                            pendingFileCallback = null
                            filePathCallback?.onReceiveValue(null)
                            false
                        }
                    }

                    override fun onPermissionRequest(request: PermissionRequest?) {
                        val req = request ?: return
                        val wantsAudio = req.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                        if (!wantsAudio) {
                            req.deny()
                            return
                        }
                        if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                            req.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                        } else {
                            pendingAudioPermission?.let { runCatching { it.deny() } }
                            pendingAudioPermission = req
                            audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                        }
                    }
                }

                webViewRef = this
                onWebViewReady(this)
            }
        },
    )
}

internal fun openExternalUrl(context: Context, url: String) {
    runCatching {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
    }
}
