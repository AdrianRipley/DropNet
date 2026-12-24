// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.dropnet.core.Session.Outcome.*
import org.junit.Assert.*
import org.junit.Test

class ReconnectPauseTest {
    @Test fun nothingMovedMeansALongPauseUnlessThereIsNews() {
        val pause = ReconnectPause()
        repeat(3) { assertEquals(900_000L, pause.record("a", 0, 7, IDLE)) } // it does not grow
        assertTrue(pause.blocked("a", 899_999, 7))
        assertFalse(pause.blocked("a", 900_000, 7))
        // Newer than the start of that encounter: only the first ten seconds remain.
        assertTrue(pause.blocked("a", 9_999, 8))
        assertFalse(pause.blocked("a", 10_000, 8))
        // Others cannot find this device: it calls more often.
        assertEquals(300_000L, pause.record("a", 0, 7, IDLE, hidden = true))
        assertTrue(pause.blocked("a", 299_999, 7))
        assertFalse(pause.blocked("a", 300_000, 7))
        assertFalse(pause.blocked("never met", 0, 7))
    }

    @Test fun failuresDoubleAndNewsDoesNotCureThem() {
        val pause = ReconnectPause()
        assertEquals(listOf(10_000L, 20_000L, 40_000L, 80_000L, 160_000L, 300_000L, 300_000L),
            List(7) { pause.record("a", 0, it.toLong(), FAILED, hidden = it % 2 == 0) })
        assertTrue(pause.blocked("a", 299_999, 99))
        assertFalse(pause.blocked("a", 300_000, 99))
        assertEquals(10_000L, pause.record("a", 0, 1, MOVED))
        assertTrue(pause.blocked("a", 9_999, 99))
        assertFalse(pause.blocked("a", 10_000, 1))
        assertEquals(10_000L, pause.record("a", 0, 1, FAILED)) // a success starts the count again
    }

    @Test fun jitterIsAddedToBothEnds() {
        val pause = ReconnectPause()
        assertEquals(902_999L, pause.record("a", 1_000, 1, IDLE, 2_999))
        assertTrue(pause.blocked("a", 13_998, 2))
        assertFalse(pause.blocked("a", 13_999, 2))
        assertTrue(pause.blocked("a", 903_998, 1))
        assertFalse(pause.blocked("a", 903_999, 1))
    }

    @Test fun memoryIsBoundedAndAnExpiredEntryLeavesFirst() {
        val pause = ReconnectPause(capacity = 3)
        pause.record("oldest", 0, 1, IDLE)
        pause.record("over", 0, 1, MOVED)
        pause.record("newer", 0, 1, IDLE)
        pause.record("d", 10_000, 1, IDLE) // "over" is no longer useful
        assertTrue(pause.blocked("oldest", 10_000, 1))
        pause.record("e", 10_000, 1, IDLE)
        assertFalse(pause.blocked("oldest", 10_000, 1))
        assertTrue(pause.blocked("newer", 10_000, 1))
        assertEquals(3, pause.size)
        pause.clear()
        assertEquals(0, pause.size)
    }
}
