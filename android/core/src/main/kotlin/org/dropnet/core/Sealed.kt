// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.AsymmetricCipherKeyPair
import org.bouncycastle.crypto.InvalidCipherTextException
import org.bouncycastle.crypto.hpke.HPKE
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.UUID

/**
 * Wire v3 "sealed" messages (2026-12-09): HPKE Base (RFC 9180) DHKEM(X25519, HKDF-SHA256) /
 * HKDF-SHA256 / ChaCha20-Poly1305 to the recipient's X25519 key, with an Ed25519 signature
 * by the sender inside the ciphertext. Bouncy Castle lightweight API only (no JCA provider).
 * Byte-identical to simulator/dropnet/sealed.py; see docs/SECURITY_DESIGN.md.
 * UNAUDITED. Not verified on physical phones.
 */
object Sealed {
    const val TAG = 0xD3
    const val HEADER_VERSION = 0x03
    const val SIG_BYTES = 64
    const val ENC_BYTES = 32
    const val TAG_BYTES = 16
    /** senderRoutingID16 || utf8Len u16 */
    const val INNER_HEADER = 18
    /** Plaintext (M || sig || zero padding) sizes; the largest keeps the body at 512 bytes. */
    val BUCKETS = intArrayOf(128, 256, 464)
    const val MAX_TEXT_BYTES = 464 - INNER_HEADER - SIG_BYTES // 382
    /** Hard limits, not clamps: H is bound into HPKE info and the signature, so relays cannot rewrite it. */
    const val MAX_TTL_MILLIS = AbuseLimits.MAX_TTL_MILLIS
    const val MAX_HOP_LIMIT = AbuseLimits.MAX_HOP_LIMIT
    const val FUTURE_SKEW_MILLIS = 5L * 60 * 1000
    const val REPLAY_GRACE_MILLIS = 5L * 60 * 1000
    /** tag + H(1+16+16+9+9+1) + src16 + hops + body(512) */
    const val MAX_FRAME_BYTES = 1 + 52 + 16 + 1 + ENC_BYTES + 464 + TAG_BYTES

    internal val SIG_LABEL = ascii("DropNet/sig/3")
    internal val HPKE_LABEL = ascii("DropNet/hpke/3")
    internal val CONTACT_LABEL = ascii("DropNet/contact/1")

    internal fun ascii(s: String) = s.toByteArray(Charsets.US_ASCII)
    internal fun sha256(vararg parts: ByteArray): ByteArray =
        MessageDigest.getInstance("SHA-256").apply { parts.forEach { update(it) } }.digest()

    internal fun hpke() = HPKE(HPKE.mode_base, HPKE.kem_X25519_SHA256, HPKE.kdf_HKDF_SHA256, HPKE.aead_CHACHA20_POLY1305)

    fun bodySizes(): List<Int> = BUCKETS.map { ENC_BYTES + it + TAG_BYTES }

    /** Seals [text] from [sender] to [recipient] with a fresh HPKE encapsulation. */
    fun seal(sender: LocalIdentity, recipient: PublicIdentity, id: UUID, created: Long, ttl: Long,
             hopLimit: Int, text: String): SealedFrame = sealWith(sender, recipient, id, created, ttl, hopLimit, text, null)

    /**
     * TEST-ONLY (module-internal): with [ephemeralIkm] the HPKE ephemeral key is DeriveKeyPair(ikm)
     * so shared vectors are reproducible. Not reachable from the app module.
     */
    internal fun sealWith(sender: LocalIdentity, recipient: PublicIdentity, id: UUID, created: Long, ttl: Long,
                          hopLimit: Int, text: String, ephemeralIkm: ByteArray?): SealedFrame {
        val utf = utf8(text)
        require(utf.size <= MAX_TEXT_BYTES) { "Text exceeds $MAX_TEXT_BYTES UTF-8 bytes" }
        val frame = SealedFrame(recipient.routingId, id, created, ttl, hopLimit, 0, ByteArray(ENC_BYTES + BUCKETS[0] + TAG_BYTES))
        val header = frame.header()
        val inner = ByteBuffer.allocate(INNER_HEADER + utf.size)
            .put(sender.public.routingId).putShort(utf.size.toShort()).put(utf).array()
        val signature = sender.sign(signedBytes(header, recipient.fingerprint, inner))
        val size = BUCKETS.first { it >= inner.size + SIG_BYTES }
        val plain = ByteArray(size).also {
            System.arraycopy(inner, 0, it, 0, inner.size)
            System.arraycopy(signature, 0, it, inner.size, SIG_BYTES)
        }
        val hpke = hpke()
        val pkR = hpke.deserializePublicKey(recipient.x)
        val info = HPKE_LABEL + header
        val context = if (ephemeralIkm == null) hpke.setupBaseS(pkR, info) else hpke.setupBaseS(pkR, info, hpke.deriveKeyPair(ephemeralIkm))
        val ct = context.seal(ByteArray(0), plain)
        return frame.copy(body = context.encapsulation + ct)
    }

