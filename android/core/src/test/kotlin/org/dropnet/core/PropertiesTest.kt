// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.hpke.HPKE
import org.junit.Assert.*
import org.junit.Test
import java.util.Random

/** Repeat longer prefixes of the same seeded streams with DROPNET_FUZZ. */
class PropertiesTest {
    private val rounds = (System.getenv("DROPNET_FUZZ")?.toInt() ?: 1).coerceAtLeast(1)
    private val rng = Random(0xD404)
    private fun bytes(n: Int) = ByteArray(n).also(rng::nextBytes)

    @Test fun authenticatedPlaintextMutationsReachTheInnerDecoder() {
        val sender = testIdentity("source")
        val recipient = testIdentity("destination")
        val hpke = HPKE(HPKE.mode_base, HPKE.kem_X25519_SHA256, HPKE.kdf_HKDF_SHA256, HPKE.aead_CHACHA20_POLY1305)
        val public = hpke.deserializePublicKey(recipient.public.x)
        val keys = listOf(recipient.receivePair())
        val none = ByteArray(0)
        val failures = mutableSetOf<Reject>()
        repeat(400 * rounds) { index ->
            val length = if (index % 2 == 0) 24 else 600
            val original = Sealing.seal(sender, recipient.public, "a".repeat(length), HOUR * HOUR_MILLIS,
                HOUR + 24, bytes(16), ext = listOf(9 to bytes(6)), ikm = bytes(32))
            val label = ascii("DropNet/hpke/4") + original.header
            val plain = hpke.setupBaseR(original.raw.copyOfRange(HEADER_BYTES, HEADER_BYTES + 32), keys.single(), label)
                .open(none, original.raw.copyOfRange(HEADER_BYTES + 32, original.raw.size))
            // Reseal every changed plaintext so transport authentication always succeeds.
            val at = when (index % 8) {
                0 -> 39 + rng.nextInt(11) // extension or text lengths, tags and values
                1 -> 50 + rng.nextInt(length)
                2 -> 50 + length + rng.nextInt(64)
                3 -> plain.lastIndex
                4 -> 1 + rng.nextInt(16)
                5 -> 23 + rng.nextInt(16)
                6 -> 17
                else -> rng.nextInt(plain.size)
            }
            plain[at] = (plain[at].toInt() xor (1 + rng.nextInt(255))).toByte()
            val out = hpke.setupBaseS(public, label, hpke.deriveKeyPair(bytes(32)))
            val envelope = Envelope(original.header + out.encapsulation + out.seal(none, plain))
            val rejection = assertThrows(Rejected::class.java) {
                Sealing.open(envelope, recipient.public, keys) { sender.public }
            }
            failures += rejection.reason
        }
        assertEquals(Reject.entries.toSet() - Reject.NOT_MINE, failures)
    }

    @Test fun framesRoundTripOrRejectAndValuesCountAcrossBoundaries() {
        val codec = GattFrames()
        // Uniform random data rarely includes a valid extended HELLO.
        val hello = Frame.Hello(ByteArray(8), HOUR, 1, 4, ByteArray(8)).encode()
        val extended = hello.copyOf(64).apply { this[2] = 1 }
        assertArrayEquals(hello, Frame.decode(extended).encode())
        repeat(400 * rounds) {
            val size = 1 + rng.nextInt(1024)
            val frame = bytes(size).apply { this[0] = (1 + rng.nextInt(9)).toByte() }
            val decoded = try { Frame.decode(frame) } catch (_: IllegalArgumentException) { null }
            if (decoded != null) {
                val expected = if (decoded is Frame.Hello) frame.copyOf(26).apply { this[2] = 0 } else frame
                assertArrayEquals(expected, decoded.encode())
            }
            val mtu = 23 + rng.nextInt(495)
            val values = codec.split(frame, mtu)
            for ((i, value) in values.withIndex()) {
                assertTrue(value.size in 2..minOf(mtu - 3, 512))
                if (i == values.lastIndex) assertArrayEquals(frame, codec.accept(value))
                else assertNull(codec.accept(value))
            }
            val bad = values.first().clone().apply { this[0] = 1 }
            assertThrows(IllegalArgumentException::class.java) { GattFrames().accept(bad) }
        }
    }

