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

    private val lock = Any()

    private var activeQueue: LinkedBlockingQueue<ByteArray>? = null
    private var audioTrack: AudioTrack? = null
    private var drainingTrack: AudioTrack? = null
    private var worker: Thread? = null

    @Volatile
    private var manualStop: Boolean = false

    /** 送入一块 24kHz 16-bit 单声道 PCM（长度会被对齐到偶数）。 */
    fun enqueue(pcm: ByteArray) {
        if (pcm.isEmpty()) return
        val aligned = if (pcm.size and 1 == 0) pcm else pcm.copyOf(pcm.size - 1)
        if (aligned.isEmpty()) return
        synchronized(lock) {
            var q = activeQueue
            if (q == null || worker?.isAlive != true) {
                q = startWorkerLocked()
            }
            if (q == null) return
            _isPlaying.value = true
            q.put(aligned)
        }
    }

    /** 通知本回合音频已全部送入：当前队列写空并播完尾音后自然结束，回调 [onPlaybackCompleted]。 */
    fun finish() {
        synchronized(lock) {
            val q = activeQueue
            if (q == null || worker?.isAlive != true) {
                if (drainingTrack == null) _isPlaying.value = false
                return
            }
            q.put(POISON)
        }
    }

    /** 立即打断：pause + flush、清空待播队列、释放 AudioTrack 并重置状态。 */
    fun stopAndFlush() {
        val workerThread: Thread?
        val trackToAbort: AudioTrack?
        synchronized(lock) {
            manualStop = true
            val q = activeQueue
            activeQueue = null
            q?.clear()
            pauseAndFlushQuietly(audioTrack)
            trackToAbort = drainingTrack
            pauseAndFlushQuietly(trackToAbort)
            workerThread = worker
            workerThread?.interrupt()
            q?.offer(POISON)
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
            stopAndReleaseQuietly(track)
            if (drainingTrack === trackToAbort) {
                drainingTrack = null
            }
            if (trackToAbort != null && trackToAbort !== track) {
                stopAndReleaseQuietly(trackToAbort)
            }
            _isPlaying.value = false
        }
    }

    /** 释放资源，等价于 [stopAndFlush]。 */
    fun release() = stopAndFlush()

    private fun startWorkerLocked(): LinkedBlockingQueue<ByteArray>? {
        val track = createTrack()
        if (track == null) {
            _isPlaying.value = false
            return null
        }
        val sessionQueue = LinkedBlockingQueue<ByteArray>()
        activeQueue = sessionQueue
        audioTrack = track
        manualStop = false
        try {
            track.play()
        } catch (_: Exception) {
            // ignore
        }
        val thread = Thread({ runLoop(track, sessionQueue) }, "XiaoyuanPcmPlayer").apply { isDaemon = true }
        worker = thread
        thread.start()
        return sessionQueue
    }

    private fun runLoop(track: AudioTrack, sessionQueue: LinkedBlockingQueue<ByteArray>) {
        var completedNaturally = false
        var totalWrittenFrames = 0L
        try {
            while (true) {
                val chunk = sessionQueue.take()
                if (chunk === POISON || chunk.isEmpty()) {
                    var shouldExit = true
                    synchronized(lock) {
                        if (!manualStop && activeQueue === sessionQueue && sessionQueue.isNotEmpty()) {
                            shouldExit = false
                        } else if (activeQueue === sessionQueue) {
                            activeQueue = null
                            if (audioTrack === track) {
                                audioTrack = null
                                worker = null
                            }
                            if (!manualStop) {
                                drainingTrack = track
                            }
                        }
                    }
                    if (!shouldExit) continue
                    completedNaturally = !manualStop
                    break
                }
                var offset = 0
                while (offset < chunk.size && !manualStop) {
                    val written = track.write(chunk, offset, chunk.size - offset, AudioTrack.WRITE_BLOCKING)
                    if (written <= 0) break
                    offset += written
                    totalWrittenFrames += (written / 2).toLong()
                }
            }
        } catch (_: InterruptedException) {
            completedNaturally = false
        } finally {
            val shouldDrain = completedNaturally && !manualStop && totalWrittenFrames > 0L
            if (shouldDrain) {
                drainBeforeRelease(track, totalWrittenFrames)
            }
            val notifyCompleted: Boolean
            synchronized(lock) {
                if (activeQueue === sessionQueue) {
                    activeQueue = null
                }
                if (audioTrack === track) {
                    audioTrack = null
                    worker = null
                }
                if (drainingTrack === track) {
                    drainingTrack = null
                }
                stopAndReleaseQuietly(track)
                val hasNextSession = activeQueue != null
                if (!hasNextSession) {
                    _isPlaying.value = false
                }
                notifyCompleted = completedNaturally && !manualStop && !hasNextSession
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

    /**
     * 在 `MODE_STREAM` 下先调用 `stop()` 排空硬件环形缓冲，等待播放头追上已写入帧数再 `release()`，
     * 避免截断最后 ~0.5–1s 尾音；若期间被用户打断或播放头停滞超过 250ms 则立即退出。
     */
    private fun drainBeforeRelease(track: AudioTrack, totalWrittenFrames: Long) {
        try {
            track.stop()
        } catch (_: Exception) {
            return
        }
        val maxWaitMs = minOf(2000L, (totalWrittenFrames * 1000L / sampleRate.coerceAtLeast(1)) + 300L)
        val deadline = System.currentTimeMillis() + maxWaitMs
        var lastHead = -1L
        var lastAdvanceAt = System.currentTimeMillis()
        while (!manualStop && !Thread.currentThread().isInterrupted) {
            val head = try {
                track.playbackHeadPosition.toLong() and 0xFFFFFFFFL
            } catch (_: Exception) {
                break
            }
            if (head >= totalWrittenFrames) break
            val now = System.currentTimeMillis()
            if (now >= deadline) break
            if (head != lastHead) {
                lastHead = head
                lastAdvanceAt = now
            } else if (now - lastAdvanceAt >= 250L) {
                break
            }
            try {
                Thread.sleep(20)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                break
            }
        }
    }

    private fun pauseAndFlushQuietly(track: AudioTrack?) {
        if (track == null) return
        try {
            track.pause()
        } catch (_: Exception) {
            // ignore
        }
        try {
            track.flush()
        } catch (_: Exception) {
            // ignore
        }
    }

    private fun stopAndReleaseQuietly(track: AudioTrack?) {
        if (track == null) return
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
