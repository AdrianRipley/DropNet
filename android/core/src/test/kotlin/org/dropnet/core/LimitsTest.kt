// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.util.Random

/** The rules of protocol/SPEC.md, section 11, and the choices of sections 3, 5 and 8, as pure functions. */
class LimitsTest {
    private val now = 1_000 * HOUR_MILLIS

    @Test fun roomIsRoundedDownAndNeverAboveTheLimitOfALink() {
        assertEquals(listOf(0, 0, 4, 4, 8, 8, 16, 32, 32, 64, 64, 64),
            listOf(0, 3, 4, 7, 8, 15, 31, 32, 63, 64, 65, 512).map(Limits::room))
    }

    @Test fun expiryIsSpreadAndRoundedUpToTheHour() {
        val random = Random(1)
        for ((days, spread) in listOf(1 to 6, 3 to 12, 7 to 12)) {
            val hours = List(4_000) { Limits.expires(now, days, random) - now / HOUR_MILLIS }
            assertEquals(days * 24L - spread + 1, hours.min())
            assertEquals(days * 24L + spread, hours.max())
            assertTrue(hours.all { it <= MAX_AHEAD_HOURS })
        }
        // Exactly on the hour nothing is added.
        assertEquals(now / HOUR_MILLIS + 24, Limits.expires(now, 1, object : Random() { override fun nextDouble() = 0.5 }))
        assertThrows(IllegalArgumentException::class.java) { Limits.expires(now, 2, random) }
    }

    @Test fun receiptsWaitTenToSixtyMinutes() {
        val random = Random(5)
        val delays = List(2_000) { Limits.receiptDelay(random) }
        assertTrue(delays.min() in 600_000..660_000 && delays.max() in 3_540_000 until 3_600_000)
    }

    @Test fun aSenderRetriesAnAllZeroReceiptSecret() {
        val source = object : java.security.SecureRandom() {
            var draws = 0
            override fun nextBytes(bytes: ByteArray) {
                check(++draws <= 3)
                bytes.fill(0)
                if (draws == 3) bytes[15] = 1
            }
        }
        assertArrayEquals(ByteArray(15) + 1.toByte(), Limits.secret(source))
        assertEquals(3, source.draws)
    }

    @Test fun expiryOffsetsIncludeBothEndsBeforeRounding() {
        for ((days, hours) in listOf(1 to 6, 3 to 12, 7 to 12)) {
            val middle = now / HOUR_MILLIS + 24 * days
            assertEquals(middle - hours, Limits.expires(now, days, object : Random() { override fun nextDouble() = 0.0 }))
            assertEquals(middle + hours + 1, Limits.expires(now + 1, days, object : Random() {
                override fun nextDouble() = Math.nextDown(1.0)
            }))
        }
    }

    @Test fun offersAreChosenAtRandomAndGoInRandomOrder() {
        val ids = items(Random(1), 100).map { it.first.id }
        val orders = HashSet<List<Id>>()
        val times = HashMap<Id, Int>()
        val firsts = HashMap<Id, Int>()
        for (seed in 0L until 2_000) {
            val chosen = Limits.offers(ids, 10, Random(seed))
            assertEquals(10, chosen.toSet().size)
            assertTrue(ids.containsAll(chosen))
            orders += chosen
            for (id in chosen) times.merge(id, 1, Int::plus)
            firsts.merge(chosen[0], 1, Int::plus)
        }
        // No envelope is preferred, whatever its place in the list given: each is chosen about 200 times, and first about 20.
        assertTrue(ids.all { times.getValue(it) in 140..260 })
        assertTrue(ids.all { (firsts[it] ?: 0) in 5..45 })
        assertTrue(orders.size > 1_990)
        assertEquals(ids.toSet(), Limits.offers(ids, 256, Random(0)).toSet())
        assertNotEquals(ids, Limits.offers(ids, 256, Random(0)))
        assertEquals(emptyList<Id>(), Limits.offers(ids, 0, Random(0)))
    }

    @Test fun clockIsSuspectWithTwoNeighboursAndMoreThanHalf() {
        assertEquals(listOf(false, false, true, true, false, true, false),
            listOf(0 to 0, 1 to 1, 2 to 2, 3 to 2, 4 to 2, 5 to 3, 5 to 1).map { Limits.clockSuspect(it.first, it.second) })
    }

    private fun loser(giver: String, vararg holdings: Holding) = Eviction.loser(holdings.toList(), giver, now)
    private fun hours(ago: Int) = now - ago * HOUR_MILLIS