    @Test fun cutFilesPreserveExactlyTheCompletePrefixAndCodesMustBeCanonical() {
        val code = testIdentity("source").public.contactCode()
        repeat(80 * rounds) {
            val pair = items(rng, 1).single()
            val envelope = pair.first
            assertEquals(envelope.id, pair.second.id)
            val resized = envelope.raw.copyOf(rng.nextInt(1026))
            if (resized.size in ENVELOPE_SIZES) assertArrayEquals(resized, Envelope(resized).raw)
            else assertThrows(IllegalArgumentException::class.java) { Envelope(resized) }
            val altered = pair.second.raw.clone().apply { this[0] = rng.nextInt(256).toByte() }
            if (altered[0] == RECEIPT.toByte()) assertEquals(envelope.id, Receipt(altered).id)
            else assertThrows(IllegalArgumentException::class.java) { Receipt(altered) }
            val first = FILE_MAGIC + DropFile.item(envelope.raw) + DropFile.item(bytes(5))
            val tail = DropFile.item(pair.second.raw)
            val cut = 1 + rng.nextInt(tail.size - 1)
            val reader = DropFile.Reader((first + tail.copyOf(cut)).inputStream())
            assertTrue(reader.header())
            assertEquals(envelope.id, (reader.next() as Envelope).id)
            assertSame(DropFile.OTHER, reader.next())
            assertThrows(IllegalArgumentException::class.java) { reader.next() }
            val edited = code.toCharArray().apply { this[rng.nextInt(size)] = '=' }.concatToString()
            assertThrows(IllegalArgumentException::class.java) { PublicIdentity.parse(edited) }
        }
    }

    @Test fun overlappingTransfersRespectRoomAndOnlyStoredAcksCount() {
        repeat(36 * rounds) {
            val left = MemoryCarrier(rng.nextInt(12))
            val right = MemoryCarrier(rng.nextInt(12))
            for ((envelope, receipt) in items(rng, 30)) {
                for (side in listOf(left, right)) when (rng.nextInt(5)) {
                    0 -> side.close(receipt)
                    1, 2 -> side.add(envelope)
                }
            }
            val room = rng.nextInt(17)
            val a = Encounter(left, true, HOUR, room, bytes(8))
            val b = Encounter(right, false, HOUR, room, bytes(8))
            val log = run(a, b, rng)
            assertTrue(a.complete && b.complete)
            for ((name, side) in listOf('I' to left, 'R' to right)) {
                val waiting = mutableSetOf<Id>()
                val stored = mutableListOf<Id>()
                var data = 0
                for ((from, raw) in log) when (val frame = Frame.decode(raw)) {
                    is Frame.Data -> if (from == name) {
                        assertTrue(++data <= room)
                        assertTrue(waiting.add(frame.envelope.id))
                        assertTrue(waiting.size <= WINDOW)
                    }
                    is Frame.Ack -> if (from != name) {
                        assertTrue(waiting.remove(frame.id))
                        if (frame.status == STORED) stored.add(frame.id)
                    }
                    else -> Unit
                }
                assertTrue(waiting.isEmpty())
                assertEquals(stored, side.takenIds)
            }
        }
    }

    @Test fun evictionAndSlidingQuotasFollowTheObservedHistory() {
        val window = StoredWindow(limit = 6, share = 2, ceiling = 9, span = 30)
        val history = mutableListOf<Pair<Long, String>>()
        var now = 0L
        repeat(500 * rounds) {
            now += rng.nextInt(6)
            val giver = rng.nextInt(6).toString()
            history.removeAll { now - it.first >= 30 }
            val accept = history.size < 6 || (history.size < 9 && history.count { it.second == giver } < 2)
            assertEquals(accept, window.allows(now, giver))
            if (accept) {
                window.stored(now, giver)
                history += now to giver
            }
            val holdings = List(rng.nextInt(7)) { i ->
                Holding(i.toString(), 1 + rng.nextInt(6), now - Limits.MIN_STAY_MILLIS + rng.nextInt(5) - 2)
            }
            val mine = holdings.find { it.via == giver }?.count ?: 0
            val largest = holdings.maxOfOrNull { it.count } ?: 0
            val candidates = if (largest > mine + 1) holdings.filter { it.count == largest }
                else holdings.filter { it.count >= mine && it.oldest <= now - Limits.MIN_STAY_MILLIS }
            val loser = Eviction.loser(holdings, giver, now)
            if (candidates.isEmpty()) assertNull(loser)
            else assertEquals(candidates.minOf { it.oldest }, candidates.single { it.via == loser }.oldest)
        }
    }
}
