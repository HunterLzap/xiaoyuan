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

/** 应用级持久配置快照。 */
data class AppSettings(
    val serverUrl: String,
    val lastSessionId: String?,
)

private val Context.appPreferencesDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "app_preferences",
)

/**
 * 基于 DataStore 的应用偏好存储（仅保留服务器地址与上次语音会话 ID）。
 */
class AppPreferences(private val context: Context) {

    private object Keys {
        val SERVER_URL = stringPreferencesKey("server_url")
        val LAST_SESSION_ID = stringPreferencesKey("last_session_id")
    }

    private val dataStore: DataStore<Preferences>
        get() = context.appPreferencesDataStore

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
                lastSessionId = prefs[Keys.LAST_SESSION_ID]?.takeIf { it.isNotBlank() },
            )
        }

    val serverUrl: Flow<String> = settings.map { it.serverUrl }
    val lastSessionId: Flow<String?> = settings.map { it.lastSessionId }

    suspend fun current(): AppSettings = settings.first()

    suspend fun setServerUrl(url: String) {
        val normalized = normalizeServerUrl(url)
        dataStore.edit { prefs -> prefs[Keys.SERVER_URL] = normalized }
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
    }
}
