// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.UUID
import java.util.zip.DataFormatException
import java.util.zip.Deflater
import java.util.zip.Inflater

/**
 * Compact wire v2 (2026-12-07). v1 frames (DNDT, DNCS, DF) stay frozen and decodable;
 * senders use v2 only after [WireVersion.negotiate] finds it in both capability sets.
 * Every v2 frame starts with a tag byte (0xD2 DATA, 0xC2 summary, 0xC3 digest,
 * 0xF2 fragment) that no v1 frame can start with. Byte-identical to
 * simulator/dropnet/wire.py; shared vectors in test resources wire_v2_vectors.txt.
 */
object WireVersion {
    const val V1 = 1
    const val V2 = 2
    /** v3 = v2 framing plus sealed DATA ([SealedFrame]); see Sealed.kt. */
    const val V3 = 3
    /** Plaintext-only default set (unchanged); nodes with an identity pass [WITH_SEALED]. */
    val SUPPORTED: Set<Int> = setOf(V1, V2)
    val WITH_SEALED: Set<Int> = setOf(V1, V2, V3)
    /** Every version this code can speak; negotiation still needs both local and peer sets. */
    val KNOWN: Set<Int> = WITH_SEALED

    /** Highest common version; a peer that advertised nothing is treated as v1-only. */
    fun negotiate(local: Set<Int>, peer: Set<Int>?): Int {
        val common = local intersect (if (peer.isNullOrEmpty()) setOf(V1) else peer) intersect KNOWN
        require(common.isNotEmpty()) { "No common wire version" }
        return common.max()
    }
}

/** Canonical unsigned LEB128, at most 9 bytes (values 0..2^63-1). */
object Varint {
    const val MAX_BYTES = 9

    fun encode(value: Long): ByteArray {
        require(value >= 0) { "Varint out of range" }
        val out = ByteArrayOutputStream(MAX_BYTES)
        var v = value
        while (true) {
            val b = (v and 0x7F).toInt()
            v = v ushr 7
            if (v != 0L) out.write(b or 0x80) else {
                out.write(b)
                return out.toByteArray()
            }
        }
    }

    /** Returns the value and the offset after it. */
    fun decode(data: ByteArray, offset: Int): Pair<Long, Int> {
        require(offset >= 0) { "Negative offset" }
        var value = 0L
        for (i in 0 until MAX_BYTES) {
            require(offset + i < data.size) { "Truncated varint" }
            val b = data[offset + i].toInt() and 255
            value = value or ((b and 0x7F).toLong() shl (7 * i))
            if (b and 0x80 == 0) {
                require(i == 0 || b != 0) { "Non-canonical varint" }
                require(value >= 0L) { "Varint overflow" }
                return value to offset + i + 1
            }
        }
        throw IllegalArgumentException("Varint too long")
    }
}

/** Raw DEFLATE (RFC 1951, no zlib/gzip wrapper) with bounded inflation. */
object RawDeflate {
    /** Upper bound on any inflated body; matches the 512-byte text limit. */
    const val MAX_INFLATED = 512

    fun compress(data: ByteArray): ByteArray {
        val deflater = Deflater(9, true)
        try {
            deflater.setInput(data)
            deflater.finish()
            val out = ByteArrayOutputStream(data.size + 16)
            val buf = ByteArray(256)
            while (!deflater.finished()) out.write(buf, 0, deflater.deflate(buf))
            return out.toByteArray()
        } finally {
            deflater.end()
        }
    }

    /** Inflates at most expected+1 bytes; requires exact length, end of stream, no trailing input. */
    fun inflateBounded(body: ByteArray, expected: Int): ByteArray {
        require(expected in 0..MAX_INFLATED) { "Inflated size out of range" }
        val inflater = Inflater(true)
        try {
            inflater.setInput(body)
            val out = ByteArray(expected + 1)
            var n = 0
            try {
                while (n < out.size && !inflater.finished()) {
                    val k = inflater.inflate(out, n, out.size - n)
                    if (k == 0 && (inflater.needsInput() || inflater.needsDictionary())) break
                    n += k
                }
            } catch (error: DataFormatException) {
                throw IllegalArgumentException("Invalid DEFLATE body", error)
            }
            require(n == expected && inflater.finished() && inflater.remaining == 0) {
                "DEFLATE body length mismatch"
            }
            return out.copyOf(expected)
        } finally {
            inflater.end()
        }
    }
}

