// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

internal fun sha256(vararg parts: ByteArray): ByteArray =
    MessageDigest.getInstance("SHA-256").apply { parts.forEach { update(it) } }.digest()

/** Raw 32-byte Ed25519 (signing) and X25519 (HPKE receive) public keys of one installation. */
class PublicIdentity(ed: ByteArray, x: ByteArray) {
    private val edKey: ByteArray = ed.copyOf()
    private val xKey: ByteArray = x.copyOf()
    init {
        require(edKey.size == 32 && xKey.size == 32) { "Public keys must be 32 bytes" }
        require(validEd25519(edKey)) { "Invalid Ed25519 public key" }
        require(validX25519(xKey)) { "Invalid X25519 public key" }
    }
    // All getters return copies: callers can never mutate a pinned key.
    val ed: ByteArray get() = edKey.copyOf()
    val x: ByteArray get() = xKey.copyOf()

    private val f: ByteArray = sha256(CONTACT_LABEL, edKey, xKey)
    /** F = SHA-256("DropNet/contact/1" || EdPub || XPub). */
    val fingerprint: ByteArray get() = f.copyOf()
    /** F[0:16]; names the sender inside an envelope. */
    val contactId: ByteArray get() = f.copyOf(16)

    /** QR / copy-paste text: "dropnet:1:" + base64url-nopad(EdPub || XPub). */
    fun contactCode(): String = PREFIX + Base64.getUrlEncoder().withoutPadding().encodeToString(ed + x)

    /** Safety number: F as unpadded RFC 4648 Base32 (52 chars) in groups of 4. */
    fun safetyNumber(): String = Base32.encode(fingerprint).chunked(4).joinToString(" ")

    override fun equals(other: Any?) = other is PublicIdentity && edKey.contentEquals(other.edKey) && xKey.contentEquals(other.xKey)
    override fun hashCode() = f.contentHashCode()

    companion object {
        const val PREFIX = "dropnet:1:"
        private val CONTACT_LABEL = "DropNet/contact/1".toByteArray(Charsets.US_ASCII)
        /** p = 2^255 - 19, little-endian. */
        private val P = ByteArray(32) { -1 }.also { it[0] = 0xED.toByte(); it[31] = 0x7F }

        /** Full point decoding with small-order / subgroup checks (RFC 8032 + cofactor). */
        fun validEd25519(key: ByteArray): Boolean =
            key.size == 32 && runCatching { org.bouncycastle.math.ec.rfc8032.Ed25519.validatePublicKeyFull(key, 0) }.getOrDefault(false)

        /**
         * Canonical u < p, top bit clear, and not of small order: a clamped scalar (a multiple
         * of the cofactor 8) times a small-order point is the all-zero output, which BC reports as false.
         */
        fun validX25519(key: ByteArray): Boolean {
            if (key.size != 32 || key[31].toInt() and 0x80 != 0) return false
            var less = false
            for (i in 31 downTo 0) {
                val a = key[i].toInt() and 255; val b = P[i].toInt() and 255
                if (a != b) { less = a < b; break }
            }
            if (!less) return false
            val scalar = ByteArray(32) { 0x55 }
            return runCatching {
                org.bouncycastle.math.ec.rfc7748.X25519.calculateAgreement(scalar, 0, key, 0, ByteArray(32), 0)
            }.getOrDefault(false)
        }

        fun parse(code: String): PublicIdentity {
            // Only what pasting adds around a code; other invisible characters make it a different text.
            val text = code.trim(' ', '\t', '\r', '\n')
            require(text.startsWith(PREFIX)) { "Not a DropNet contact code" }
            val payload = text.substring(PREFIX.length)
            require(payload.length == 86 && payload.all { it.isLetterOrDigit() && it.code < 128 || it == '-' || it == '_' }) {
                "Invalid contact code"
            }
            val raw = Base64.getUrlDecoder().decode(payload)
            require(raw.size == 64) { "Invalid contact code" }
            // Reject non-canonical trailing bits: re-encoding must reproduce the input.
            require(Base64.getUrlEncoder().withoutPadding().encodeToString(raw) == payload) { "Invalid contact code" }
            // Key validation errors surface as IllegalArgumentException from the constructor.
            return PublicIdentity(raw.copyOfRange(0, 32), raw.copyOfRange(32, 64))
        }
    }
}

/** Private keys: Ed25519 seed and X25519 scalar, independent. Keep in memory only. */
class LocalIdentity(edSeed: ByteArray, xPrivate: ByteArray) {
    private val edSeed = edSeed.copyOf()
    private val xPrivate = xPrivate.copyOf()
    init { require(edSeed.size == 32 && xPrivate.size == 32) { "Private keys must be 32 bytes" } }
    val public = PublicIdentity(
        Ed25519PrivateKeyParameters(this.edSeed, 0).generatePublicKey().encoded,
        X25519PrivateKeyParameters(this.xPrivate, 0).generatePublicKey().encoded)

    fun sign(data: ByteArray): ByteArray = Ed25519Signer().run {
        init(true, Ed25519PrivateKeyParameters(edSeed, 0))
        update(data, 0, data.size)
        generateSignature()
    }

    internal fun receivePair() = Sealing.keyPair(xPrivate)

    /** 64 bytes: edSeed || xPrivate. Wrap before storing. */
    fun export(): ByteArray = edSeed + xPrivate

    companion object {
        fun generate(random: SecureRandom = SecureRandom()): LocalIdentity {
            val ed = ByteArray(32).also { random.nextBytes(it) }
            val x = X25519PrivateKeyParameters(random).encoded
            return LocalIdentity(ed, x)
        }
        fun import(bytes: ByteArray): LocalIdentity {
            require(bytes.size == 64) { "Invalid identity blob" }
            return LocalIdentity(bytes.copyOfRange(0, 32), bytes.copyOfRange(32, 64))
        }
    }
}

/** RFC 4648 Base32, upper case, no padding. */
object Base32 {
    private const val ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    fun encode(data: ByteArray): String {
        val out = StringBuilder((data.size * 8 + 4) / 5)
        var buffer = 0
        var bits = 0
        for (b in data) {
            buffer = (buffer shl 8) or (b.toInt() and 255)
            bits += 8
            while (bits >= 5) { out.append(ALPHABET[(buffer shr (bits - 5)) and 31]); bits -= 5 }
        }
        if (bits > 0) out.append(ALPHABET[(buffer shl (5 - bits)) and 31])
        return out.toString()
    }
}
