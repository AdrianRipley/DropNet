// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.AsymmetricCipherKeyPair
import org.bouncycastle.crypto.hpke.HPKE
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.math.BigInteger
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction

internal const val TEXT = 1
internal const val MAX_TEXT_BYTES = 800
internal const val EXT_RECEIVE_KEY = 1
internal const val RECEIVE_KEY_HOURS = 335L

/** Why an envelope is not shown, named like the `reason` of the shared vectors. */
internal enum class Reject { NOT_MINE, MALFORMED, PADDING, CREATED, TOKEN, UNKNOWN_SENDER, SIGNATURE }

internal class Rejected(val reason: Reject) : Exception(reason.name, null, false, false)

/** What is inside an envelope for this user, after every check of SPEC section 4. */
internal class Opened(val type: Int, val sender: ByteArray, val created: Long, val token: ByteArray,
                      val ext: Map<Int, ByteArray>, val text: String) {
    val wantsReceipt: Boolean get() = token.any { it != 0.toByte() }

    /** Last hour and public key of the receive key attached, or null if there is no valid one. */
    fun receiveKey(): Pair<Long, ByteArray>? {
        val value = ext[EXT_RECEIVE_KEY]?.takeIf { it.size == 36 } ?: return null
        val key = value.copyOf(32)
        val last = value.number(32, 4)
        return if (PublicIdentity.validX25519(key) && created / HOUR_MILLIS in last - RECEIVE_KEY_HOURS..last) last to key else null
    }
}

/** HPKE Base, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, ChaCha20-Poly1305, with the lightweight API of Bouncy Castle. */
internal object Sealing {
    private const val FIXED_BYTES = 42
    private const val SIG_BYTES = 64
    private val HPKE_LABEL = ascii("DropNet/hpke/4")
    private val SIG_LABEL = ascii("DropNet/sig/4")
    private val NONE = ByteArray(0)
    private val GROUP_ORDER = BigInteger.ONE.shiftLeft(252) + BigInteger("27742317777372353535851937790883648493")

    // A new one for every use: it keeps a key agreement inside.
    private fun hpke() = HPKE(HPKE.mode_base, HPKE.kem_X25519_SHA256, HPKE.kdf_HKDF_SHA256, HPKE.aead_CHACHA20_POLY1305)

    fun keyPair(private: ByteArray): AsymmetricCipherKeyPair =
        X25519PrivateKeyParameters(private, 0).let { AsymmetricCipherKeyPair(it.generatePublicKey(), it) }

    fun publicOf(private: ByteArray): ByteArray = X25519PrivateKeyParameters(private, 0).generatePublicKey().encoded

    /**
     * [created] is in Unix milliseconds, [expires] an hour number. The recipient gets [secret] only if a receipt is
     * wanted. [receiveKey] replaces the permanent key of the recipient; [ikm] chooses the ephemeral key, for vectors.
     */
    fun seal(sender: LocalIdentity, recipient: PublicIdentity, text: String, created: Long, expires: Long, secret: ByteArray,
             receipt: Boolean = true, ext: List<Pair<Int, ByteArray>> = emptyList(), receiveKey: ByteArray? = null,
             ikm: ByteArray? = null): Envelope {
        val body = text.toByteArray(Charsets.UTF_8)
        require(body.size in 1..MAX_TEXT_BYTES) { "text must be 1 to 800 bytes" }
        require(secret.size == 16 && expires in 0..0xFFFFFFFFL) { "secret or expiry" }
        require(created >= 0 && writtenInTime(created, expires)) { "nobody would show a message written at this time" }
        val header = byteArrayOf(ENVELOPE.toByte()) + commitOf(secret) + bytesOf(expires, 4)
        val extension = ext.fold(NONE) { all, (tag, value) -> all + byteArrayOf(tag.toByte(), value.size.toByte()) + value }
        val inner = byteArrayOf(TEXT.toByte()) + sender.public.contactId + bytesOf(created, 6) +
            (if (receipt) secret else ByteArray(16)) + byteArrayOf(extension.size.toByte()) + extension + bytesOf(body.size.toLong(), 2) + body
        val signed = inner + sender.sign(SIG_LABEL + header + recipient.fingerprint + inner)
        val plain = signed.copyOf(BUCKETS.first { it >= signed.size })
        val hpke = hpke()
        val key = hpke.deserializePublicKey(receiveKey ?: recipient.x)
        val context = if (ikm == null) hpke.setupBaseS(key, HPKE_LABEL + header)
            else hpke.setupBaseS(key, HPKE_LABEL + header, hpke.deriveKeyPair(ikm))
        return Envelope(header + context.encapsulation + context.seal(NONE, plain))
    }