/** DATA v2: tag, flags, 3 UUIDs, varint created/ttl (ms), hops, limit, varint text length, body. */
object DataCodecV2 {
    const val TAG = 0xD2
    const val FLAG_DEFLATE = 0x01
    const val MIN_BYTES = 54
    const val MAX_BYTES = 2 + 48 + 9 + 9 + 2 + 2 + 512

    fun encode(message: Message, compress: Boolean = true): ByteArray {
        val text = utf8(message.text)
        var flags = 0
        var body = text
        if (compress && text.isNotEmpty()) {
            val packed = RawDeflate.compress(text)
            if (packed.size < text.size) {
                flags = FLAG_DEFLATE
                body = packed
            }
        }
        val ids = ByteBuffer.allocate(48)
        listOf(message.id, message.source, message.destination).forEach {
            ids.putLong(it.mostSignificantBits)
            ids.putLong(it.leastSignificantBits)
        }
        return ByteArrayOutputStream(80 + body.size).apply {
            write(TAG)
            write(flags)
            write(ids.array())
            write(Varint.encode(message.created))
            write(Varint.encode(message.expires - message.created))
            write(message.hops)
            write(message.hopLimit)
            write(Varint.encode(text.size.toLong()))
            write(body)
        }.toByteArray()
    }

    fun decode(frame: ByteArray): Message {
        require(frame.size in MIN_BYTES..MAX_BYTES) { "Invalid DATA length" }
        val flags = frame[1].toInt() and 255
        require((frame[0].toInt() and 255) == TAG && flags and FLAG_DEFLATE.inv() == 0) {
            "Unsupported DATA header"
        }
        val ids = ByteBuffer.wrap(frame, 2, 48)
        val id = UUID(ids.long, ids.long)
        val source = UUID(ids.long, ids.long)
        val destination = UUID(ids.long, ids.long)
        val (created, a) = Varint.decode(frame, 50)
        val (ttl, b) = Varint.decode(frame, a)
        require(ttl > 0 && created <= Long.MAX_VALUE - ttl) { "Invalid lifetime" }
        require(b + 2 <= frame.size) { "Truncated DATA header" }
        val hops = frame[b].toInt() and 255
        val limit = frame[b + 1].toInt() and 255
        val (size, c) = Varint.decode(frame, b + 2)
        require(size <= 512) { "DATA length mismatch" }
        var body = frame.copyOfRange(c, frame.size)
        if (flags and FLAG_DEFLATE != 0) {
            require(body.isNotEmpty() && body.size < size) { "Compressed body must be shorter than text" }
            body = RawDeflate.inflateBounded(body, size.toInt())
        } else {
            require(body.size.toLong() == size) { "DATA length mismatch" }
        }
        return Message(id, source, destination, created, created + ttl, utf8(body), hops, limit)
    }
}

/** Version-dispatching DATA entry points; the v1 default keeps old peers working. */
object DataWire {
    fun encode(message: Message, version: Int = WireVersion.V1, compress: Boolean = true): ByteArray =
        when (version) {
            WireVersion.V1 -> DataCodec.encode(message)
            WireVersion.V2 -> DataCodecV2.encode(message, compress)
            else -> throw IllegalArgumentException("Unsupported wire version")
        }

    fun decodeAny(frame: ByteArray): Message =
        if (frame.isNotEmpty() && (frame[0].toInt() and 255) == DataCodecV2.TAG) DataCodecV2.decode(frame)
        else DataCodec.decode(frame)

    fun decodeForReceiveAny(frame: ByteArray, now: Long): Message = decodeAny(frame).also {
        require(it.hops > 0) { "Network copy must have traversed a hop" }
        require(it.isLive(now)) { "Message is expired or created in the future" }
    }
}

/** 32-bit salted tokens (prefix of the v1 token); collision math in research/20261207-compact-wire. */
data class Summary32(val salt: Long, val tokens: List<Int>) {
    fun contains(id: String): Boolean = CompactCodecV2.fingerprint32(id, salt) in tokens
}

object CompactCodecV2 {
    const val SUMMARY_TAG = 0xC2
    const val DIGEST_TAG = 0xC3
    const val TOKEN_BYTES = 4
    const val MAX_TOKENS = 65535
    private val unsignedOrder = Comparator<Int> { a, b -> Integer.compareUnsigned(a, b) }

    fun fingerprint32(id: String, salt: Long): Int = (CompactCodec.fingerprint(id, salt) ushr 32).toInt()

