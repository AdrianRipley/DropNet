// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.security.MessageDigest
import java.util.Base64

/** Review follow-ups: key validation, immutability, relay keys, no plaintext fallback. */
class SealedHardeningTest {
    private fun key(label: String) = MessageDigest.getInstance("SHA-256").digest("DropNet test vector $label".toByteArray())
    private val alice = LocalIdentity(key("alice ed"), key("alice x"))
    private val bob = LocalIdentity(key("bob ed"), key("bob x"))
    private val now = 1_765_300_000_000L
    private fun code(ed: ByteArray, x: ByteArray) = PublicIdentity.PREFIX + Base64.getUrlEncoder().withoutPadding().encodeToString(ed + x)

    @Test fun weakOrNonCanonicalKeysRejectedAtImport() {
        val goodEd = alice.public.ed
        val goodX = alice.public.x
        val p = ByteArray(32) { -1 }.also { it[0] = 0xED.toByte(); it[31] = 0x7F }
        val badX = listOf(
            ByteArray(32),                                   // u = 0 (small order)
            ByteArray(32).also { it[0] = 1 },                // u = 1 (small order)
            p,                                               // u = p, non-canonical
            ByteArray(32).also { it[0] = 1; it[31] = 0x80.toByte() }, // top bit set
            // u = 325606250916557431795983626356110631294008115727848805560023387167927233504 (order 8)
            "e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800".chunked(2).map { it.toInt(16).toByte() }.toByteArray())
        for (x in badX) assertThrows(IllegalArgumentException::class.java) { PublicIdentity.parse(code(goodEd, x)) }
        val badEd = listOf(
            ByteArray(32).also { it[0] = 1 },                // identity point
            ByteArray(32),                                   // y = 0, order 4
            ByteArray(32) { -1 })                            // non-canonical y
        for (ed in badEd) assertThrows(IllegalArgumentException::class.java) { PublicIdentity.parse(code(ed, goodX)) }
        assertEquals(alice.public, PublicIdentity.parse(code(goodEd, goodX)))
    }

    /** Shared list (identical copy in simulator/tests/fixtures), also rejected by the Python reference. */
    @Test fun sharedInvalidKeyVectorsRejected() {
        val rows = javaClass.classLoader.getResource("invalid_public_keys.txt")!!.readText().lines()
            .filter { it.isNotBlank() && !it.startsWith("#") }.map { it.split(" ", limit = 3) }
        assertTrue(rows.size >= 20)
        for ((kind, hex, why) in rows) {
            val bad = hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
            val code = if (kind == "ed25519") code(bad, alice.public.x) else code(alice.public.ed, bad)
            assertThrows("$kind $why", IllegalArgumentException::class.java) { PublicIdentity.parse(code) }
        }
    }

    @Test fun gettersReturnCopies() {
        val pub = alice.public
        pub.ed[0] = (pub.ed[0] + 1).toByte(); pub.x[0] = 0; pub.fingerprint[0] = 0; pub.routingId[0] = 0
        assertEquals(alice.public, pub)
        assertArrayEquals(alice.public.fingerprint, pub.fingerprint)
        val frame = Sealed.seal(alice, bob.public, now, 60_000, 8, "x")
        val before = frame.encode()
        frame.dst[0] = 0; frame.body[0] = 0
        assertArrayEquals(before, frame.encode())
        val opened = Sealed.open(frame, bob, now) { alice.public }
        opened.senderRoutingId[0] = 0
        assertArrayEquals(alice.public.routingId, opened.senderRoutingId)
    }

    @Test fun relayKeyBindsContentNotHops() {
        val frame = Sealed.seal(alice, bob.public, now, 60_000, 8, "x")
        assertEquals(frame.relayKey(), frame.forwarded(now).relayKey())
        fun flipFirst(bytes: ByteArray) = bytes.apply { this[0] = (this[0].toInt() xor 1).toByte() }
        for (changed in listOf(frame.copy(dst = flipFirst(frame.dst)), frame.copy(created = now xor 1L),
                frame.copy(ttl = frame.ttl xor 1L), frame.copy(hopLimit = frame.hopLimit xor 1),
                frame.copy(body = flipFirst(frame.body)))) {
            assertNotEquals(frame.id, changed.id)
        }
        val junk = frame.copy(body = ByteArray(frame.body.size))
        assertNotEquals(frame.relayKey(), junk.relayKey())
        assertEquals("s:${junk.id}", junk.relayKey())
    }

    @Test fun noPlaintextFallbackForSealedFrames() {
        val sealed = Sealed.seal(alice, bob.public, now, 60_000, 8, "x").forwarded(now).encode()
        // Malformed sealed bytes on a v3 link: error, never decoded as v1/v2 plaintext.
        val v3 = LinkWire(WireVersion.WITH_SEALED).apply { selectVersion(WireVersion.V3) }
        val broken = sealed.copyOf(sealed.size - 1)
        assertThrows(IllegalArgumentException::class.java) { v3.decodeSealed(broken) }
        assertThrows(IllegalArgumentException::class.java) { v3.decodeData(sealed) }
        assertThrows(IllegalArgumentException::class.java) { DataWire.decodeAny(broken) }
        // Capability stripped by an active attacker: the link becomes v2 and sealed frames are refused
        // in both directions; there is no code path that re-encodes them as plaintext.
        val client = ClientSetup(WireVersion.WITH_SEALED)
        client.connected(); client.mtuDone(247); client.discovered(true, true)
        val step = client.capsRead(true, GattCaps.encodeCaps(setOf(1, 2))) as ClientSetup.Step.WriteSelect
        assertArrayEquals(byteArrayOf(0xCB.toByte(), 2), step.value)
        client.selectWritten(true)
        assertFalse(client.wire.isV3)
        val frame = SealedFrame.decode(sealed)
        assertThrows(IllegalArgumentException::class.java) { client.wire.encodeSealed(frame) }
        assertThrows(IllegalArgumentException::class.java) { client.wire.decodeSealed(sealed) }
        // Stripped entirely (no CAPS read): v1, same refusal.
        val legacy = ClientSetup(WireVersion.WITH_SEALED)
        legacy.connected(); legacy.mtuDone(null); legacy.discovered(true, false); legacy.subscribed(true)
        assertThrows(IllegalArgumentException::class.java) { legacy.wire.encodeSealed(frame) }
    }

    @Test fun badPinnedKeyCannotCrashOpen() {
        val frame = Sealed.seal(alice, bob.public, now, 60_000, 8, "x")
        // A pin whose routing ID matches is required; a different valid key yields UNKNOWN_SENDER, never an exception.
        val r = assertThrows(Sealed.Rejected::class.java) { Sealed.open(frame, bob, now) { LocalIdentity.generate().public } }
        assertEquals(Sealed.Reason.UNKNOWN_SENDER, (r as Sealed.Rejected).reason)
    }
}
