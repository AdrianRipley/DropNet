// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.InputStream

internal const val VERSION = 4
internal const val MAX_FRAME_BYTES = 1024
internal const val TOKENS_PER_LIST = 255
internal const val BITMAP_BYTES = 1022
internal const val RECEIPTS_PER_FRAME = 19
internal const val GO_ON = 0
internal const val END = 1
internal const val CUT = 2
internal const val REFUSED = 0
internal const val STORED = 1
internal const val KNOWN = 2
internal val FILE_MAGIC = ascii("DropNet4")

/** Frames of an encounter (protocol/SPEC.md, section 7). Tokens, hours and sketch values are u32 kept in a Long. */
internal sealed class Frame {
    abstract fun encode(): ByteArray

    /** [size] is the number of significant bits of the number of entries in the inventory. */
    class Hello(val nonce: ByteArray, val hour: Long, val size: Int, val room: Int, val digest: ByteArray) : Frame() {
        override fun encode() = byteArrayOf(1, VERSION.toByte(), 0) + nonce + bytesOf(hour, 4) + byteArrayOf(size.toByte()) +
            bytesOf(room.toLong(), 2) + digest
    }

    class Sketch(val values: LongArray) : Frame() {
        override fun encode() = byteArrayOf(2, (31 - Integer.numberOfLeadingZeros(values.size)).toByte()) + u32s(values)
    }

    class Diff(val bits: ByteArray) : Frame() {
        override fun encode() = byteArrayOf(3) + bits
    }

    /** [end] is GO_ON, END or CUT; after CUT the entries above the last token wait for another encounter. */
    class Listed(val end: Int, val tokens: LongArray) : Frame() {
        override fun encode() = byteArrayOf(4, end.toByte()) + u32s(tokens)
    }

    class Missing(val end: Int, val bits: ByteArray) : Frame() {
        override fun encode() = byteArrayOf(5, end.toByte()) + bits
    }

    class Data(val envelope: Envelope) : Frame() {
        override fun encode() = byteArrayOf(6) + envelope.raw
    }

    class Ack(val id: Id, val status: Int) : Frame() {
        override fun encode() = byteArrayOf(7) + id.bytes + byteArrayOf(status.toByte())
    }

    class Receipts(val receipts: List<Receipt>) : Frame() {
        override fun encode() = receipts.fold(byteArrayOf(8)) { all, receipt -> all + receipt.raw }
    }

    object Done : Frame() {
        override fun encode() = byteArrayOf(9)
    }

    companion object {
        /** The frame, or IllegalArgumentException. */
        fun decode(frame: ByteArray): Frame {
            require(frame.size in 1..MAX_FRAME_BYTES) { "frame size" }
            val body = frame.copyOfRange(1, frame.size)
            fun u8(at: Int) = body[at].toInt() and 255
            return when (frame[0].toInt()) {
                1 -> {
                    require(body.size in 25..63 && u8(0) == VERSION && u8(14) <= 32) { "HELLO" }
                    Hello(body.copyOfRange(2, 10), body.number(10, 4), u8(14), body.number(15, 2).toInt(), body.copyOfRange(17, 25))
                }
                2 -> {
                    require(body.isNotEmpty() && u8(0) <= 7 && body.size == 1 + (4 shl u8(0))) { "SKETCH" }
                    Sketch(splitU32s(body))
                }
                3 -> {
                    require(body.size in 1..16) { "DIFF" }
                    Diff(body)
                }
                4 -> {
                    require(body.isNotEmpty() && u8(0) <= CUT && body.size % 4 == 1) { "LIST" }
                    val tokens = splitU32s(body)
                    require(tokens.size <= TOKENS_PER_LIST && (u8(0) != GO_ON || tokens.size == TOKENS_PER_LIST) &&
                        (u8(0) != CUT || tokens.isNotEmpty()) && (1 until tokens.size).all { tokens[it - 1] < tokens[it] }) { "LIST" }
                    Listed(u8(0), tokens)
                }
                5 -> {
                    require(body.isNotEmpty() && u8(0) <= END && body.size <= 1 + BITMAP_BYTES &&
                        (u8(0) != GO_ON || body.size == 1 + BITMAP_BYTES)) { "MISSING" }
                    Missing(u8(0), body.copyOfRange(1, body.size))
                }
                6 -> Data(Envelope(body))
                7 -> {
                    require(body.size == 17 && u8(16) <= KNOWN) { "ACK" }
                    Ack(Id(body.copyOf(16)), u8(16))
                }
                8 -> {
                    require(body.isNotEmpty() && body.size % RECEIPT_BYTES == 0) { "RECEIPTS" }
                    Receipts(List(body.size / RECEIPT_BYTES) { Receipt(body.copyOfRange(it * RECEIPT_BYTES, (it + 1) * RECEIPT_BYTES)) })
                }
                9 -> {
                    require(body.isEmpty()) { "DONE" }
                    Done
                }
                else -> throw IllegalArgumentException("unknown frame")
            }
        }

        private fun u32s(values: LongArray) = ByteArray(4 * values.size) { (values[it / 4] ushr 8 * (3 - it % 4)).toByte() }

        /** The u32 values after the first byte of [body]. */
        private fun splitU32s(body: ByteArray) = LongArray((body.size - 1) / 4) { body.number(1 + 4 * it, 4) }
    }
}

