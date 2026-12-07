// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test

class ScanScheduleTest {
    private val config = ScanScheduleConfig(windowMillis = 5_000, idlePauseMillis = 20_000,
        boostWindowMillis = 2_000, boostPauseMillis = 1_000, boostMillis = 30_000)

    @Test fun idleCycleStartsLowPowerThenPauses() {
        val s = ScanSchedule(config)
        val first = s.tick(0, false)
        assertEquals(ScanAction.Start(ScanMode.LOW_POWER), first.action)
        assertEquals(5_000, first.nextCheckAt)
        assertEquals(ScanAction.None, s.tick(4_999, false).action)
        val stop = s.tick(5_000, false)
        assertEquals(ScanAction.Stop, stop.action)
        assertEquals(25_000, stop.nextCheckAt)
        assertEquals(ScanAction.None, s.tick(24_999, false).action)
        assertEquals(ScanAction.Start(ScanMode.LOW_POWER), s.tick(25_000, false).action)
    }

    @Test fun peerSeenSwitchesToBalancedForBoostOnly() {
        val s = ScanSchedule(config)
        s.tick(0, false); s.peerSeen(1_000)
        assertEquals(ScanAction.Stop, s.tick(5_000, false).action)
        val boost = s.tick(6_000, false)
        assertEquals(ScanAction.Start(ScanMode.BALANCED), boost.action)
        assertEquals(8_000, boost.nextCheckAt)
        var now = 6_000L
        var lastStart: ScanAction? = null
        while (now < 100_000) {
            val d = s.tick(now, false)
            if (d.action is ScanAction.Start) lastStart = d.action
            now = d.nextCheckAt
        }
        assertEquals(ScanAction.Start(ScanMode.LOW_POWER), lastStart)
    }

    @Test fun neverExceedsStartQuotaEvenWithZeroPause() {
        val tight = ScanScheduleConfig(windowMillis = 1, idlePauseMillis = 0, boostWindowMillis = 1, boostPauseMillis = 0,
            boostMillis = 0, maxStarts = 4)
        val s = ScanSchedule(tight)
        val startTimes = mutableListOf<Long>()
        var now = 0L
        while (now < 300_000) {
            val d = s.tick(now, false)
            if (d.action is ScanAction.Start) startTimes.add(now)
            assertTrue(d.nextCheckAt > now)
            now = d.nextCheckAt
        }
        assertTrue(startTimes.size > 10)
        for (t in startTimes) assertTrue(startTimes.count { it in t until t + 30_000 } <= 4)
    }

    @Test fun activeLinkStopsScanAndSuppressesStarts() {
        val s = ScanSchedule(config)
        s.tick(0, false)
        assertEquals(ScanAction.Stop, s.tick(100, true).action)
        assertFalse(s.scanning)
        assertEquals(ScanAction.None, s.tick(60_000, true).action)
        assertTrue(s.tick(60_000, false).action is ScanAction.Start)
    }

    @Test fun failedStartWaitsForPauseAndCountsTowardQuota() {
        val s = ScanSchedule(config)
        s.tick(0, false); s.startFailed(10)
        assertFalse(s.scanning)
        assertEquals(1, s.startsInWindow(10))
        assertEquals(20_010, s.tick(10, false).nextCheckAt)
        assertEquals(0, s.startsInWindow(30_000))
    }

    @Test fun resetKeepsQuotaHistory() {
        val s = ScanSchedule(ScanScheduleConfig(windowMillis = 1, idlePauseMillis = 0, maxStarts = 1))
        assertTrue(s.tick(0, false).action is ScanAction.Start)
        s.reset()
        val d = s.tick(10, false)
        assertEquals(ScanAction.None, d.action)
        assertEquals(30_000, d.nextCheckAt)
    }

    @Test fun defaultsStayNearTenPercentIdleDutyAndWithinQuota() {
        val s = ScanSchedule()
        var now = 0L; var scanned = 0L; var since = 0L; var starts = 0
        while (now < 3_600_000) {
            val d = s.tick(now, false)
            if (d.action is ScanAction.Start) { starts++; since = now }
            if (d.action == ScanAction.Stop) scanned += now - since
            now = d.nextCheckAt
        }
        val duty = scanned.toDouble() / now
        assertTrue("duty $duty", duty in 0.05..0.11)
        assertTrue(starts <= 3_600_000 / 30_000 * 4)
    }

    @Test(expected = IllegalArgumentException::class) fun rejectsQuotaAtPlatformLimit() {
        ScanScheduleConfig(maxStarts = 5)
    }
}
