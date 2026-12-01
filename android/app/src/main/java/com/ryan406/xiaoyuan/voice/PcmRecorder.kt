package com.ryan406.xiaoyuan.voice

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

/**
 * 对讲机（按住说话）录音器。
 *
 * 采集参数固定：**16000 Hz / 单声道 / 16-bit PCM**，优先使用 [MediaRecorder.AudioSource.VOICE_COMMUNICATION]
 * 音源（经系统回声消除通路），构造前做 RECORD_AUDIO 权限检查，停止/释放安全且幂等。
 *
 * 对外按片发射 PCM：每一片长度 **严格保证为偶数（2 字节对齐）且 <= 16384 字节**。
 * 底层若读回奇数长度，会按偶数边界截断；若超过上限，会按 [MAX_FRAME_BYTES] 切分。
 *
 * 同时用 [amplitude] 暴露归一化实时音量（0f..1f，RMS / 32768），供 UI 按住说话波形动画使用。
 */
class PcmRecorder(
    private val context: Context,
    private val sampleRate: Int = SAMPLE_RATE,
    private val audioSource: Int = MediaRecorder.AudioSource.VOICE_COMMUNICATION,
    frameBytes: Int = DEFAULT_FRAME_BYTES,
) {

    private val targetFrameBytes: Int = normalizeFrameBytes(frameBytes)
    private val minBufferSize: Int
        get() = AudioRecord.getMinBufferSize(sampleRate, CHANNEL_IN_MONO, ENCODING_PCM_16BIT)

    private val _amplitude = MutableStateFlow(0f)

    /** 归一化实时音量振幅，范围 0f..1f。 */
    val amplitude: StateFlow<Float> = _amplitude.asStateFlow()

    private val _isRecording = MutableStateFlow(false)

    /** 当前是否正在采集。 */
    val isRecording: StateFlow<Boolean> = _isRecording.asStateFlow()

    private val frameLock = Any()

    @Volatile
    private var running: Boolean = false

    private var audioRecord: AudioRecord? = null
    private var recordThread: Thread? = null

    /**
     * 开始采集。返回是否成功启动（无权限 / 初始化失败返回 false）。
     * [onFrame] 在后台采集线程回调，每次一个偶数长度、<= 16384 字节的 PCM 分片。
     *
     * 已在本方法内联前置校验 `RECORD_AUDIO` 权限；`@SuppressLint("MissingPermission")`
     * 仅用于告知 Lint 该检查存在（其静态分析不穿透 try/catch 包裹的 `AudioRecord.Builder()`）。
     */
    @SuppressLint("MissingPermission")
    fun start(onFrame: (ByteArray) -> Unit): Boolean {
        if (running) return false
        if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            return false
        }

        val minBuf = minBufferSize
        if (minBuf <= 0) return false
        val bufferSize = maxOf(minBuf, targetFrameBytes * 2)

        val format = AudioFormat.Builder()
            .setSampleRate(sampleRate)
            .setChannelMask(CHANNEL_IN_MONO)
            .setEncoding(ENCODING_PCM_16BIT)
            .build()

        val record = try {
            AudioRecord.Builder()
                .setAudioSource(audioSource)
                .setAudioFormat(format)
                .setBufferSizeInBytes(bufferSize)
                .build()
        } catch (_: Exception) {
            null
        } ?: return false

        if (record.state != AudioRecord.STATE_INITIALIZED) {
            safeRelease(record)
            return false
        }

        val started = try {
            record.startRecording()
            record.recordingState == AudioRecord.RECORDSTATE_RECORDING
        } catch (_: Exception) {
            false
        }
        if (!started) {
            safeRelease(record)
            return false
        }

        audioRecord = record
        running = true
        _isRecording.value = true

        val thread = Thread({ readLoop(record, onFrame) }, "XiaoyuanPcmRecorder").apply {
            isDaemon = true
        }
        synchronized(frameLock) { recordThread = thread }
        thread.start()
        return true
    }

    /** 停止采集并释放底层 AudioRecord（幂等，可安全重复调用）。 */
    fun stop() {
        val wasRunning = running
        running = false
        val record = audioRecord
        audioRecord = null

        try {
            record?.stop()
        } catch (_: Exception) {
            // 已停止或未初始化，忽略
        }

        val thread = synchronized(frameLock) {
            recordThread.also { recordThread = null }
        }
        if (wasRunning && thread != null && thread !== Thread.currentThread()) {
            try {
                thread.join(500)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            }
        }

        safeRelease(record)
        _isRecording.value = false
        _amplitude.value = 0f
    }

    /** 释放资源，等价于 [stop]。 */
    fun release() = stop()

    private fun readLoop(record: AudioRecord, onFrame: (ByteArray) -> Unit) {
        val buffer = ByteArray(targetFrameBytes)
        try {
            while (running) {
                val read = try {
                    record.read(buffer, 0, buffer.size)
                } catch (_: Exception) {
                    -1
                }
                if (read <= 0) {
                    if (read < 0) break
                    continue
                }
                // 截断到偶数边界，保证 2 字节对齐
                val evenLength = read and 1.inv()
                if (evenLength <= 0) continue

                var offset = 0
                while (offset < evenLength && running) {
                    var length = minOf(MAX_FRAME_BYTES, evenLength - offset)
                    length = length and 1.inv()
                    if (length <= 0) break
                    val frame = buffer.copyOfRange(offset, offset + length)
                    _amplitude.value = computeAmplitude(frame)
                    try {
                        onFrame(frame)
                    } catch (_: Exception) {
                        // 单帧回调异常不应中断采集
                    }
                    offset += length
                }
            }
        } finally {
            _amplitude.value = 0f
        }
    }

    private fun safeRelease(record: AudioRecord?) {
        if (record == null) return
        try {
            if (record.recordingState == AudioRecord.RECORDSTATE_RECORDING) record.stop()
        } catch (_: Exception) {
            // ignore
        }
        try {
            record.release()
        } catch (_: Exception) {
            // ignore
        }
    }

    private fun computeAmplitude(pcm: ByteArray): Float {
        val samples = pcm.size / 2
        if (samples <= 0) return 0f
        var sumSquares = 0.0
        var i = 0
        while (i + 1 < pcm.size) {
            val low = pcm[i].toInt() and 0xFF
            val high = pcm[i + 1].toInt() shl 8
            val sample = (low or high).toShort().toInt()
            sumSquares += sample.toDouble() * sample.toDouble()
            i += 2
        }
        val rms = sqrt(sumSquares / samples)
        return (rms / 32768.0).toFloat().coerceIn(0f, 1f)
    }

    companion object {
        const val SAMPLE_RATE: Int = 16000
        const val CHANNEL_IN_MONO: Int = AudioFormat.CHANNEL_IN_MONO
        const val ENCODING_PCM_16BIT: Int = AudioFormat.ENCODING_PCM_16BIT

        /** 单个上行分片硬上限（字节）。 */
        const val MAX_FRAME_BYTES: Int = 16384

        /** 默认分片大小：约 100ms（16kHz / 16bit 单声道 = 3200 字节）。 */
        const val DEFAULT_FRAME_BYTES: Int = 3200

        private const val WAV_HEADER_BYTES = 44

        /** 规范分片大小：落在 2..16384 且为偶数。 */
        fun normalizeFrameBytes(requested: Int): Int {
            val capped = requested.coerceIn(2, MAX_FRAME_BYTES)
            return capped and 1.inv()
        }

        /**
         * 将任意 PCM 按 [maxBytes]（对称、偶数、<= 16384）切分为若干偶数长度分片。
         * 主要用于测试与非常规数据源的对齐兜底。
         */
        fun splitFrames(pcm: ByteArray, maxBytes: Int = MAX_FRAME_BYTES): List<ByteArray> {
            val limit = normalizeFrameBytes(maxBytes)
            val evenLength = pcm.size and 1.inv()
            if (evenLength <= 0) return emptyList()
            val frames = ArrayList<ByteArray>((evenLength + limit - 1) / limit)
            var offset = 0
            while (offset < evenLength) {
                var length = minOf(limit, evenLength - offset)
                length = length and 1.inv()
                if (length <= 0) break
                frames.add(pcm.copyOfRange(offset, offset + length))
                offset += length
            }
            return frames
        }

        /**
         * 为 16-bit PCM 数据加 44 字节标准 RIFF/WAVE 头。
         * 供分模型备用 [com.ryan406.xiaoyuan.voice.VoiceTurnClient] 的 `/api/voice/asr` 使用，亦便于单测校验。
         */
        fun encodeWav(
            pcmBytes: ByteArray,
            sampleRate: Int = SAMPLE_RATE,
            channels: Int = 1,
        ): ByteArray {
            val dataSize = pcmBytes.size
            val blockAlign = channels * 2
            val byteRate = sampleRate * blockAlign
            val buffer = ByteBuffer.allocate(WAV_HEADER_BYTES + dataSize).order(ByteOrder.LITTLE_ENDIAN)

            buffer.put('R'.code.toByte())
            buffer.put('I'.code.toByte())
            buffer.put('F'.code.toByte())
            buffer.put('F'.code.toByte())
            buffer.putInt(36 + dataSize) // ChunkSize
            buffer.put('W'.code.toByte())
            buffer.put('A'.code.toByte())
            buffer.put('V'.code.toByte())
            buffer.put('E'.code.toByte())
            buffer.put('f'.code.toByte())
            buffer.put('m'.code.toByte())
            buffer.put('t'.code.toByte())
            buffer.put(' '.code.toByte())
            buffer.putInt(16) // Subchunk1Size（PCM 固定 16）
            buffer.putShort(1) // AudioFormat = PCM
            buffer.putShort(channels.toShort())
            buffer.putInt(sampleRate)
            buffer.putInt(byteRate)
            buffer.putShort(blockAlign.toShort())
            buffer.putShort(16) // BitsPerSample
            buffer.put('d'.code.toByte())
            buffer.put('a'.code.toByte())
            buffer.put('t'.code.toByte())
            buffer.put('a'.code.toByte())
            buffer.putInt(dataSize) // Subchunk2Size
            buffer.put(pcmBytes)
            return buffer.array()
        }
    }
}