/** Bitmaps start from the most significant bit of the first byte and have the smallest number of bytes. */
internal fun bitmap(flags: BooleanArray): ByteArray {
    val out = ByteArray((flags.size + 7) / 8)
    for (i in flags.indices) if (flags[i]) out[i / 8] = (out[i / 8].toInt() or (0x80 shr i % 8)).toByte()
    return out
}

/** The first [count] bits; IllegalArgumentException unless the size is exact and the padding zero. */
internal fun bits(data: ByteArray, count: Int): BooleanArray {
    require(data.size == (count + 7) / 8 && (count % 8 == 0 || data.last().toInt() and (0xFF shr count % 8) == 0)) { "bitmap" }
    return BooleanArray(count) { data[it / 8].toInt() and (0x80 shr it % 8) != 0 }
}

/** `.dropnet` files (protocol/SPEC.md, section 9). An item is an [Envelope] or a [Receipt]. */
internal object DropFile {
    /** An item of a size that belongs to a later version. */
    val OTHER = Any()

    fun item(raw: ByteArray): ByteArray = bytesOf(raw.size.toLong(), 2) + raw

    /** Reads a file one item at a time, so that a long one never holds the thread. */
    class Reader(private val input: InputStream) {
        /** Null at a clean end, an empty array if the stream ends in the middle. */
        private fun take(size: Int): ByteArray? {
            val out = ByteArray(size)
            var at = 0
            while (at < size) {
                val n = input.read(out, at, size - at)
                if (n < 0) return if (at == 0) null else ByteArray(0)
                if (n == 0) return ByteArray(0)
                at += n
            }
            return out
        }

        /** False if this is not a `.dropnet` file. */
        fun header(): Boolean = try { take(8)?.contentEquals(FILE_MAGIC) == true } catch (_: java.io.IOException) { false }

        /** The next [Envelope] or [Receipt], [OTHER], or null at the end. IllegalArgumentException where the file is damaged. */
        fun next(): Any? {
            val length = try { take(2) } catch (_: java.io.IOException) { ByteArray(0) } ?: return null
            require(length.size == 2) { "damaged file" }
            val size = length.number(0, 2).toInt()
            require(size in 1..MAX_FRAME_BYTES) { "damaged file" }
            val raw = try { take(size) } catch (_: java.io.IOException) { null }
            require(raw != null && raw.size == size) { "damaged file" }
            return if (size == RECEIPT_BYTES) Receipt(raw) else if (size in ENVELOPE_SIZES) Envelope(raw) else OTHER
        }
    }
}
