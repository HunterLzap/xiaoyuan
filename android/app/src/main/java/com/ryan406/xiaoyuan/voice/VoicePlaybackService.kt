package com.ryan406.xiaoyuan.voice

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.os.Build
import android.os.IBinder
import com.ryan406.xiaoyuan.MainActivity

/**
 * 语音播放前台保活控制器。
 *
 * 播放协调方（[VoiceTurnClient]）在语音回复开始/结束播放时分别调用 [begin] / [finish]。
 */
interface PlaybackForegroundController {
    fun begin(sessionId: String?, turnId: String?)
    fun finish()
}

/**
 * `mediaPlayback` 类型前台服务：语音回复播放期间在切后台 / 锁屏时保活进程，播完后自动停止。
 *
 * - Android 8.0+ 使用低打扰静音通知渠道（无声音、无震动）。
 * - Android 10+ 以 `FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK` 启动前台通知。
 * - 通知栏常驻「小圆语音回复中」，带一个「停止」动作：点击后回调 [onStopRequested]
 *   （用于停播与调用停止接口）并结束本服务。
 *
 * 注意：文案严格不含任何技术术语。`AndroidManifest.xml` 的注册由集成方（Android-Core）完成，
 * 需声明 `android:foregroundServiceType="mediaPlayback"`。
 */
class VoicePlaybackService : Service() {

    private var inForeground: Boolean = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                ensureChannel()
                if (startForegroundCompat(buildNotification())) {
                    inForeground = true
                } else {
                    stopSelf()
                }
            }
            ACTION_STOP -> {
                // 若通过 startForegroundService 启动且尚未调用 startForeground，先满足前台契约再退出
                if (!inForeground) {
                    ensureChannel()
                    inForeground = startForegroundCompat(buildNotification())
                }
                try {
                    onStopRequested?.invoke()
                } catch (_: Exception) {
                    // 回调异常不应阻止服务结束
                }
                stopForegroundCompat()
                stopSelf()
            }
            else -> {
                if (!inForeground) {
                    ensureChannel()
                    inForeground = startForegroundCompat(buildNotification())
                }
                stopForegroundCompat()
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        stopForegroundCompat()
        super.onDestroy()
    }

    private fun startForegroundCompat(notification: Notification): Boolean = try {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        true
    } catch (_: Exception) {
        // Android 12-15 后台启动受限或缺少前台权限时静默降级，避免崩溃
        false
    }

    private fun stopForegroundCompat() {
        inForeground = false
        try {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } catch (_: Exception) {
            // 未进入前台时忽略
        }
    }

    private fun ensureChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        if (manager.getNotificationChannel(CHANNEL_ID) != null) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "语音回复",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = ""
            setSound(null, null)
            enableVibration(false)
            setShowBadge(false)
        }
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPendingIntent = PendingIntent.getActivity(
            this,
            REQUEST_OPEN,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stopIntent = Intent(this, VoicePlaybackService::class.java).apply { action = ACTION_STOP }
        val stopPendingIntent = PendingIntent.getService(
            this,
            REQUEST_STOP,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val builder = Notification.Builder(this, CHANNEL_ID)

        return builder
            .setContentTitle("小圆语音回复中")
            .setContentIntent(openPendingIntent)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .addAction(
                Notification.Action.Builder(
                    Icon.createWithResource(this, android.R.drawable.ic_media_pause),
                    "停止",
                    stopPendingIntent,
                ).build(),
            )
            .build()
    }

    companion object {
        const val ACTION_START = "com.ryan406.xiaoyuan.voice.action.START_PLAYBACK"
        const val ACTION_FINISH = "com.ryan406.xiaoyuan.voice.action.FINISH_PLAYBACK"
        const val ACTION_STOP = "com.ryan406.xiaoyuan.voice.action.STOP_PLAYBACK"

        const val EXTRA_SESSION_ID = "com.ryan406.xiaoyuan.voice.extra.SESSION_ID"
        const val EXTRA_TURN_ID = "com.ryan406.xiaoyuan.voice.extra.TURN_ID"

        private const val CHANNEL_ID = "xiaoyuan_voice_playback"
        private const val NOTIFICATION_ID = 4101
        private const val REQUEST_STOP = 4102
        private const val REQUEST_OPEN = 4103

        /** 通知栏「停止」被点击时的回调（由上层注入，用于立即停播/打断）。 */
        @Volatile
        var onStopRequested: (() -> Unit)? = null

        /** 构造一个供 [VoiceTurnClient.setPlaybackController] 使用的控制器。 */
        fun controller(context: Context): PlaybackForegroundController {
            val appContext = context.applicationContext
            return object : PlaybackForegroundController {
                override fun begin(sessionId: String?, turnId: String?) {
                    start(appContext, sessionId, turnId)
                }

                override fun finish() {
                    finishPlayback(appContext)
                }
            }
        }

        /** 开始前台保活（进入语音回复播放阶段）。 */
        fun start(context: Context, sessionId: String?, turnId: String?) {
            val intent = Intent(context, VoicePlaybackService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_SESSION_ID, sessionId)
                putExtra(EXTRA_TURN_ID, turnId)
            }
            try {
                context.startForegroundService(intent)
            } catch (_: Exception) {
                // 前台服务受限时静默失败，不打断播放
            }
        }

        /** 播放结束：直接 stopService（前后台均安全，避免 Android 8–15 后台 startService 抛异常或 FGS 超时崩溃）。 */
        fun finishPlayback(context: Context) {
            try {
                context.stopService(Intent(context, VoicePlaybackService::class.java))
            } catch (_: Exception) {
                // ignore
            }
        }
    }
}