    @Test fun theNeighbourThatOccupiesMostMakesPlace() {
        assertEquals("b", loser("a", Holding("a", 3, hours(1)), Holding("b", 5, hours(0)), Holding("c", 4, hours(9))))
        // Only if it occupies more than the giver would then.
        assertNull(loser("a", Holding("a", 4, hours(0)), Holding("b", 5, hours(0))))
        assertEquals("b", loser("new", Holding("a", 1, hours(0)), Holding("b", 2, hours(0))))
        assertNull(loser("new", Holding("a", 1, hours(0)), Holding("b", 1, hours(0))))
        assertNull(loser("a"))
    }

    @Test fun otherwiseTheOldestThatStayedTwoHours() {
        assertEquals("c", loser("a", Holding("a", 4, hours(1)), Holding("b", 5, hours(3)), Holding("c", 4, hours(4))))
        // Not from a neighbour that occupies less than the giver, and not before two hours.
        assertEquals("b", loser("a", Holding("a", 4, hours(1)), Holding("b", 5, hours(2)), Holding("c", 3, hours(9))))
        assertNull(loser("a", Holding("a", 4, hours(1)), Holding("b", 5, now - 2 * HOUR_MILLIS + 1), Holding("c", 3, hours(9))))
        // The giver's own oldest envelope may be the one.
        assertEquals("a", loser("a", Holding("a", 4, hours(3)), Holding("b", 5, hours(1))))
        assertEquals("b", loser("new", Holding("a", 1, hours(2)), Holding("b", 1, hours(3))))
    }

    @Test fun triesAreCountedInAnyTenMinutesWithThosePromised() {
        val tries = Tries()
        assertEquals(256, tries.left(0, "a"))
        tries.reserve("a", 64)
        tries.reserve("b", 64)
        assertEquals(192 to 256, tries.left(0, "a") to tries.left(0, "c"))
        repeat(64) { tries.use(1_000, "a") }
        tries.giveBack("b", 60)
        repeat(4) { tries.use(2_000, "b") }
        // 68 used in all: 64 by a, 4 by b.
        assertEquals(listOf(192, 252, 256), listOf("a", "b", "c").map { tries.left(2_000, it) })
        assertEquals(192, tries.left(600_999, "a"))
        assertEquals(256 to 252, tries.left(601_000, "a") to tries.left(601_000, "b"))
        assertEquals(256, tries.left(602_000, "b"))
    }

    @Test fun oneNeighbourGetsHalfOfTheTriesAndAllTogetherNoMoreThanTheLimit() {
        val tries = Tries()
        repeat(256) {
            tries.reserve("a", 1)
            tries.use(0, "a")
        }
        assertEquals(0 to 256, tries.left(0, "a") to tries.left(0, "b"))
        tries.reserve("b", 200)
        assertEquals(listOf(0, 56, 56), listOf("a", "b", "c").map { tries.left(0, it) })
        tries.reserve("c", 56)
        assertEquals(0, tries.left(0, "d"))
        tries.giveBack("c", 56)
        tries.giveBack("b", 200)
        assertEquals(256, tries.left(0, "d"))
        assertEquals(0, tries.left(599_999, "a"))
        assertEquals(256, tries.left(600_000, "a"))
    }

    @Test fun aWindowIsFullAtItsLimitForTenMinutes() {
        val window = Window(3)
        repeat(3) {
            assertFalse(window.full(it * 1_000L))
            window.add(it * 1_000L)
        }
        assertTrue(window.full(599_999))
        assertFalse(window.full(600_000))
        window.add(600_000)
        assertTrue(window.full(600_500))
        assertFalse(window.full(601_000))
    }

    @Test fun storedEnvelopesAreCountedInAnyTenMinutesWithAShareForEachNeighbour() {
        val window = StoredWindow()
        repeat(256) {
            assertTrue(window.allows(it.toLong(), "a"))
            window.stored(it.toLong(), "a")
        }
        assertFalse(window.allows(300, "a"))
        // Another neighbour still has its share, the greedy one has not.
        repeat(8) {
            assertTrue(window.allows(300, "b"))
            window.stored(300, "b")
        }
        assertFalse(window.allows(300, "b"))
        for (n in 0 until 31) repeat(8) { window.stored(301, "n$n") }
        assertEquals(512, 256 + 8 + 31 * 8)
        assertFalse("never more than 512", window.allows(302, "last"))
        // The first neighbour comes back when less than its share is left in the last ten minutes.
        assertFalse(window.allows(600_247, "a"))
        assertTrue(window.allows(600_248, "a"))
        assertTrue(window.allows(600_301, "last"))
    }
}
