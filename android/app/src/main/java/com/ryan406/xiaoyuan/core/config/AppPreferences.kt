package com.ryan406.xiaoyuan.core.config

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.ryan406.xiaoyuan.core.network.ApiClientFactory
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import java.io.IOException

/** 主题模式：跟随系统 / 深色 / 浅色。 */
enum class ThemeMode {
    SYSTEM,
    DARK,
    LIGHT
}

/** 应用级持久配置快照。 */
data class AppSettings(
    val serverUrl: String,
    val themeMode: ThemeMode,
    val lastSessionId: String?
)

private val Context.appPreferencesDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "app_preferences"
)

/**
 * 基于 DataStore 的应用偏好存储。
 *
 * - [serverUrl] 默认 [DEFAULT_SERVER_URL]，读取与写入时都会自动去除末尾斜杠。
 * - [themeMode] 默认 [ThemeMode.SYSTEM]。
 * - [lastSessionId] 可空，用于恢复上次会话。
 */
class AppPreferences(private val context: Context) {

    private object Keys {
        val SERVER_URL = stringPreferencesKey("server_url")
        val THEME_MODE = stringPreferencesKey("theme_mode")
        val LAST_SESSION_ID = stringPreferencesKey("last_session_id")
    }

    private val dataStore: DataStore<Preferences>
        get() = context.appPreferencesDataStore

    /** 响应式读取全部配置；读取异常时回退到空配置。 */
    val settings: Flow<AppSettings> = dataStore.data
        .catch { throwable ->
            if (throwable is IOException) {
                emit(emptyPreferences())
            } else {
                throw throwable
            }
        }
        .map { prefs ->
            AppSettings(
                serverUrl = normalizeServerUrl(prefs[Keys.SERVER_URL] ?: DEFAULT_SERVER_URL),
                themeMode = parseThemeMode(prefs[Keys.THEME_MODE]),
                lastSessionId = prefs[Keys.LAST_SESSION_ID]?.takeIf { it.isNotBlank() }
            )
        }

    val serverUrl: Flow<String> = settings.map { it.serverUrl }
    val themeMode: Flow<ThemeMode> = settings.map { it.themeMode }
    val lastSessionId: Flow<String?> = settings.map { it.lastSessionId }

    /** 读取一次当前配置。 */
    suspend fun current(): AppSettings = settings.first()

    suspend fun setServerUrl(url: String) {
        val normalized = normalizeServerUrl(url)
        dataStore.edit { prefs -> prefs[Keys.SERVER_URL] = normalized }
    }

    suspend fun setThemeMode(mode: ThemeMode) {
        dataStore.edit { prefs -> prefs[Keys.THEME_MODE] = mode.name }
    }

    suspend fun setLastSessionId(sessionId: String?) {
        dataStore.edit { prefs ->
            if (sessionId.isNullOrBlank()) {
                prefs.remove(Keys.LAST_SESSION_ID)
            } else {
                prefs[Keys.LAST_SESSION_ID] = sessionId
            }
        }
    }

    companion object {
        const val DEFAULT_SERVER_URL = "https://ryan406.online/xiaoyuan"

        /** 去除首尾空白与末尾斜杠；空白输入回退默认地址。 */
        fun normalizeServerUrl(raw: String): String {
            val trimmed = raw.trim()
            return if (trimmed.isEmpty()) DEFAULT_SERVER_URL else ApiClientFactory.normalizeBaseUrl(trimmed)
        }

        private fun parseThemeMode(raw: String?): ThemeMode =
            if (raw == null) {
                ThemeMode.SYSTEM
            } else {
                runCatching { ThemeMode.valueOf(raw) }.getOrDefault(ThemeMode.SYSTEM)
            }
    }
}