    internal fun signedBytes(header: ByteArray, recipientF: ByteArray, inner: ByteArray) =
        SIG_LABEL + header + recipientF + inner

    enum class Reason { NOT_FOR_ME, EXPIRED, FUTURE, DECRYPT, MALFORMED, PADDING, UNKNOWN_SENDER, BAD_SIGNATURE }
    class Rejected(val reason: Reason) : Exception(reason.name)
    class Opened(senderRoutingId: ByteArray, val text: String) {
        private val sender = senderRoutingId.copyOf()
        val senderRoutingId: ByteArray get() = sender.copyOf()
    }

    /**
     * Full receive check in the specified order; [pinned] must return only the pinned key of a
     * Verified contact with that routing ID. Replay is the caller's job (record (sender, id)).
     */
    fun open(frame: SealedFrame, me: LocalIdentity, now: Long, pinned: (ByteArray) -> PublicIdentity?): Opened {
        fun fail(r: Reason): Nothing = throw Rejected(r)
        if (!frame.isFor(me.public.routingId)) fail(Reason.NOT_FOR_ME)
        if (now >= frame.expires) fail(Reason.EXPIRED)
        if (frame.created > now + FUTURE_SKEW_MILLIS) fail(Reason.FUTURE)
        val header = frame.header()
        val hpke = hpke()
        val body = frame.body
        val plain = try {
            val ctx = hpke.setupBaseR(body.copyOfRange(0, ENC_BYTES), me.hpkeKeyPair(hpke), HPKE_LABEL + header)
            ctx.open(ByteArray(0), body.copyOfRange(ENC_BYTES, body.size))
        } catch (_: InvalidCipherTextException) { fail(Reason.DECRYPT) }
        catch (_: RuntimeException) { fail(Reason.DECRYPT) }
        if (plain.size !in BUCKETS) fail(Reason.MALFORMED)
        val length = ((plain[16].toInt() and 255) shl 8) or (plain[17].toInt() and 255)
        if (length > MAX_TEXT_BYTES || INNER_HEADER + length + SIG_BYTES > plain.size) fail(Reason.MALFORMED)
        val innerEnd = INNER_HEADER + length
        val sigEnd = innerEnd + SIG_BYTES
        // Smallest bucket only: a larger bucket than necessary is a malformed (non-canonical) encoding.
        if (BUCKETS.first { it >= sigEnd } != plain.size) fail(Reason.PADDING)
        for (i in sigEnd until plain.size) if (plain[i].toInt() != 0) fail(Reason.PADDING)
        val inner = plain.copyOfRange(0, innerEnd)
        val text = try { utf8(inner.copyOfRange(INNER_HEADER, innerEnd)) } catch (_: IllegalArgumentException) { fail(Reason.MALFORMED) }
        val sender = inner.copyOfRange(0, 16)
        val contact = pinned(sender) ?: fail(Reason.UNKNOWN_SENDER)
        if (!contact.routingId.contentEquals(sender)) fail(Reason.UNKNOWN_SENDER)
        // A bad stored key must never crash receive: any library failure is a signature failure.
        val valid = try {
            Ed25519Signer().run {
                init(false, Ed25519PublicKeyParameters(contact.ed, 0))
                val signed = signedBytes(header, me.public.fingerprint, inner)
                update(signed, 0, signed.size)
                verifySignature(plain.copyOfRange(innerEnd, sigEnd))
            }
        } catch (_: RuntimeException) { false }
        if (!valid) fail(Reason.BAD_SIGNATURE)
        return Opened(sender, text)
    }
}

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

    private val f: ByteArray = Sealed.sha256(Sealed.CONTACT_LABEL, edKey, xKey)
    /** F = SHA-256("DropNet/contact/1" || EdPub || XPub). */
    val fingerprint: ByteArray get() = f.copyOf()
    /** Routing ID = F[0:16]; used as sealed dst and inner sender ID. */
    val routingId: ByteArray get() = f.copyOf(16)
    val routingUuid: UUID get() = ByteBuffer.wrap(f, 0, 16).let { UUID(it.long, it.long) }

    /** QR / copy-paste text: "dropnet:1:" + base64url-nopad(EdPub || XPub). */
    fun contactCode(): String = PREFIX + Base64.getUrlEncoder().withoutPadding().encodeToString(ed + x)

    /** Safety number: F as unpadded RFC 4648 Base32 (52 chars) in groups of 4. */
    fun safetyNumber(): String = Base32.encode(fingerprint).chunked(4).joinToString(" ")

    override fun equals(other: Any?) = other is PublicIdentity && edKey.contentEquals(other.edKey) && xKey.contentEquals(other.xKey)
    override fun hashCode() = f.contentHashCode()

    companion object {
        const val PREFIX = "dropnet:1:"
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
            val text = code.trim()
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

    internal fun hpkeKeyPair(hpke: HPKE): AsymmetricCipherKeyPair = hpke.deserializePrivateKey(xPrivate, public.x)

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

/**
 * DATA v3: 0xD3 | H | src[16] (all zero) | hops u8 | body (enc32 || ciphertext+tag16).
 * H = 0x03 | dst[16] | id[16] | created varint (ms) | ttl varint (ms, 1..7 days) | hopLimit u8 (<=16).
 * Body size must be 32 + bucket + 16 for one of [Sealed.BUCKETS].
 */
class SealedFrame(dst: ByteArray, val id: UUID, val created: Long, val ttl: Long, val hopLimit: Int,
                  val hops: Int, body: ByteArray) {
    private val dstBytes = dst.copyOf()
    private val bodyBytes = body.copyOf()
    /** Copies: the frame is immutable. */
    val dst: ByteArray get() = dstBytes.copyOf()
    val body: ByteArray get() = bodyBytes.copyOf()

    fun copy(dst: ByteArray = dstBytes, id: UUID = this.id, created: Long = this.created, ttl: Long = this.ttl,
             hopLimit: Int = this.hopLimit, hops: Int = this.hops, body: ByteArray = bodyBytes) =
        SealedFrame(dst, id, created, ttl, hopLimit, hops, body)

    fun isFor(routingId: ByteArray) = dstBytes.contentEquals(routingId)

    /**
     * Relay store key: clear id plus SHA-256(H || body) (hops excluded), so an off-path node that
     * learned the clear id cannot pre-empt the genuine copy with junk under the same id.
     */
    fun relayKey(): String = "s:$id:" + Sealed.sha256(header(), bodyBytes).copyOf(16).joinToString("") { "%02x".format(it) }

    init {
        require(dstBytes.size == 16) { "dst must be 16 bytes" }
        require(created >= 0 && ttl in 1..Sealed.MAX_TTL_MILLIS && created <= Long.MAX_VALUE - ttl) { "Invalid lifetime" }
        require(hopLimit in 0..Sealed.MAX_HOP_LIMIT && hops in 0..hopLimit) { "Invalid hop bounds" }
        require(bodyBytes.size in Sealed.bodySizes()) { "Invalid sealed body size" }
    }
    val expires: Long get() = created + ttl

    /** Relay admission: not expired, not more than the allowed skew in the future. */
    fun isLive(now: Long) = now < expires && created <= now + Sealed.FUTURE_SKEW_MILLIS

    fun forwarded(now: Long): SealedFrame {
        require(isLive(now)) { "Message is not live" }
        require(hops < hopLimit) { "Hop limit reached" }
        return copy(hops = hops + 1)
    }

    fun header(): ByteArray = ByteArrayOutputStream(52).apply {
        write(Sealed.HEADER_VERSION)
        write(dstBytes)
        write(ByteBuffer.allocate(16).putLong(id.mostSignificantBits).putLong(id.leastSignificantBits).array())
        write(Varint.encode(created))
        write(Varint.encode(ttl))
        write(hopLimit)
    }.toByteArray()

    fun encode(): ByteArray = ByteArrayOutputStream(Sealed.MAX_FRAME_BYTES).apply {
        write(Sealed.TAG)
        write(header())
        write(ByteArray(16))
        write(hops)
        write(bodyBytes)
    }.toByteArray()

    override fun equals(other: Any?) = other is SealedFrame && encode().contentEquals(other.encode())
    override fun hashCode() = encode().contentHashCode()

    companion object {
        fun isSealed(frame: ByteArray) = frame.isNotEmpty() && (frame[0].toInt() and 255) == Sealed.TAG

        fun decode(frame: ByteArray): SealedFrame {
            require(frame.size in 1 + 36 + 16 + 1 + 1..Sealed.MAX_FRAME_BYTES) { "Invalid sealed length" }
            require((frame[0].toInt() and 255) == Sealed.TAG && (frame[1].toInt() and 255) == Sealed.HEADER_VERSION) {
                "Unsupported sealed header"
            }
            val dst = frame.copyOfRange(2, 18)
            val ids = ByteBuffer.wrap(frame, 18, 16)
            val id = UUID(ids.long, ids.long)
            val (created, a) = Varint.decode(frame, 34)
            val (ttl, b) = Varint.decode(frame, a)
            require(b + 18 <= frame.size) { "Truncated sealed header" }
            val hopLimit = frame[b].toInt() and 255
            for (i in b + 1 until b + 17) require(frame[i].toInt() == 0) { "Sealed src must be zero" }
            val hops = frame[b + 17].toInt() and 255
            return SealedFrame(dst, id, created, ttl, hopLimit, hops, frame.copyOfRange(b + 18, frame.size))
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
