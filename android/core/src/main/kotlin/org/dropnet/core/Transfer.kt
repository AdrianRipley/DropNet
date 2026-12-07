// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.nio.ByteBuffer

data class Fragment(val transferId: Int, val index: Int, val count: Int, val payload: ByteArray, val version: Int = 1)
data class CompletedFrame(val transferId: Int, val bytes: ByteArray)

/** ATT-value framing, independent of an Android Bluetooth implementation. */
object FragmentCodec {
    const val HEADER_BYTES = 12
    const val MAX_FRAME_BYTES = 1024
    const val MAX_FRAGMENTS = 128
    const val MAX_VALUE_BYTES = 512
    private const val MAGIC = 0x4446 // DF

    const val V2_TAG = 0xF2
    const val V2_HEADER_BYTES = 5 // tag, u16 transferId, u8 index, u8 count

    /** Usable ATT value bytes for a negotiated ATT MTU: min(MTU-3, 512). */
    fun valueBytesForMtu(mtu: Int): Int {
        require(mtu >= 23) { "ATT MTU must be >= 23" }
        return minOf(mtu - 3, MAX_VALUE_BYTES)
    }

    /** v1 (default, 12-byte header) or v2 (5-byte header, transferId 0..65535). */
    fun fragment(frame: ByteArray, transferId: Int, maxValueBytes: Int = 20, version: Int = WireVersion.V1): List<ByteArray> {
        val header = when (version) {
            WireVersion.V1 -> HEADER_BYTES
            WireVersion.V2 -> V2_HEADER_BYTES
            else -> throw IllegalArgumentException("Unsupported wire version")
        }
        require(frame.size in 1..MAX_FRAME_BYTES) { "Frame exceeds transport limit" }
        require(maxValueBytes in header + 1..MAX_VALUE_BYTES) { "Invalid ATT value size" }
        require(version == WireVersion.V1 || transferId in 0..65535) { "v2 transfer id must fit 16 bits" }
        val chunkSize = maxValueBytes - header
        val count = (frame.size + chunkSize - 1) / chunkSize
        require(count <= MAX_FRAGMENTS) { "Too many fragments for negotiated value size" }
        return List(count) { index ->
            val first = index * chunkSize
            val last = minOf(frame.size, first + chunkSize)
            ByteBuffer.allocate(header + last - first).apply {
                if (version == WireVersion.V1) {
                    putShort(MAGIC.toShort())
                    put(1.toByte())
                    put(0.toByte())
                    putInt(transferId)
                    putShort(index.toShort())
                    putShort(count.toShort())
                } else {
                    put(V2_TAG.toByte())
                    putShort(transferId.toShort())
                    put(index.toByte())
                    put(count.toByte())
                }
                put(frame, first, last - first)
            }.array()
        }
    }

    fun decode(value: ByteArray): Fragment {
        require(value.isNotEmpty() && value.size <= MAX_VALUE_BYTES) { "Invalid fragment length" }
        val buffer = ByteBuffer.wrap(value)
        val version: Int
        val transferId: Int
        val index: Int
        val count: Int
        if ((value[0].toInt() and 255) == V2_TAG) {
            require(value.size >= V2_HEADER_BYTES + 1) { "Invalid fragment length" }
            buffer.get()
            version = WireVersion.V2
            transferId = buffer.short.toInt() and 65535
            index = buffer.get().toInt() and 255
            count = buffer.get().toInt() and 255
        } else {
            require(value.size >= HEADER_BYTES + 1) { "Invalid fragment length" }
            require((buffer.short.toInt() and 65535) == MAGIC && buffer.get().toInt() == 1 && buffer.get().toInt() == 0) {
                "Unsupported fragment header"
            }
            version = WireVersion.V1
            transferId = buffer.int
            index = buffer.short.toInt() and 65535
            count = buffer.short.toInt() and 65535
        }
        require(count in 1..MAX_FRAGMENTS && index < count) { "Invalid fragment index/count" }
        return Fragment(transferId, index, count, ByteArray(buffer.remaining()).also { buffer.get(it) }, version)
    }
}

