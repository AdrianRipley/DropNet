// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

internal const val ENVELOPE = 0xD4
internal const val RECEIPT = 0xA4
internal const val HEADER_BYTES = 21
internal const val RECEIPT_BYTES = 53
internal const val MAX_AHEAD_HOURS = 192L
internal const val HOUR_MILLIS = 3_600_000L
internal val BUCKETS = intArrayOf(432, 944)
internal val ENVELOPE_SIZES = BUCKETS.map { HEADER_BYTES + 32 + it + 16 }

internal fun ascii(text: String) = text.toByteArray(Charsets.US_ASCII)

/** Big-endian unsigned number of [size] bytes. Long, because `Int ushr 32` is `ushr 0` in Kotlin. */
internal fun ByteArray.number(at: Int, size: Int): Long {
    var value = 0L
    for (i in at until at + size) value = value shl 8 or (this[i].toLong() and 255)
    return value
}

internal fun bytesOf(value: Long, size: Int) = ByteArray(size) { (value ushr 8 * (size - 1 - it)).toByte() }

/** 16 bytes that name an envelope: a map key, ordered like the bytes. */
internal class Id(val bytes: ByteArray) : Comparable<Id> {
    init { require(bytes.size == 16) { "id" } }
    private val hash = bytes.contentHashCode()
    override fun equals(other: Any?) = other is Id && bytes.contentEquals(other.bytes)
    override fun hashCode() = hash
    override fun compareTo(other: Id) = compareBytes(bytes, other.bytes)
}

/** Order of byte strings of the same length. */
internal fun compareBytes(a: ByteArray, b: ByteArray): Int {
    for (i in a.indices) {
        val d = (a[i].toInt() and 255) - (b[i].toInt() and 255)
        if (d != 0) return d
    }
    return 0
}

internal fun commitOf(token: ByteArray): ByteArray = sha256(ACK_LABEL, token).copyOf(16)

internal fun isLive(expires: Long, hour: Long) = hour < expires && expires <= hour + MAX_AHEAD_HOURS

private val ACK_LABEL = ascii("DropNet/ack/4")
private val ID_LABEL = ascii("DropNet/id/4")

private fun idOf(commit: ByteArray, expires: ByteArray, bodyHash: ByteArray) =
    Id(sha256(ID_LABEL, byteArrayOf(ENVELOPE.toByte()), commit, expires, bodyHash).copyOf(16))

/** An immutable envelope; [raw] is what every carrier stores and sends. Do not change the array. */
internal class Envelope(val raw: ByteArray) {
    init { require(raw.size in ENVELOPE_SIZES && raw[0] == ENVELOPE.toByte()) { "not an envelope" } }
    val header: ByteArray get() = raw.copyOfRange(0, HEADER_BYTES)
    val body: ByteArray get() = raw.copyOfRange(HEADER_BYTES, raw.size)
    val commit: ByteArray get() = raw.copyOfRange(1, 17)
    val expires = raw.number(17, 4)
    val bodyHash: ByteArray = sha256(body)
    val id = idOf(commit, raw.copyOfRange(17, 21), bodyHash)

    fun receipt(token: ByteArray) = Receipt(byteArrayOf(RECEIPT.toByte()) + raw.copyOfRange(17, 21) + bodyHash + token)
}

/** Closes the envelope with this [id]; only its sender and whoever opened it know the token. */
internal class Receipt(val raw: ByteArray) {
    init { require(raw.size == RECEIPT_BYTES && raw[0] == RECEIPT.toByte()) { "not a receipt" } }
    val expires = raw.number(1, 4)
    val commit: ByteArray get() = commitOf(raw.copyOfRange(37, 53))
    val id = idOf(commit, raw.copyOfRange(1, 5), raw.copyOfRange(5, 37))
}
