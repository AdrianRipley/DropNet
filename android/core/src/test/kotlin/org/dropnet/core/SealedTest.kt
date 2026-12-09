// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.UUID

class SealedTest {
    private fun key(label: String) = MessageDigest.getInstance("SHA-256").digest("DropNet test vector $label".toByteArray())
    private fun hex(s: String) = ByteArray(s.length / 2) { s.substring(2 * it, 2 * it + 2).toInt(16).toByte() }
    private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }

    private val alice = LocalIdentity(key("alice ed"), key("alice x"))
    private val bob = LocalIdentity(key("bob ed"), key("bob x"))
    private val mallory = LocalIdentity(key("mallory ed"), key("mallory x"))
    private val now = 1_765_300_000_000L
    private val ikm = key("ephemeral 1")
    private val k2pText = "Ciao Bob, qui Alice: ✓ niente compressione."
    private val k2pId = UUID.fromString("ffeeddcc-bbaa-9988-7766-554433221100")

    private fun pins(vararg ids: LocalIdentity): (ByteArray) -> PublicIdentity? = { rid ->
        ids.map { it.public }.firstOrNull { it.routingId.contentEquals(rid) }
    }
    private fun aliceToBob(text: String = "ciao", created: Long = now, ttl: Long = 3_600_000) =
        Sealed.seal(alice, bob.public, UUID.randomUUID(), created, ttl, 8, text)
    private fun reason(block: () -> Unit): Sealed.Reason =
        (assertThrows(Sealed.Rejected::class.java) { block() } as Sealed.Rejected).reason

    private fun vectors(): Map<String, String> =
        javaClass.classLoader.getResource("sealed_v3_vectors.txt")!!.readText().lines()
            .filter { it.isNotEmpty() && !it.startsWith("#") }.associate { it.substringBefore('=') to it.substringAfter('=') }

    private fun k2pFrame() = Sealed.sealWith(alice, bob.public, k2pId, now, 3_600_000, 8, k2pText, ikm)

    @Test fun sharedVectorsBothDirections() {
        System.getenv("DROPNET_SEALED_K2P_OUT")?.let { out ->
            File(out).writeText("k2p_ephemeral_ikm=${ikm.hex()}\nk2p_id=$k2pId\nk2p_created=$now\nk2p_ttl=3600000\n" +
                "k2p_hop_limit=8\nk2p_text=${k2pText.toByteArray().hex()}\nk2p_frame=${k2pFrame().encode().hex()}\n")
        }
        val v = vectors()
        assertArrayEquals(hex(v.getValue("alice_fingerprint")), alice.public.fingerprint)
        assertArrayEquals(hex(v.getValue("bob_fingerprint")), bob.public.fingerprint)
        assertEquals(v.getValue("alice_contact_code"), alice.public.contactCode())
        assertEquals(v.getValue("alice_safety_number"), alice.public.safetyNumber())
        assertEquals(alice.public, PublicIdentity.parse(v.getValue("alice_contact_code")))
        // Kotlin -> Python: deterministic with the test-only ephemeral hook; Python opens it.
        assertEquals(v.getValue("k2p_frame"), k2pFrame().encode().hex())
        // Python -> Kotlin: sealed by Python cryptography/OpenSSL HPKE.
        val frame = SealedFrame.decode(hex(v.getValue("p2k_frame")))
        assertEquals(UUID.fromString(v.getValue("p2k_id")), frame.id)
        assertEquals(v.getValue("p2k_created").toLong(), frame.created)
        val opened = Sealed.open(frame, alice, frame.created + 1000, pins(bob))
        assertEquals(String(hex(v.getValue("p2k_text")), Charsets.UTF_8), opened.text)
        assertArrayEquals(bob.public.routingId, opened.senderRoutingId)
    }

    @Test fun roundTripBucketsAndLimits() {
        for ((length, bucket) in listOf(0 to 128, 46 to 128, 47 to 256, 174 to 256, 175 to 464, 382 to 464)) {
            val text = "a".repeat(length)
            val frame = aliceToBob(text)
            assertEquals(32 + bucket + 16, frame.body.size)
            val decoded = SealedFrame.decode(frame.forwarded(now).encode())
            assertEquals(text, Sealed.open(decoded, bob, now, pins(alice)).text)
            assertTrue(frame.encode().size <= DataCodecV2.MAX_BYTES)
        }
        assertThrows(IllegalArgumentException::class.java) { aliceToBob("a".repeat(383)) }
        // Fresh encapsulation per message: same input, different ciphertext.
        val id = UUID.randomUUID()
        assertFalse(Sealed.seal(alice, bob.public, id, now, 1000, 8, "x").body
            .contentEquals(Sealed.seal(alice, bob.public, id, now, 1000, 8, "x").body))
    }

    @Test fun hopsAreMutableButHeaderIsBound() {
        val frame = aliceToBob()
        assertEquals("ciao", Sealed.open(frame.copy(hops = 5), bob, now, pins(alice)).text)
        assertEquals(Sealed.Reason.DECRYPT, reason { Sealed.open(frame.copy(created = now - 1), bob, now, pins(alice)) })
        assertEquals(Sealed.Reason.DECRYPT, reason { Sealed.open(frame.copy(ttl = frame.ttl + 1), bob, now, pins(alice)) })
        assertEquals(Sealed.Reason.DECRYPT, reason { Sealed.open(frame.copy(hopLimit = 9), bob, now, pins(alice)) })
        assertEquals(Sealed.Reason.DECRYPT, reason { Sealed.open(frame.copy(id = UUID.randomUUID()), bob, now, pins(alice)) })
    }

    @Test fun ciphertextTamperRejected() {
        val frame = aliceToBob()
        for (i in listOf(0, 31, 32, 100, frame.body.size - 1)) {
            val body = frame.body.copyOf().also { it[i] = (it[i].toInt() xor 1).toByte() }
            assertEquals(Sealed.Reason.DECRYPT, reason { Sealed.open(frame.copy(body = body), bob, now, pins(alice)) })
        }
    }

    /** Seals an arbitrary plaintext for Bob with a correct header binding, to test inner checks. */
    private fun sealRaw(plain: ByteArray, id: UUID = UUID.randomUUID()): SealedFrame {
        val template = SealedFrame(bob.public.routingId, id, now, 3_600_000, 8, 0, ByteArray(32 + 128 + 16))
        val hpke = Sealed.hpke()
        val ctx = hpke.setupBaseS(hpke.deserializePublicKey(bob.public.x), Sealed.HPKE_LABEL + template.header())
        return template.copy(body = ctx.encapsulation + ctx.seal(ByteArray(0), plain))
    }
    private fun inner(sender: LocalIdentity, text: String) = utf8(text).let {
        ByteBuffer.allocate(18 + it.size).put(sender.public.routingId).putShort(it.size.toShort()).put(it).array()
    }
    private fun header(id: UUID) = SealedFrame(bob.public.routingId, id, now, 3_600_000, 8, 0, ByteArray(176)).header()

    @Test fun signatureAndPaddingChecks() {
        val id = UUID.randomUUID()
        val m = inner(alice, "hi")
        val sig = alice.sign(Sealed.signedBytes(header(id), bob.public.fingerprint, m))
        assertEquals("hi", Sealed.open(sealRaw((m + sig).copyOf(128), id), bob, now, pins(alice)).text)
        // Signature bit flipped.
        val bad = sig.copyOf().also { it[3] = (it[3].toInt() xor 1).toByte() }
        assertEquals(Sealed.Reason.BAD_SIGNATURE, reason { Sealed.open(sealRaw((m + bad).copyOf(128), id), bob, now, pins(alice)) })
        // Signature made for another recipient (re-encrypted to Bob): bound to recipientF.
        val other = alice.sign(Sealed.signedBytes(header(id), mallory.public.fingerprint, m))
        assertEquals(Sealed.Reason.BAD_SIGNATURE, reason { Sealed.open(sealRaw((m + other).copyOf(128), id), bob, now, pins(alice)) })
        // Signature over a different header (replayed into a new envelope with another id).
        assertEquals(Sealed.Reason.BAD_SIGNATURE, reason { Sealed.open(sealRaw((m + sig).copyOf(128)), bob, now, pins(alice)) })
        // Mallory claims Alice's routing ID: verified against Alice's pinned key, fails.
        val forged = mallory.sign(Sealed.signedBytes(header(id), bob.public.fingerprint, m))
        assertEquals(Sealed.Reason.BAD_SIGNATURE, reason { Sealed.open(sealRaw((m + forged).copyOf(128), id), bob, now, pins(alice)) })
        // Non-zero padding.
        val padded = (m + sig).copyOf(128).also { it[127] = 1 }
        assertEquals(Sealed.Reason.PADDING, reason { Sealed.open(sealRaw(padded, id), bob, now, pins(alice)) })
        // Non-minimal bucket.
        assertEquals(Sealed.Reason.PADDING, reason { Sealed.open(sealRaw((m + sig).copyOf(256), id), bob, now, pins(alice)) })
        // Length field past the end.
        val long = (m + sig).copyOf(128).also { it[16] = 1 }
        assertEquals(Sealed.Reason.MALFORMED, reason { Sealed.open(sealRaw(long, id), bob, now, pins(alice)) })
        // Off-bucket plaintext sizes cannot even form a frame: body size is checked structurally.
        assertThrows(IllegalArgumentException::class.java) { sealRaw((m + sig).copyOf(129), id) }
    }

    @Test fun recipientSenderAndTimeChecks() {
        val frame = aliceToBob()
        assertEquals(Sealed.Reason.NOT_FOR_ME, reason { Sealed.open(frame, mallory, now, pins(alice)) })
        // dst rewritten to Mallory: header no longer matches, and Mallory lacks Bob's key.
        assertEquals(Sealed.Reason.DECRYPT, reason {
            Sealed.open(frame.copy(dst = mallory.public.routingId), mallory, now, pins(alice)) })
        assertEquals(Sealed.Reason.UNKNOWN_SENDER, reason { Sealed.open(frame, bob, now, pins()) })
        assertEquals(Sealed.Reason.UNKNOWN_SENDER, reason { Sealed.open(frame, bob, now, pins(mallory)) })
        assertEquals(Sealed.Reason.EXPIRED, reason { Sealed.open(frame, bob, now + 3_600_000, pins(alice)) })
        val future = aliceToBob(created = now + Sealed.FUTURE_SKEW_MILLIS + 1)
        assertEquals(Sealed.Reason.FUTURE, reason { Sealed.open(future, bob, now, pins(alice)) })
        val skewed = aliceToBob(created = now + Sealed.FUTURE_SKEW_MILLIS)
        assertEquals("ciao", Sealed.open(skewed, bob, now, pins(alice)).text)
    }

    @Test fun frameCodecIsStrict() {
        val frame = aliceToBob().encode()
        assertEquals(aliceToBob().let { SealedFrame.decode(it.encode()) }.body.size, 176)
        val srcOffset = frame.size - 176 - 17
        assertThrows(IllegalArgumentException::class.java) {
            SealedFrame.decode(frame.copyOf().also { it[srcOffset] = 1 })
        }
        assertThrows(IllegalArgumentException::class.java) { SealedFrame.decode(frame.copyOf(frame.size - 1)) }
        assertThrows(IllegalArgumentException::class.java) { SealedFrame.decode(frame + byteArrayOf(0)) }
        assertThrows(IllegalArgumentException::class.java) { SealedFrame.decode(frame.copyOf().also { it[1] = 2 }) }
        // Hard limits instead of relay clamps (header is authenticated).
        assertThrows(IllegalArgumentException::class.java) { aliceToBob(ttl = Sealed.MAX_TTL_MILLIS + 1) }
        assertThrows(IllegalArgumentException::class.java) {
            Sealed.seal(alice, bob.public, UUID.randomUUID(), now, 1000, Sealed.MAX_HOP_LIMIT + 1, "x") }
        // Not a v1/v2 frame either.
        assertThrows(IllegalArgumentException::class.java) { DataWire.decodeAny(frame) }
    }

    @Test fun noDowngradeOnLegacyLinks() {
        val frame = aliceToBob()
        for (version in listOf(WireVersion.V1, WireVersion.V2)) {
            val link = LinkWire(WireVersion.WITH_SEALED).apply { selectVersion(version) }
            assertFalse(link.isV3)
            assertThrows(IllegalArgumentException::class.java) { link.encodeSealed(frame) }
            assertThrows(IllegalArgumentException::class.java) { link.decodeSealed(frame.encode()) }
        }
        assertThrows(IllegalArgumentException::class.java) { LinkWire().selectVersion(3) }
        val v3 = LinkWire(WireVersion.WITH_SEALED).apply { mtuChanged(247); selectVersion(WireVersion.V3) }
        assertTrue(v3.isV2 && v3.isV3)
        assertEquals(frame, v3.decodeSealed(v3.encodeSealed(frame)))
        assertTrue(v3.fragment(frame.encode(), 7).all { (it[0].toInt() and 255) == FragmentCodec.V2_TAG })
        // Negotiation: v3 only when both sides advertise it; the plaintext default set never selects it.
        assertEquals(3, WireVersion.negotiate(WireVersion.WITH_SEALED, WireVersion.WITH_SEALED))
        assertEquals(2, WireVersion.negotiate(WireVersion.WITH_SEALED, setOf(1, 2)))
        assertEquals(2, WireVersion.negotiate(WireVersion.SUPPORTED, WireVersion.WITH_SEALED))
        assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeSelect(GattCaps.encodeSelect(3)) }
        assertEquals(3, GattCaps.decodeSelect(GattCaps.encodeSelect(3), WireVersion.WITH_SEALED))
        val client = ClientSetup(WireVersion.WITH_SEALED)
        client.connected(); client.mtuDone(247); client.discovered(true, true)
        val write = client.capsRead(true, GattCaps.encodeCaps(WireVersion.WITH_SEALED)) as ClientSetup.Step.WriteSelect
        assertArrayEquals(byteArrayOf(0xCB.toByte(), 3), write.value)
        client.selectWritten(true)
        assertTrue(client.wire.isV3)
    }

    @Test fun contactCodesAndSafetyNumbers() {
        val code = alice.public.contactCode()
        assertTrue(code.startsWith("dropnet:1:") && code.length == 96)
        assertEquals(alice.public, PublicIdentity.parse("  $code\n"))
        assertEquals(13, alice.public.safetyNumber().split(' ').size)
        listOf("", "dropnet:2:" + code.substring(10), code.dropLast(1), code + "A", code.replace(code[20], '+'),
            code.dropLast(1) + "B" /* non-canonical trailing bits */).forEach {
            assertThrows(IllegalArgumentException::class.java) { PublicIdentity.parse(it) }
        }
        assertEquals("MZXW6YTBOI", Base32.encode("foobar".toByteArray()))
        assertEquals(alice.public.routingUuid, ByteBuffer.wrap(alice.public.routingId).let { UUID(it.long, it.long) })
        val restored = LocalIdentity.import(alice.export())
        assertEquals(alice.public, restored.public)
    }
}
