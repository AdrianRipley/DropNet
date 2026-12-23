// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.assertEquals
import org.junit.Test

class GuardedClockTest {
    private val now = 1_765_300_000_000L
    private val hour = 3_600_000L

    @Test fun theMarkAdvancesAndSurvivesAStepBack() {
        assertEquals(GuardedClock.Reading(now, now, false), GuardedClock.read(null, now))
        assertEquals(GuardedClock.Reading(now + 5, now + 5, false), GuardedClock.read(now, now + 5))
        assertEquals(GuardedClock.Reading(now, now, false), GuardedClock.read(now, now - hour))
        assertEquals(GuardedClock.Reading(now, now, false), GuardedClock.read(now, now - GuardedClock.MAX_LEAD_MILLIS))
    }

    @Test fun oneWrongJumpForwardDoesNotBlockForEver() {
        val mark = GuardedClock.read(null, now + 30 * 24 * hour).mark
        assertEquals(GuardedClock.Reading(now, now, true), GuardedClock.read(mark, now))
    }
}
