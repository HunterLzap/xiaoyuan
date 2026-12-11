package com.ryan406.xiaoyuan

import android.content.Context
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.lifecycle.viewmodel.compose.viewModel
import com.ryan406.xiaoyuan.core.config.AppAppearance
import com.ryan406.xiaoyuan.core.config.AppPreferences
import com.ryan406.xiaoyuan.core.config.ThemeMode
import com.ryan406.xiaoyuan.data.XiaoyuanRepositories
import com.ryan406.xiaoyuan.data.repository.BaseUrlProvider
import com.ryan406.xiaoyuan.ui.chat.ChatViewModel
import com.ryan406.xiaoyuan.ui.navigation.AppRoot
import com.ryan406.xiaoyuan.ui.theme.XiaoyuanTheme
import com.ryan406.xiaoyuan.voice.PcmRecorder
import com.ryan406.xiaoyuan.voice.PcmStreamPlayer
import com.ryan406.xiaoyuan.voice.VoicePlaybackService
import com.ryan406.xiaoyuan.voice.VoiceTurnClient
import kotlinx.coroutines.flow.first

/**
 * 应用级依赖容器：持有偏好、仓库聚合、录音器、流式播放器与语音回合客户端。
 *
 * 仅在 Application/Activity 生命周期内构造一次，跨屏幕共享同一套实例。
 */
class XiaoyuanAppContainer(context: Context) {

    val appContext: Context = context.applicationContext

    val preferences: AppPreferences = AppPreferences(appContext)

    private val baseUrlProvider: BaseUrlProvider = object : BaseUrlProvider {
        override suspend fun baseUrl(): String = preferences.serverUrl.first()
    }

    val repositories: XiaoyuanRepositories = XiaoyuanRepositories.create(baseUrlProvider)

    val recorder: PcmRecorder = PcmRecorder(appContext)

    val player: PcmStreamPlayer = PcmStreamPlayer()

    val voice: VoiceTurnClient = VoiceTurnClient(
        baseUrlProvider = baseUrlProvider,
        recorder = recorder,
        player = player,
    ).apply {
        setPlaybackController(VoicePlaybackService.controller(appContext))
        bindStopRequestHandler()
    }
}

/**
 * 根 Composable：解析主题模式并就绪依赖后进入主界面。
 */
@Composable
fun XiaoyuanApp(container: XiaoyuanAppContainer) {
    val themeMode by container.preferences.themeMode.collectAsState(initial = ThemeMode.SYSTEM)
    val appearance by container.preferences.appearance.collectAsState(initial = AppAppearance.CLASSIC)
    val darkTheme = when (themeMode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
    }

    XiaoyuanTheme(darkTheme = darkTheme, appearance = appearance) {
        val chatViewModel: ChatViewModel = viewModel(factory = ChatViewModel.factory(container))
        AppRoot(viewModel = chatViewModel, container = container)
    }
}