    fun summarySize(count: Int): Int {
        require(count in 0..MAX_TOKENS) { "Too many summary tokens" }
        return 1 + Varint.encode(count.toLong()).size + 8 + TOKEN_BYTES * count
    }

    fun encodeSummary(salt: Long, tokens: Collection<Int>): ByteArray {
        val sorted = tokens.distinct().sortedWith(unsignedOrder)
        require(sorted.size <= MAX_TOKENS) { "Too many summary tokens" }
        val count = Varint.encode(sorted.size.toLong())
        return ByteBuffer.allocate(1 + count.size + 8 + TOKEN_BYTES * sorted.size).apply {
            put(SUMMARY_TAG.toByte())
            put(count)
            putLong(salt)
            sorted.forEach { putInt(it) }
        }.array()
    }

    fun decodeSummary(frame: ByteArray): Summary32 {
        require(frame.size in 10..12 + TOKEN_BYTES * MAX_TOKENS) { "Invalid summary length" }
        require((frame[0].toInt() and 255) == SUMMARY_TAG) { "Unsupported summary header" }
        val (count, offset) = Varint.decode(frame, 1)
        require(count <= MAX_TOKENS && frame.size.toLong() == offset + 8 + TOKEN_BYTES * count) {
            "Summary length mismatch"
        }
        val buffer = ByteBuffer.wrap(frame, offset, frame.size - offset)
        val salt = buffer.long
        val tokens = List(count.toInt()) { buffer.int }
        require(tokens.zipWithNext().all { (a, b) -> unsignedOrder.compare(a, b) < 0 }) {
            "Summary tokens must be unique and increasing"
        }
        return Summary32(salt, tokens)
    }

    /** True when [frame] carries the v2 tag; otherwise use the frozen [CompactCodec.decodeSummary]. */
    fun isV2Summary(frame: ByteArray) = frame.isNotEmpty() && (frame[0].toInt() and 255) == SUMMARY_TAG

    /** Same fixed schedule as [CompactCodec.planFrames] with smaller frames. */
    fun planFrames(ids: Collection<String>, salt: Long, quota: Int): List<ByteArray> {
        require(quota >= 0) { "Negative summary quota" }
        val tokens = ids.map { fingerprint32(it, salt) }.distinct().sortedWith(unsignedOrder)
        var fit = minOf(tokens.size, MAX_TOKENS)
        while (fit > 0 && summarySize(fit) > quota) fit--
        if (tokens.isEmpty() || fit == 0) return emptyList()
        val packet = encodeSummary(salt, tokens.take(fit))
        return if (tokens.size <= fit && 2 * packet.size <= quota) listOf(packet, packet.copyOf()) else listOf(packet)
    }

    /** SHA256(salt || sorted unsigned v1 tokens)[:8]; equal digests let peers skip summaries. */
    fun inventoryDigest(ids: Collection<String>, salt: Long): Pair<Int, ByteArray> {
        val tokens = ids.map { CompactCodec.fingerprint(it, salt) }.distinct()
            .sortedWith { a, b -> java.lang.Long.compareUnsigned(a, b) }
        val bytes = ByteBuffer.allocate(8 + 8 * tokens.size).apply {
            putLong(salt)
            tokens.forEach { putLong(it) }
        }.array()
        return tokens.size to MessageDigest.getInstance("SHA-256").digest(bytes).copyOf(8)
    }

    fun encodeDigest(ids: Collection<String>, salt: Long): ByteArray {
        val (count, digest) = inventoryDigest(ids, salt)
        require(count <= MAX_TOKENS) { "Too many inventory tokens" }
        val c = Varint.encode(count.toLong())
        return ByteBuffer.allocate(1 + c.size + 16).apply {
            put(DIGEST_TAG.toByte())
            put(c)
            putLong(salt)
            put(digest)
        }.array()
    }

    class Digest(val count: Int, val salt: Long, val digest: ByteArray)

    fun decodeDigest(frame: ByteArray): Digest {
        require(frame.size in 18..20 && (frame[0].toInt() and 255) == DIGEST_TAG) { "Invalid digest frame" }
        val (count, offset) = Varint.decode(frame, 1)
        require(count <= MAX_TOKENS && frame.size == offset + 16) { "Digest length mismatch" }
        val salt = ByteBuffer.wrap(frame, offset, 8).long
        return Digest(count.toInt(), salt, frame.copyOfRange(offset + 8, offset + 16))
    }
}
