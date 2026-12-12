package com.ryan406.xiaoyuan

import android.content.Context
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.lifecycle.viewmodel.compose.viewModel
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.core.config.AppPreferences
import com.ryan406.xiaoyuan.core.config.ThemeMode
import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import com.ryan406.xiaoyuan.core.network.PersistentCookieJar
import com.ryan406.xiaoyuan.data.XiaoyuanRepositories
import com.ryan406.xiaoyuan.data.repository.ApiException
import com.ryan406.xiaoyuan.data.repository.BaseUrlProvider
import com.ryan406.xiaoyuan.data.repository.HttpSupport
import com.ryan406.xiaoyuan.data.repository.SessionAuthCheck
import com.ryan406.xiaoyuan.ui.auth.AuthCheckingScreen
import com.ryan406.xiaoyuan.ui.auth.AuthOfflineScreen
import com.ryan406.xiaoyuan.ui.auth.PasscodeGateScreen
import com.ryan406.xiaoyuan.ui.chat.ChatViewModel
import com.ryan406.xiaoyuan.ui.navigation.AppRoot
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanTheme
import com.ryan406.xiaoyuan.voice.PcmRecorder
import com.ryan406.xiaoyuan.voice.PcmStreamPlayer
import com.ryan406.xiaoyuan.voice.VoicePlaybackService
import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

/** 启动与运行期口令鉴权状态。 */
enum class AuthGateState {
    CHECKING,
    OFFLINE,
    LOCKED,
    AUTHENTICATED,
}

/**
 * 应用级依赖容器：持有偏好、持久化 Cookie、仓库聚合、录音器、流式播放器与语音回合客户端。
 *
 * 仅在 Application/Activity 生命周期内构造一次，跨屏幕共享同一套实例。
 */
class XiaoyuanAppContainer(context: Context) {

    val appContext: Context = context.applicationContext

    val preferences: AppPreferences = AppPreferences(appContext)

    val cookieJar: PersistentCookieJar = PersistentCookieJar(appContext)

    private val _authState = MutableStateFlow(AuthGateState.CHECKING)
    val authState: StateFlow<AuthGateState> = _authState.asStateFlow()

    private val _authError = MutableStateFlow<String?>(null)
    val authError: StateFlow<String?> = _authError.asStateFlow()

    private val _sessionEpoch = MutableStateFlow(0)
    val sessionEpoch: StateFlow<Int> = _sessionEpoch.asStateFlow()

    val httpClient: OkHttpClient = ApiClientFactory.createClient(
        cookieJar = cookieJar,
        onAuthRequired = { handleAuthRequired() },
    )

    private val baseUrlProvider: BaseUrlProvider = object : BaseUrlProvider {
        override suspend fun baseUrl(): String = preferences.serverUrl.first()
    }

    val repositories: XiaoyuanRepositories = XiaoyuanRepositories.create(
        baseUrlProvider = baseUrlProvider,
        httpClient = httpClient,
    )

    val recorder: PcmRecorder = PcmRecorder(appContext)

    val player: PcmStreamPlayer = PcmStreamPlayer()

    val voice: VoiceTurnClient = VoiceTurnClient(
        baseUrlProvider = baseUrlProvider,
        recorder = recorder,
        player = player,
        http = HttpSupport(baseClient = httpClient, baseUrlProvider = baseUrlProvider),
        client = httpClient,
    ).apply {
        setPlaybackController(VoicePlaybackService.controller(appContext))
        bindStopRequestHandler()
    }

    private fun handleAuthRequired() {
        if (_authState.value == AuthGateState.AUTHENTICATED) {
            voice.interruptAndStop()
            _authError.value = "访问口令已失效，请重新验证。"
            _authState.value = AuthGateState.LOCKED
            _sessionEpoch.value += 1
        }
    }

    /** 启动或切服时校验当前会话 Cookie 是否有效。 */
    suspend fun checkAuthSession() {
        _authState.value = AuthGateState.CHECKING
        _authError.value = null
        when (val result = repositories.auth.checkSession()) {
            SessionAuthCheck.Authenticated -> _authState.value = AuthGateState.AUTHENTICATED
            SessionAuthCheck.PasscodeRequired -> _authState.value = AuthGateState.LOCKED
            is SessionAuthCheck.NetworkError -> {
                // 网络异常/超时不清空本地 30 天 Cookie，进入可重试离线页
                _authError.value = result.message
                _authState.value = AuthGateState.OFFLINE
            }
        }
    }