/** Bounded incomplete frames. Use a monotonic clock, not UTC timestamps. */
class Reassembler(
    private val maxTransfers: Int = 8,
    private val maxPerPeer: Int = 2,
    private val timeoutMillis: Long = 10000,
) {
    private data class Key(val peer: String, val id: Int, val version: Int)
    private data class Assembly(val started: Long, val parts: Array<ByteArray?>, var size: Int = 0)
    private val assemblies = LinkedHashMap<Key, Assembly>()
    private var lastNow = 0L

    init {
        require(maxTransfers in 1..32 && maxPerPeer in 1..maxTransfers)
        require(timeoutMillis in 1..60000)
    }

    val activeTransfers: Int get() = assemblies.size
    val bufferedBytes: Int get() = assemblies.values.sumOf { it.size }

    fun expire(nowMillis: Long) {
        require(nowMillis >= lastNow) { "Reassembly clock moved backwards" }
        lastNow = nowMillis
        assemblies.entries.removeAll { nowMillis - it.value.started >= timeoutMillis }
    }

    fun clearPeer(peer: String) {
        assemblies.keys.removeAll { it.peer == peer }
    }

    fun clear() = assemblies.clear()

    fun accept(peer: String, fragment: ByteArray, nowMillis: Long): CompletedFrame? {
        require(peer.isNotEmpty() && peer.length <= 128) { "Invalid transport peer" }
        expire(nowMillis)
        val parsed = FragmentCodec.decode(fragment)
        val key = Key(peer, parsed.transferId, parsed.version)
        var assembly = assemblies[key]
        if (assembly == null) {
            require(assemblies.size < maxTransfers) { "Reassembly capacity reached" }
            require(assemblies.keys.count { it.peer == peer } < maxPerPeer) { "Peer reassembly capacity reached" }
            assembly = Assembly(nowMillis, arrayOfNulls(parsed.count))
            assemblies[key] = assembly
        }
        if (assembly.parts.size != parsed.count) {
            assemblies.remove(key)
            throw IllegalArgumentException("Conflicting fragment count")
        }
        val existing = assembly.parts[parsed.index]
        if (existing != null) {
            if (!existing.contentEquals(parsed.payload)) {
                assemblies.remove(key)
                throw IllegalArgumentException("Conflicting duplicate fragment")
            }
            return null // Duplicate does not extend the fixed expiry.
        }
        if (assembly.size + parsed.payload.size > FragmentCodec.MAX_FRAME_BYTES) {
            assemblies.remove(key)
            throw IllegalArgumentException("Reassembled frame too large")
        }
        assembly.parts[parsed.index] = parsed.payload
        assembly.size += parsed.payload.size
        if (assembly.parts.any { it == null }) return null
        val completed = ByteArray(assembly.size)
        var offset = 0
        assembly.parts.forEach { part ->
            part!!.copyInto(completed, offset)
            offset += part.size
        }
        assemblies.remove(key)
        return CompletedFrame(parsed.transferId, completed)
    }
}

/**
 * Bounded whole-frame retry after missing application ACK. The caller must pace
 * fragments via GATT callbacks and match the ACK's message UUID before acknowledge.
 * Link write/notification success alone is not a persistence or delivery ACK.
 */
class BoundedTransfer(
    frame: ByteArray,
    val transferId: Int,
    maxValueBytes: Int = 20,
    private val maxAttempts: Int = 2,
    private val ackTimeoutMillis: Long = 3000,
    private val lifetimeMillis: Long = 15000,
    fragmentVersion: Int = WireVersion.V1,
) {
    private val fragments = FragmentCodec.fragment(frame.copyOf(), transferId, maxValueBytes, fragmentVersion)
    private var started: Long? = null
    private var lastAttempt = 0L
    private var lastNow = 0L
    var attempts = 0
        private set
    var finished = false
        private set
    var succeeded = false
        private set

    init {
        require(maxAttempts in 1..3)
        require(ackTimeoutMillis in 1..30000)
        require(lifetimeMillis in ackTimeoutMillis..60000)
    }

    fun start(nowMillis: Long): List<ByteArray> {
        require(started == null && !finished) { "Transfer already started" }
        require(nowMillis >= 0) { "Negative monotonic time" }
        started = nowMillis
        lastNow = nowMillis
        return attempt(nowMillis)
    }

    private fun attempt(nowMillis: Long): List<ByteArray> {
        lastAttempt = nowMillis
        attempts++
        return fragments.map { it.copyOf() }
    }

    /** Check lifetime on every tick, even when the caller cannot queue a retry. */
    fun poll(nowMillis: Long, allowRetry: Boolean = true): List<ByteArray> {
        val first = checkNotNull(started) { "Transfer has not started" }
        require(nowMillis >= lastNow) { "Transfer clock moved backwards" }
        lastNow = nowMillis
        if (finished) return emptyList()
        if (nowMillis - first >= lifetimeMillis) {
            finished = true
            return emptyList()
        }
        if (!allowRetry) return emptyList()
        if (nowMillis - lastAttempt < ackTimeoutMillis) return emptyList()
        if (attempts >= maxAttempts) {
            finished = true
            return emptyList()
        }
        return attempt(nowMillis)
    }

    /** Caller validates and matches an application ACK to this message first. */
    fun acknowledge(nowMillis: Long) {
        val first = started ?: return
        require(nowMillis >= lastNow) { "Transfer clock moved backwards" }
        lastNow = nowMillis
        if (nowMillis - first >= lifetimeMillis ||
            (attempts >= maxAttempts && nowMillis - lastAttempt >= ackTimeoutMillis)) {
            finished = true
        }
        if (!finished) {
            succeeded = true
            finished = true
        }
    }

    fun reject() {
        finished = true
    }
}
