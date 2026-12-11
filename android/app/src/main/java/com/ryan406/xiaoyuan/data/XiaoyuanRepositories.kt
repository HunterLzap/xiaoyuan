package com.ryan406.xiaoyuan.data

import com.ryan406.xiaoyuan.core.config.AppPreferences
import com.ryan406.xiaoyuan.data.repository.BaseUrlProvider
import com.ryan406.xiaoyuan.data.repository.ChatRepository
import com.ryan406.xiaoyuan.data.repository.DeviceRepository
import com.ryan406.xiaoyuan.data.repository.HttpSupport
import com.ryan406.xiaoyuan.data.repository.InsightRepository
import com.ryan406.xiaoyuan.data.repository.KnowledgeRepository
import com.ryan406.xiaoyuan.data.repository.SessionRepository
import com.ryan406.xiaoyuan.data.repository.SettingsRepository
import kotlinx.coroutines.flow.first

/**
 * 数据层聚合入口：一次性装配 6 个仓库，共享同一 OkHttp 传输与 BaseUrl。
 *
 * BaseUrl 以挂起方式动态读取，便于设置页修改服务器地址后即时生效。
 */
class XiaoyuanRepositories private constructor(private val http: HttpSupport) {

    val chat: ChatRepository = ChatRepository(http)
    val sessions: SessionRepository = SessionRepository(http)
    val insights: InsightRepository = InsightRepository(http)
    val knowledge: KnowledgeRepository = KnowledgeRepository(http)
    val devices: DeviceRepository = DeviceRepository(http)
    val settings: SettingsRepository = SettingsRepository(http)

    companion object {
        fun create(baseUrlProvider: BaseUrlProvider): XiaoyuanRepositories =
            XiaoyuanRepositories(HttpSupport(baseUrlProvider = baseUrlProvider))

        /** 以 [AppPreferences] 的 serverUrl 作为动态 BaseUrl。 */
        fun fromPreferences(preferences: AppPreferences): XiaoyuanRepositories = create(
            object : BaseUrlProvider {
                override suspend fun baseUrl(): String = preferences.serverUrl.first()
            },
        )
    }
}
