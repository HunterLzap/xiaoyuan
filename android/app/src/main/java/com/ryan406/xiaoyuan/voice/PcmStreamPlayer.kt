package com.ryan406.xiaoyuan.voice

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.LinkedBlockingQueue

/**
 * 流式 PCM 播放器。
 *
 * 播放参数固定：**24000 Hz / 单声道 / 16-bit PCM / MODE_STREAM**，
 * AudioAttributes 为 `USAGE_MEDIA` + `CONTENT_TYPE_SPEECH`。
 *
 * 内部用单线程消费 [LinkedBlockingQueue] 顺序写入解码后的 PCM 块；
 * [isPlaying] 暴露播放活跃状态，[onPlaybackCompleted] 在队列自然播完时回调。
 * [stopAndFlush] 用于用户随时打断：立即 pause + flush、清空待播队列并重置状态。
 */
class PcmStreamPlayer(
    private val sampleRate: Int = SAMPLE_RATE,
    private val channelMask: Int = CHANNEL_OUT_MONO,
    private val encoding: Int = ENCODING_PCM_16BIT,
) {

    private val _isPlaying = MutableStateFlow(false)

    /** 是否有音频正在播放（队列非空或正在写入）。 */
    val isPlaying: StateFlow<Boolean> = _isPlaying.asStateFlow()

    /**
     * 队列自然播完（收到 [finish] 并写空）时回调；主动 [stopAndFlush] 打断不触发。
     * 回调运行在内部播放线程，请勿在此阻塞过久。
     */
    @Volatile
    var onPlaybackCompleted: (() -> Unit)? = null

    private val queue = LinkedBlockingQueue<ByteArray>()
    private val lock = Any()

    private var audioTrack: AudioTrack? = null
    private var worker: Thread? = null

    @Volatile
    private var manualStop: Boolean = false

    /** 送入一块 24kHz 16-bit 单声道 PCM（长度会被对齐到偶数）。 */
    fun enqueue(pcm: ByteArray) {
        if (pcm.isEmpty()) return
        val aligned = if (pcm.size and 1 == 0) pcm else pcm.copyOf(pcm.size - 1)
        if (aligned.isEmpty()) return
        synchronized(lock) {
            if (worker?.isAlive != true) {
                startWorkerLocked()
            }
            if (worker?.isAlive != true) return
            _isPlaying.value = true
            queue.put(aligned)
        }
    }

    /** 通知本回合音频已全部送入：当前队列写空后自然结束并回调 [onPlaybackCompleted]。 */
    fun finish() {
        synchronized(lock) {
            if (worker?.isAlive != true) {
                _isPlaying.value = false
                return
            }
            queue.put(POISON)
        }
    }

    /** 立即打断：pause + flush、清空待播队列、释放 AudioTrack 并重置状态。 */
    fun stopAndFlush() {
        val workerThread: Thread?
        synchronized(lock) {
            manualStop = true
            queue.clear()
            try {
                audioTrack?.pause()
            } catch (_: Exception) {
                // ignore
            }
            try {
                audioTrack?.flush()
            } catch (_: Exception) {
                // ignore
            }
            workerThread = worker
            workerThread?.interrupt()
            queue.offer(POISON)
        }

        if (workerThread != null && workerThread !== Thread.currentThread()) {
            try {
                workerThread.join(400)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }

        synchronized(lock) {
            val track = audioTrack
            audioTrack = null
            worker = null
            if (track != null) {
                try {
                    track.stop()
                } catch (_: Exception) {
                    // ignore
                }
                try {
                    track.release()
                } catch (_: Exception) {
                    // ignore
                }
            }
            _isPlaying.value = false
        }
    }

    /** 释放资源，等价于 [stopAndFlush]。 */
    fun release() = stopAndFlush()

    private fun startWorkerLocked() {
        queue.clear()
        val track = createTrack()
        if (track == null) {
            _isPlaying.value = false
            return
        }
        audioTrack = track
        manualStop = false
        try {
            track.play()
        } catch (_: Exception) {
            // ignore
        }
        val thread = Thread({ runLoop(track) }, "XiaoyuanPcmPlayer").apply { isDaemon = true }
        worker = thread
        thread.start()
    }

    private fun runLoop(track: AudioTrack) {
        var completedNaturally = false
        try {
            while (true) {
                val chunk = queue.take()
                if (chunk === POISON || chunk.isEmpty()) {
                    completedNaturally = true
                    break
                }
                var offset = 0
                while (offset < chunk.size) {
                    val written = track.write(chunk, offset, chunk.size - offset, AudioTrack.WRITE_BLOCKING)
                    if (written <= 0) break
                    offset += written
                }
            }
        } catch (_: InterruptedException) {
            completedNaturally = false
        } finally {
            val notifyCompleted = completedNaturally && !manualStop
            synchronized(lock) {
                if (audioTrack === track) {
                    audioTrack = null
                    worker = null
                    try {
                        track.stop()
                    } catch (_: Exception) {
                        // ignore
                    }
                    try {
                        track.release()
                    } catch (_: Exception) {
                        // ignore
                    }
                    _isPlaying.value = false
                }
            }
            if (notifyCompleted) {
                try {
                    onPlaybackCompleted?.invoke()
                } catch (_: Exception) {
                    // 回调异常不影响播放线程
                }
            }
        }
    }

    private fun createTrack(): AudioTrack? {
        val minBuffer = AudioTrack.getMinBufferSize(sampleRate, channelMask, encoding)
        if (minBuffer <= 0) return null
        val bufferSize = maxOf(minBuffer * 2, sampleRate * 2)

        val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val format = AudioFormat.Builder()
            .setSampleRate(sampleRate)
            .setChannelMask(channelMask)
            .setEncoding(encoding)
            .build()

        return try {
            val track = AudioTrack.Builder()
                .setAudioAttributes(attributes)
                .setAudioFormat(format)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(bufferSize)
                .build()
            if (track.state == AudioTrack.STATE_INITIALIZED) {
                track
            } else {
                track.release()
                null
            }
        } catch (_: Exception) {
            null
        }
    }

    companion object {
        const val SAMPLE_RATE: Int = 24000
        const val CHANNEL_OUT_MONO: Int = AudioFormat.CHANNEL_OUT_MONO
        const val ENCODING_PCM_16BIT: Int = AudioFormat.ENCODING_PCM_16BIT

        private val POISON = ByteArray(0)
    }
}
