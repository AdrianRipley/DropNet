// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.security.MessageDigest
import java.util.UUID

/** Second review (2026-12-16): clock mark, replay, relay copy cap, plaintext block, contacts, open budget. */
class SealedPolicyTest {
    private fun key(label: String) = MessageDigest.getInstance("SHA-256").digest("DropNet test vector $label".toByteArray())
    private val alice = LocalIdentity(key("alice ed"), key("alice x"))
    private val bob = LocalIdentity(key("bob ed"), key("bob x"))
    private val mallory = LocalIdentity(key("mallory ed"), key("mallory x"))
    private val now = 1_765_300_000_000L
    private val hour = 3_600_000L
    private val day = 24 * hour

    private class MemoryLog : SealedReplayLog {
        val rows = mutableMapOf<Pair<String, UUID>, Long>()
        private fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }
        override fun contains(sender: ByteArray, id: UUID) = (hex(sender) to id) in rows
        override fun record(sender: ByteArray, id: UUID, until: Long) { rows[hex(sender) to id] = until }
        fun prune(now: Long) { rows.values.removeIf { it <= SealedClock.pruneBefore(now) } }
    }

    // ------------------------------------------------------------ clock

    @Test fun clockMarkAdvancesAndSurvivesSmallRollback() {
        assertEquals(SealedClock.Reading(now, now, false), SealedClock.read(null, now))
        assertEquals(SealedClock.Reading(now + 5, now + 5, false), SealedClock.read(now, now + 5))
        // Rollback within the bound: the mark is used, so replay records still apply.
        assertEquals(SealedClock.Reading(now, now, false), SealedClock.read(now, now - hour))
        assertEquals(SealedClock.Reading(now, now, false), SealedClock.read(now, now - SealedClock.MAX_LEAD_MILLIS))
    }

    @Test fun singleForwardJumpCannotBlockReceptionForever() {
        val me = bob
        val jumped = now + 30 * day // bad clock once, then corrected
        var mark: Long? = SealedClock.read(null, jumped).mark
        val reading = SealedClock.read(mark, now)
        assertTrue(reading.glitch)
        assertEquals(now, reading.now)
        mark = reading.mark
        val frame = Sealed.seal(alice, me.public, UUID.randomUUID(), now, hour, 8, "dopo il salto").forwarded(now)
        val opened = SealedReceive.receive(frame, me, SealedClock.read(mark, now + 1).now, { alice.public }, MemoryLog())
        assertTrue(opened is SealedReceive.Outcome.Delivered)
    }

    @Test fun replayRecordsOutliveBoundedForwardJump() {
        val log = MemoryLog()
        val frame = Sealed.seal(alice, bob.public, UUID.randomUUID(), now, hour, 8, "x").forwarded(now)
        assertTrue(SealedReceive.receive(frame, bob, now, { alice.public }, log) is SealedReceive.Outcome.Delivered)
        // Clock jumps forward 20 h (below the bound) and prunes, then returns: the record must remain.
        log.prune(now + 20 * hour)
        val back = SealedClock.read(now + 20 * hour, now + 1)
        assertFalse(back.glitch)
        log.prune(back.now)
        assertTrue(log.contains(alice.public.routingId, frame.id))
        // With the mark, the frame is expired anyway; without the mark it would still be rejected as a replay.
        assertTrue(SealedReceive.receive(frame, bob, now + 1, { alice.public }, log) == SealedReceive.Outcome.Duplicate)
    }

    // ------------------------------------------------------------ replay

    @Test fun replayRejectedAfterFirstDelivery() {
        val log = MemoryLog()
        val frame = Sealed.seal(alice, bob.public, UUID.randomUUID(), now, hour, 8, "ciao").forwarded(now)
        val first = SealedReceive.receive(frame, bob, now, { alice.public }, log)
        assertEquals("ciao", (first as SealedReceive.Outcome.Delivered).opened.text)
        assertEquals(frame.expires + Sealed.REPLAY_GRACE_MILLIS, log.rows.values.single())
        // Same copy again, or via a different path (more hops): duplicate, nothing new recorded.
        assertSame(SealedReceive.Outcome.Duplicate, SealedReceive.receive(frame, bob, now + 1, { alice.public }, log))
        assertSame(SealedReceive.Outcome.Duplicate, SealedReceive.receive(frame.forwarded(now), bob, now + 2, { alice.public }, log))
        assertEquals(1, log.rows.size)
        // Rejections never reserve a replay row.
        val spam = Sealed.seal(mallory, bob.public, UUID.randomUUID(), now, hour, 8, "spam")
        val r = SealedReceive.receive(spam, bob, now, { rid -> if (rid.contentEquals(alice.public.routingId)) alice.public else null }, log)
        assertEquals(Sealed.Reason.UNKNOWN_SENDER, (r as SealedReceive.Outcome.Rejected).reason)
        assertEquals(1, log.rows.size)
    }

    // ------------------------------------------------------------ relay copy cap

    @Test fun relayCopiesPerIdAreCapped() {
        val frame = Sealed.seal(alice, bob.public, UUID.randomUUID(), now, hour, 8, "x")
        val junk1 = frame.copy(body = ByteArray(frame.body.size))
        val junk2 = frame.copy(body = ByteArray(frame.body.size) { 1 })
        val other = Sealed.seal(alice, bob.public, UUID.randomUUID(), now, hour, 8, "y")
        val stored = mutableListOf(other.relayKey())
        assertTrue(SealedRelayPolicy.mayStore(junk1, stored)); stored += junk1.relayKey()
        // The genuine copy still fits after one junk copy with the same clear id.
        assertTrue(SealedRelayPolicy.mayStore(frame, stored)); stored += frame.relayKey()
        assertEquals(AbuseLimits.SEALED_COPIES_PER_ID, 2)
        assertFalse(SealedRelayPolicy.mayStore(junk2, stored))
        // An identical copy is left to dedup (reported as duplicate, not refused here).
        assertTrue(SealedRelayPolicy.mayStore(frame.forwarded(now), stored))
    }

    // ------------------------------------------------------------ plaintext block

    @Test fun plaintextBlockedToAndFromContacts() {
        val routes = setOf(alice.public.routingUuid)
        val stranger = UUID.randomUUID()
        assertFalse(PlaintextPolicy.mayQueueLocal(alice.public.routingUuid, routes))
        assertTrue(PlaintextPolicy.mayQueueLocal(stranger, routes))
        assertFalse(PlaintextPolicy.mayDeliver(alice.public.routingUuid, routes))
        assertTrue(PlaintextPolicy.mayDeliver(stranger, routes))
        assertTrue(PlaintextPolicy.ownBlocked(true, alice.public.routingUuid, routes))
        assertFalse(PlaintextPolicy.ownBlocked(false, alice.public.routingUuid, routes)) // relayed copies still flow
        assertFalse(PlaintextPolicy.ownBlocked(true, stranger, routes))
    }

    // ------------------------------------------------------------ contacts

    private fun List<Contact>.apply(o: ContactRules.Outcome) = o.write?.let { w -> filter { it.petname != w.petname } + w } ?: this

    @Test fun contactTransitions() {
        var book = emptyList<Contact>()
        var o = ContactRules.add(book, " Alice ", alice.public, bob.public)
        assertEquals(AddResult.ADDED, o.result); book = book.apply(o)
        assertEquals(ContactState.PENDING, book.single().state)
        assertEquals(AddResult.UNCHANGED, ContactRules.add(book, "Alice", alice.public, bob.public).result)

        // Pending + different key under the same name: replaced, still Pending, old key gone.
        o = ContactRules.add(book, "Alice", mallory.public, bob.public)
        assertEquals(AddResult.REPLACED, o.result); book = book.apply(o)
        assertEquals(mallory.public, book.single().key); assertNull(book.single().pendingKey)
        assertEquals(ContactState.PENDING, book.single().state)
        o = ContactRules.add(book, "Alice", alice.public, bob.public); book = book.apply(o)
        assertEquals(AddResult.REPLACED, o.result)

        // Pending -> Verified.
        book = listOf(ContactRules.verify(book.single()))
        assertEquals(ContactState.VERIFIED, book.single().state)

        // Verified + different key: KEY_CHANGED, old pin kept, new key pending.
        o = ContactRules.add(book, "Alice", mallory.public, bob.public)
        assertEquals(AddResult.KEY_CHANGED, o.result); book = book.apply(o)
        assertEquals(ContactState.KEY_CHANGED, book.single().state)
        assertEquals(alice.public, book.single().key); assertEquals(mallory.public, book.single().pendingKey)
        assertEquals(AddResult.UNCHANGED, ContactRules.add(book, "Alice", mallory.public, bob.public).result)
        assertEquals(AddResult.UNCHANGED, ContactRules.add(book, "Alice", alice.public, bob.public).result)
        assertEquals(ContactState.KEY_CHANGED, book.single().state)

        // Re-verify adopts the new key.
        book = listOf(ContactRules.verify(book.single()))
        assertEquals(ContactState.VERIFIED, book.single().state)
        assertEquals(mallory.public, book.single().key); assertNull(book.single().pendingKey)

        assertEquals(AddResult.DUPLICATE_KEY, ContactRules.add(book, "Other", mallory.public, bob.public).result)
        assertEquals(AddResult.SELF, ContactRules.add(book, "Me", bob.public, bob.public).result)
        assertThrows(IllegalArgumentException::class.java) { ContactRules.add(book, "  ", alice.public, null) }
        assertThrows(IllegalArgumentException::class.java) { ContactRules.add(book, "x".repeat(41), alice.public, null) }
    }

    // ------------------------------------------------------------ destination DoS budget

    @Test fun sealedOpensAreBudgetedPerLinkAndNodeWide() {
        val gate = SealedOpenGate(RelayRateLimit(maxPerWindow = 5, windowMillis = 1000))
        val link1 = EncounterBudget(maxData = 64, maxStored = 32, maxOpens = 3)
        repeat(3) { assertTrue(gate.tryOpen(link1, 0)) }
        assertFalse(gate.tryOpen(link1, 1))
        assertEquals(3, link1.opens)
        // A reconnect (fresh link budget) still hits the node-wide window.
        val link2 = EncounterBudget(maxData = 64, maxStored = 32, maxOpens = 3)
        repeat(2) { assertTrue(gate.tryOpen(link2, 2)) }
        assertFalse(gate.tryOpen(link2, 3))
        assertEquals(2, link2.opens) // refused attempts charge nothing
        assertTrue(gate.tryOpen(link2, 1000)) // next window
        // Defaults are bounded.
        assertTrue(AbuseLimits.ENCOUNTER_MAX_SEALED_OPENS in 1..AbuseLimits.ENCOUNTER_MAX_DATA)
        assertTrue(AbuseLimits.NODE_MAX_SEALED_OPENS_PER_WINDOW >= AbuseLimits.ENCOUNTER_MAX_SEALED_OPENS)
    }
}
