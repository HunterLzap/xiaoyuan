package com.ryan406.xiaoyuan.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * [PcmRecorder] 纯逻辑单元测试：分片偶数对齐且 <= 16384、WAV 44 字节标准头。
 * 不触碰 AudioRecord（仅调用 companion 中的纯函数）。
 */
class PcmFramesTest {

    @Test
    fun `max frame bytes is 16384`() {
        assertEquals(16384, PcmRecorder.MAX_FRAME_BYTES)
    }

    @Test
    fun `normalize frame bytes always even within 2 and 16384`() {
        assertEquals(16384, PcmRecorder.normalizeFrameBytes(16385))
        assertEquals(2, PcmRecorder.normalizeFrameBytes(1))
        assertEquals(3200, PcmRecorder.normalizeFrameBytes(3200))
        assertEquals(16382, PcmRecorder.normalizeFrameBytes(16383))
    }

    @Test
    fun `split frames are even and never exceed limit and cover data`() {
        val data = ByteArray(40000) { (it % 128).toByte() }
        val frames = PcmRecorder.splitFrames(data, 16384)
        var total = 0
        for (f in frames) {
            assertTrue("分片必须可为空？实际 ${f.size}", f.isNotEmpty())
            assertTrue("偶数长度: ${f.size}", f.size % 2 == 0)
            assertTrue("<= 16384: ${f.size}", f.size <= 16384)
            total += f.size
        }
        assertEquals(40000, total)
        assertEquals(listOf(16384, 16384, 7232), frames.map { it.size })
    }

    @Test
    fun `split frames drops trailing odd byte`() {
        val data = ByteArray(40001)
        val frames = PcmRecorder.splitFrames(data, 16384)
        assertEquals(40000, frames.sumOf { it.size })
    }

    @Test
    fun `encode wav produces standard 44 byte header`() {
        val pcm = ByteArray(100) { it.toByte() }
        val wav = PcmRecorder.encodeWav(pcm, sampleRate = 16000, channels = 1)
        assertEquals(44 + 100, wav.size)

        // 'RIFF'
        assertEquals("RIFF", String(wav, 0, 4, Charsets.US_ASCII))
        // 'WAVE'
        assertEquals("WAVE", String(wav, 8, 4, Charsets.US_ASCII))
        // 'fmt '
        assertEquals("fmt ", String(wav, 12, 4, Charsets.US_ASCII))
        // 'data'
        assertEquals("data", String(wav, 36, 4, Charsets.US_ASCII))

        val buf = ByteBuffer.wrap(wav).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(36 + 100, buf.getInt(4))          // ChunkSize
        assertEquals(16, buf.getInt(16))               // Subchunk1Size
        assertEquals(1.toShort(), buf.getShort(20))    // AudioFormat = PCM
        assertEquals(1.toShort(), buf.getShort(22))    // Channels
        assertEquals(16000, buf.getInt(24))            // SampleRate
        assertEquals(16000 * 2, buf.getInt(28))        // ByteRate = rate*channels*2
        assertEquals(2.toShort(), buf.getShort(32))    // BlockAlign
        assertEquals(16.toShort(), buf.getShort(34))   // BitsPerSample
        assertEquals(100, buf.getInt(40))              // Subchunk2Size (data)
        // PCM 负载逐字节一致
        assertTrue(pcm.contentEquals(wav.copyOfRange(44, 44 + 100)))
    }
}