    /**
     * Opens an envelope for the identity [me], trying each key. [contactOf] gives the pinned key of a verified contact.
     * Throws [Rejected]: NOT_MINE when no key opens it, another reason if it is for this user.
     */
    fun open(envelope: Envelope, me: PublicIdentity, keys: List<AsymmetricCipherKeyPair>,
             contactOf: (ByteArray) -> PublicIdentity?): Opened {
        val header = envelope.header
        val enc = envelope.raw.copyOfRange(HEADER_BYTES, HEADER_BYTES + 32)
        val sealed = envelope.raw.copyOfRange(HEADER_BYTES + 32, envelope.raw.size)
        val plain = keys.firstNotNullOfOrNull { key ->
            // A wrong key, damage or an invalid encapsulated key all look the same, whatever the library throws:
            // anybody can write anything after the header, and that must never stop the node.
            try { hpke().setupBaseR(enc, key, HPKE_LABEL + header).open(NONE, sealed) } catch (_: Exception) { null }
        } ?: throw Rejected(Reject.NOT_MINE)
        val (innerEnd, message) = parse(plain)
        if (!writtenInTime(message.created, envelope.expires)) throw Rejected(Reject.CREATED)
        if (message.wantsReceipt && !commitOf(message.token).contentEquals(envelope.commit)) throw Rejected(Reject.TOKEN)
        val contact = contactOf(message.sender)?.takeIf { it.contactId.contentEquals(message.sender) }
            ?: throw Rejected(Reject.UNKNOWN_SENDER)
        val signed = SIG_LABEL + header + me.fingerprint + plain.copyOf(innerEnd)
        if (!signedBy(contact, plain.copyOfRange(innerEnd, innerEnd + SIG_BYTES), signed)) throw Rejected(Reject.SIGNATURE)
        return message
    }

    /** Long numbers: the products pass 32 bits, and the first bound is below zero for the first hours of 1970. */
    private fun writtenInTime(created: Long, expires: Long) =
        created >= (expires - MAX_AHEAD_HOURS) * HOUR_MILLIS && created < expires * HOUR_MILLIS

    /**
     * RFC 8032 and nothing else: R passes the rules of a public key and S is below the group order. Libraries disagree
     * about the other signatures, and this one accepts some of them.
     */
    internal fun signedBy(contact: PublicIdentity, signature: ByteArray, signed: ByteArray): Boolean {
        if (signature.size != SIG_BYTES || !PublicIdentity.validEd25519(signature.copyOf(32))) return false
        if (BigInteger(1, signature.copyOfRange(32, 64).reversedArray()) >= GROUP_ORDER) return false
        val verifier = Ed25519Signer().apply { init(false, Ed25519PublicKeyParameters(contact.ed, 0)); update(signed, 0, signed.size) }
        return verifier.verifySignature(signature)
    }

    /** End of the signed part and the message, with every length checked against the plaintext. */
    private fun parse(plain: ByteArray): Pair<Int, Opened> {
        fun fail(): Nothing = throw Rejected(Reject.MALFORMED)
        val end = FIXED_BYTES - 2 + (plain[39].toInt() and 255)
        if (end + 2 + SIG_BYTES > plain.size) fail()
        val ext = LinkedHashMap<Int, ByteArray>()
        var at = 40
        while (at < end) {
            if (at + 2 > end) fail()
            val tag = plain[at].toInt() and 255
            val next = at + 2 + (plain[at + 1].toInt() and 255)
            if (next > end || tag in ext) fail()
            ext[tag] = plain.copyOfRange(at + 2, next)
            at = next
        }
        val length = plain.number(end, 2).toInt()
        val innerEnd = end + 2 + length
        val signedEnd = innerEnd + SIG_BYTES
        if (signedEnd > plain.size) fail()
        if (BUCKETS.first { it >= signedEnd } != plain.size || (signedEnd until plain.size).any { plain[it] != 0.toByte() })
            throw Rejected(Reject.PADDING)
        val type = plain[0].toInt() and 255
        var text = ""
        if (type == TEXT) {
            if (length !in 1..MAX_TEXT_BYTES) fail()
            text = try {
                Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(plain, end + 2, length)).toString()
            } catch (_: CharacterCodingException) { fail() }
        }
        return innerEnd to Opened(type, plain.copyOfRange(1, 17), plain.number(17, 6), plain.copyOfRange(23, 39), ext, text)
    }
}