    /** 从离线重试页主动切换到口令/服务器配置页。 */
    fun enterPasscodeGate() {
        _authError.value = null
        _authState.value = AuthGateState.LOCKED
    }

    /**
     * 更新服务器地址；若地址确实变化，立即停语音、清空旧服 Cookie 与上次会话并递增会话代数。
     * @return 是否发生了地址切换。
     */
    suspend fun updateServerUrl(rawUrl: String): Boolean {
        val currentUrl = preferences.serverUrl.first()
        val normalized = AppPreferences.normalizeServerUrl(rawUrl)
        if (normalized == currentUrl) return false
        voice.interruptAndStop()
        cookieJar.clear()
        preferences.setLastSessionId(null)
        preferences.setServerUrl(normalized)
        _sessionEpoch.value += 1
        return true
    }

    /** 提交访问口令；成功即放行进入主界面。 */
    suspend fun verifyPasscode(passcode: String, serverUrl: String) {
        updateServerUrl(serverUrl)
        _authError.value = null
        try {
            repositories.auth.login(passcode)
            _sessionEpoch.value += 1
            _authState.value = AuthGateState.AUTHENTICATED
        } catch (e: ApiException) {
            _authError.value = e.message ?: "口令验证失败（HTTP ${e.status}）"
        } catch (e: Exception) {
            _authError.value = e.message ?: "无法连接到服务器"
        }
    }

    /** 主动退出登录：立即停语音、通知服务端、清空本地 Cookie 与会话状态并回到口令校验页。 */
    suspend fun logout() {
        voice.interruptAndStop()
        repositories.auth.logout()
        cookieJar.clear()
        preferences.setLastSessionId(null)
        _authError.value = null
        _authState.value = AuthGateState.LOCKED
        _sessionEpoch.value += 1
    }

    companion object {
        @Volatile
        private var instance: XiaoyuanAppContainer? = null

        /** 进程级单例：避免 Activity 因旋转或系统主题变更重建时打断语音与会话。 */
        fun getInstance(context: Context): XiaoyuanAppContainer =
            instance ?: synchronized(this) {
                instance ?: XiaoyuanAppContainer(context.applicationContext).also { instance = it }
            }
    }
}

/**
 * 根 Composable：先完成访问口令校验，再进入主界面。
 */
@Composable
fun XiaoyuanApp(container: XiaoyuanAppContainer) {
    val themeMode by container.preferences.themeMode.collectAsState(initial = ThemeMode.SYSTEM)
    val appearance by container.preferences.appearance.collectAsState(initial = AppAppearance.CLASSIC)
    val serverUrl by container.preferences.serverUrl.collectAsState(initial = AppPreferences.DEFAULT_SERVER_URL)
    val authState by container.authState.collectAsState()
    val authError by container.authError.collectAsState()
    var submitting by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(container) {
        if (container.authState.value == AuthGateState.CHECKING) {
            container.checkAuthSession()
        }
    }

    val darkTheme = when (themeMode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
    }

    XiaoyuanTheme(darkTheme = darkTheme, appearance = appearance) {
        when (authState) {
            AuthGateState.CHECKING -> AuthCheckingScreen()
            AuthGateState.OFFLINE -> AuthOfflineScreen(
                serverUrl = serverUrl,
                error = authError,
                onRetry = {
                    scope.launch { container.checkAuthSession() }
                },
                onSwitchToPasscode = {
                    container.enterPasscodeGate()
                },
            )
            AuthGateState.LOCKED -> PasscodeGateScreen(
                serverUrl = serverUrl,
                submitting = submitting,
                error = authError,
                onSubmit = { passcode, url ->
                    if (!submitting) {
                        submitting = true
                        scope.launch {
                            try {
                                container.verifyPasscode(passcode, url)
                            } finally {
                                submitting = false
                            }
                        }
                    }
                },
            )
            AuthGateState.AUTHENTICATED -> {
                val chatViewModel: ChatViewModel = viewModel(factory = ChatViewModel.factory(container))
                AppRoot(viewModel = chatViewModel, container = container)
            }
        }
    }
}
