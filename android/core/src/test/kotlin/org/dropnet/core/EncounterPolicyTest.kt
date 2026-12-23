// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test

class EncounterPolicyTest {
    @Test fun directDeliveryPrecedesAFullRelayQueue() {
        val relays = List(AbuseLimits.ENCOUNTER_MAX_DATA) { "relay$it" }
        val order = mixOffers(listOf("direct1", "direct2"), listOf("own"), emptyList(), relays, java.util.Random(1))
        assertEquals(listOf("direct1", "direct2", "own"), order.take(3))
        val queue = OfferQueue(order, { it == "own" })
        val sent = generateSequence { queue.next() }.toList()
        assertEquals(AbuseLimits.ENCOUNTER_MAX_OFFERS, sent.size)
        assertTrue(sent.containsAll(listOf("direct1", "direct2", "own")))
    }

    @Test fun ownCopiesLeaveEarlyButNotRecognisably() {
        val own = List(3) { "own$it" }
        val sealed = List(100) { "sealed$it" }
        val plain = List(20) { "plain$it" }
        val positions = mutableSetOf<Int>()
        repeat(50) { seed ->
            val order = mixOffers(listOf("direct"), own, sealed, plain, java.util.Random(seed.toLong()))
            assertEquals((listOf("direct") + own + sealed + plain).toSet(), order.toSet())
            assertEquals(124, order.size)
            assertEquals("direct", order.first())
            assertTrue(own.all { order.indexOf(it) <= 1 + 3 + 3 + 8 })
            assertTrue(order.takeLast(20).all { it.startsWith("plain") })
            positions += order.indexOf("own0")
        }
        assertTrue(positions.size > 5) // not always in front
        assertEquals(own.toSet(), mixOffers(emptyList(), own, emptyList(), emptyList(), java.util.Random(1)).toSet())
    }

    @Test fun refusalsEndRelayOffersButNotOwnOnes() {
        val queue = OfferQueue(listOf("r1", "r2", "r3", "own1", "r4", "own2"), { it.startsWith("own") }, maxFrames = 56, maxRefusals = 2)
        assertEquals("r1", queue.next()); queue.answered(true)
        assertEquals("r2", queue.next()); queue.answered(false)
        assertEquals("r3", queue.next()); queue.answered(false)
        assertEquals(listOf("own1", "own2"), listOf(queue.next(), queue.next()))
        assertNull(queue.next())
        assertEquals(3, queue.undelivered) // r2, r3 and r4, which was never offered
    }

    @Test fun offersAndRetriesStayBelowTheReceiversLimit() {
        val queue = OfferQueue(List(100) { it }, { false })
        var sent = 0
        while (queue.next() != null) { sent++; if (sent % 5 == 0) queue.retried(); queue.answered(true) }
        assertTrue(sent + sent / 5 in AbuseLimits.ENCOUNTER_MAX_OFFERS..AbuseLimits.ENCOUNTER_MAX_DATA)
        assertEquals(100 - sent, queue.remaining)
    }

    @Test fun pauseGrowsOnlyWhileNothingMoves() {
        val pause = ReconnectPause()
        var now = 0L
        val idle = List(7) { pause.record("a", now, 1, ReconnectPause.Outcome.IDLE).also { now += it } }
        assertEquals(listOf(10_000L, 20_000L, 40_000L, 80_000L, 160_000L, 300_000L, 300_000L), idle)
        pause.record("a", now, 1, ReconnectPause.Outcome.IDLE)
        assertTrue(pause.blocked("a", now + 299_999, 1))
        assertFalse(pause.blocked("a", now + 300_000, 1))
        // A new local copy ends the long pause, not the first ten seconds.
        assertTrue(pause.blocked("a", now + 9_999, 2))
        assertFalse(pause.blocked("a", now + 10_000, 2))
        assertEquals(10_000L, pause.record("a", now, 2, ReconnectPause.Outcome.MOVED))
        assertEquals(listOf(10_000L, 20_000L, 40_000L, 60_000L, 60_000L),
            List(5) { pause.record("b", now, 1, ReconnectPause.Outcome.FAILED) })
        assertTrue(pause.blocked("b", now + 59_999, 2)) // failures are not cured by new copies
        assertFalse(pause.blocked("never met", now, 1))
        repeat(300) { pause.record("peer$it", now, 1, ReconnectPause.Outcome.IDLE) }
        assertEquals(128, pause.size)
        pause.clear()
        assertEquals(0, pause.size)
    }

    @Test fun hopCountDoesNotPointToTheAuthor() {
        val alice = LocalIdentity.generate()
        val bob = LocalIdentity.generate()
        val random = java.util.Random(1)
        val frame = Sealed.seal(alice, bob.public, 1000, 60_000, 11, "x")
        assertEquals(setOf(1, 2, 3, 4), (0..HopCover.MAX_START).map { HopCover.outgoing(frame, true, it, 1000, random).hops }.toSet())
        assertEquals(4, HopCover.outgoing(frame, true, 99, 1000, random).hops)
        val relayed = frame.copy(hops = 3)
        val hops = List(200) { HopCover.outgoing(relayed, false, 0, 1000, random).hops }
        assertEquals(setOf(3, 4), hops.toSet())
        assertTrue(hops.count { it == 3 } in 25..80)
        assertEquals(frame.id, HopCover.outgoing(relayed, false, 0, 1000, random).id)
        // Neither rule can carry a copy past its limit or its life, or let one leave with zero hops.
        val spent = frame.copy(hops = 11)
        repeat(50) { assertThrows(IllegalArgumentException::class.java) { HopCover.outgoing(spent, false, 0, 1000, random) } }
        assertThrows(IllegalArgumentException::class.java) { HopCover.outgoing(relayed, false, 0, 61_000, random) }
        repeat(50) { assertEquals(1, HopCover.outgoing(frame, false, 0, 1000, random).hops) }
    }
}
