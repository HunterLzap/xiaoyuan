package com.ryan406.xiaoyuan.ui.navigation

import androidx.compose.foundation.layout.width
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import com.ryan406.xiaoyuan.XiaoyuanAppContainer
import com.ryan406.xiaoyuan.ui.chat.ChatScreen
import com.ryan406.xiaoyuan.ui.chat.ChatViewModel
import com.ryan406.xiaoyuan.ui.devices.DevicesScreen
import com.ryan406.xiaoyuan.ui.devices.DevicesViewModel
import com.ryan406.xiaoyuan.ui.drawer.SessionDrawer
import com.ryan406.xiaoyuan.ui.insights.InsightsScreen
import com.ryan406.xiaoyuan.ui.insights.InsightsViewModel
import com.ryan406.xiaoyuan.ui.knowledge.KnowledgeScreen
import com.ryan406.xiaoyuan.ui.knowledge.KnowledgeViewModel
import com.ryan406.xiaoyuan.ui.settings.SettingsScreen
import com.ryan406.xiaoyuan.ui.settings.SettingsViewModel
import com.ryan406.xiaoyuan.ui.theme.LocalXiaoyuanColors
import kotlinx.coroutines.launch

/** 路由常量。 */
object Routes {
    const val CHAT = "chat"
    const val INSIGHTS = "insights"
    const val KNOWLEDGE = "knowledge"
    const val DEVICES = "devices"
    const val SETTINGS = "settings"
}

/**
 * 根导航：左侧抽屉（会话列表 + 4 个二级入口）包裹 NavHost。
 */
@Composable
fun AppRoot(viewModel: ChatViewModel, container: XiaoyuanAppContainer) {
    val colors = LocalXiaoyuanColors.current
    val navController = rememberNavController()
    val drawerState = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val state by viewModel.state.collectAsState()

    fun goToChat() {
        navController.navigate(Routes.CHAT) {
            launchSingleTop = true
            popUpTo(Routes.CHAT) { inclusive = false }
        }
    }

    ModalNavigationDrawer(
        drawerState = drawerState,
        gesturesEnabled = drawerState.isOpen,
        scrimColor = Color.Black.copy(alpha = 0.52f),
        drawerContent = {
            ModalDrawerSheet(
                modifier = Modifier.width(288.dp),
                drawerShape = RectangleShape,
                drawerContainerColor = colors.sidebar,
                drawerContentColor = colors.textPrimary,
            ) {
                SessionDrawer(
                    sessions = state.sessions,
                    currentSessionId = state.currentSessionId,
                    onNewChat = {
                        scope.launch { drawerState.close() }
                        viewModel.newChat()
                        goToChat()
                    },
                    onSelectSession = { id ->
                        scope.launch { drawerState.close() }
                        viewModel.openSession(id)
                        goToChat()
                    },
                    onRenameSession = viewModel::renameSession,
                    onDeleteSession = viewModel::deleteSession,
                    onNavigate = { route ->
                        scope.launch { drawerState.close() }
                        navController.navigate(route) { launchSingleTop = true }
                    },
                )
            }
        },
    ) {
        NavHost(navController = navController, startDestination = Routes.CHAT) {
            composable(Routes.CHAT) {
                ChatScreen(
                    viewModel = viewModel,
                    onOpenDrawer = { scope.launch { drawerState.open() } },
                    onNavigateDevices = { navController.navigate(Routes.DEVICES) { launchSingleTop = true } },
                )
            }
            composable(Routes.INSIGHTS) {
                val insightsViewModel: InsightsViewModel = viewModel(factory = InsightsViewModel.factory(container))
                InsightsScreen(
                    viewModel = insightsViewModel,
                    onBack = { navController.popBackStack(Routes.CHAT, false) },
                )
            }
            composable(Routes.KNOWLEDGE) {
                val knowledgeViewModel: KnowledgeViewModel = viewModel(factory = KnowledgeViewModel.factory(container))
                KnowledgeScreen(
                    viewModel = knowledgeViewModel,
                    onBack = { navController.popBackStack(Routes.CHAT, false) },
                )
            }
            composable(Routes.DEVICES) {
                val devicesViewModel: DevicesViewModel = viewModel(factory = DevicesViewModel.factory(container))
                DevicesScreen(
                    viewModel = devicesViewModel,
                    onBack = { navController.popBackStack(Routes.CHAT, false) },
                )
            }
            composable(Routes.SETTINGS) {
                val settingsViewModel: SettingsViewModel = viewModel(factory = SettingsViewModel.factory(container))
                SettingsScreen(
                    viewModel = settingsViewModel,
                    onBack = { navController.popBackStack(Routes.CHAT, false) },
                )
            }
        }
    }
}
