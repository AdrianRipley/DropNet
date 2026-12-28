// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.junit.Assert.*
import org.junit.Test
import org.dropnet.core.GattFrames
import org.dropnet.core.Session.Outcome
import org.dropnet.demo.BleSetup.Stage

class BlePolicyTest {
    @Test fun anOfferCannotCancelScanBackoff() {
        val windows = BleWindows()
        windows.tick(0, true, false)
        windows.failed(1)
        windows.offer()
        assertEquals(10_001, windows.tick(2, true, false))
        assertNull(windows.mode)
    }

    @Test fun powerChangesCannotCancelScanBackoff() {
        val windows = BleWindows()
        windows.tick(0, true, false)
        windows.failed(1)
        assertEquals(10_001, windows.tick(2, false, false))
        assertNull(windows.mode)
    }

    @Test fun noTwoRolesForTheSameAddress() {
        val slots = BleSlots<Int>()
        assertTrue(slots.call(1, 0))
        assertFalse(slots.subscribe(1, 20))
        slots.ended(1, true)
        assertTrue(slots.subscribe(1, 21))
    }

    @Test fun unrelatedEndCannotReleaseTheOnlyCaller() {
        val slots = BleSlots<Int>()
        assertTrue(slots.call(1, 0))
        slots.ended(2, true)
        assertFalse(slots.call(3, 10))
    }

    @Test fun groupedCallsStillRespectTheThreeLinkCeiling() {
        val slots = BleSlots<Int>(29)
        assertTrue(slots.call(1, 0))
        assertFalse(slots.call(1, 1))
        assertTrue(slots.call(2, 1))
        assertTrue(slots.full)
        assertTrue(slots.subscribe(3, 2))
        assertFalse(slots.subscribe(4, 3))
        slots.ended(2, true)
        assertTrue(slots.subscribe(4, 4))
        assertFalse(slots.call(5, 4000))
        slots.ended(3, false)
        assertTrue(slots.call(5, 4000))
    }

    @Test fun smallAndOlderDevicesKeepOneCaller() {
        for (slots in listOf(BleSlots<Int>(28), BleSlots<Int>(36, lowRam = true))) {
            assertTrue(slots.call(1, 0))
            assertFalse(slots.call(2, 0))
            assertTrue(slots.subscribe(3, 0))
        }
        val small = BleSlots<Int>(36, lowRam = true)
        assertTrue(small.subscribe(1, 0))
        assertFalse(small.subscribe(2, 0))
        assertFalse(small.call(2, 1999))
        assertTrue(small.call(2, 2000))
    }

    @Test fun aListenerNeedsNoRenewalAlarmOrRepeatedStarts() {
        val policy = BleWindows()
        for (time in listOf(0L, 420_000L, 540_000L, 3_600_000L)) {
            assertEquals(Long.MAX_VALUE, policy.tick(time, false, false, listen = true))
            assertTrue(policy.pending)
            assertNull(policy.mode)
        }
        assertEquals("", policy.checkpoint())
        assertEquals(3_601_200L, policy.tick(3_600_000L, true, false, listen = false))
        assertFalse(policy.pending)
        assertEquals(BleWindows.Mode.FAST, policy.mode)
    }

    @Test fun screenChangesAndListenerShareOneRollingBudget() {
        val policy = BleWindows()
        for (time in 0L..120_000L step 100) {
            val active = time % 200 == 0L
            policy.tick(time, active, false, listen = true)
            assertTrue(policy.pending)
            assertTrue(policy.checkpoint().split(',').size <= 4)
        }
        policy.reset()
        val saved = BleWindows(policy.checkpoint())
        assertTrue(saved.tick(120_001, false, false, true) > 120_001)
        assertFalse(saved.pending)
    }

    @Test fun scannerThrottlingSurvivesAnOrderlyRestart() {
        val windows = BleWindows()
        windows.tick(10, false, false, listen = true)
        windows.failed(11, throttled = true, listener = true)
        windows.reset()
        val restored = BleWindows(windows.checkpoint())
        assertEquals(30_011, restored.tick(12, false, false, listen = true))
        assertFalse(restored.pending)
        restored.tick(30_011, false, false, listen = true)
        assertTrue(restored.pending)
    }

    @Test fun throttlingAndUnknownHistoryWaitOutOneWindow() {
        val windows = BleWindows(interruptedAt = 50)
        assertEquals(30_050, windows.tick(51, false, false, true))
        assertFalse(windows.pending)
        windows.tick(30_050, false, false, true)
        assertTrue(windows.pending)
        windows.failed(30_051, throttled = true, listener = true)
        windows.reset()
        windows.offer()
        assertEquals(60_051, windows.tick(30_052, true, false, true))
        assertFalse(windows.pending)
        windows.tick(60_051, false, false, true)
        assertTrue(windows.pending)
    }

    @Test fun noFastScanWhenBusyAndListenerSurvivesItsFailure() {
        val policy = BleWindows()
        policy.tick(0, true, false, true)
        assertTrue(policy.pending)
        assertEquals(BleWindows.Mode.FAST, policy.mode)
        policy.failed(1)
        assertTrue(policy.pending)
        assertEquals(Long.MAX_VALUE, policy.tick(2, true, true, true))
        assertNull(policy.mode)
        assertEquals(10_001, policy.tick(3, true, false, true))
    }

    @Test fun wakeRequiresConsentAndPermissionAndRespectsSystemStop() {
        for (sdk in 26..36) {
            assertEquals(ScanAction.IGNORE, scanAction(sdk, false, true, true, false))
            assertEquals(ScanAction.IGNORE, scanAction(sdk, true, false, false, false))
            assertEquals(ScanAction.IGNORE, scanAction(sdk, true, false, true, true))
            assertEquals(ScanAction.DELIVER, scanAction(sdk, true, true, true, false))
            val cold = if (sdk >= 31) ScanAction.SHORT_JOB else ScanAction.START_SERVICE
            assertEquals(cold, scanAction(sdk, true, false, true, false))
        }
    }

    @Test fun stoppedCallCannotFinishTheNextJobWhenItsCallbackArrivesLate() {
        val runs = ScanRuns()
        var finishes = 0
        val first = runs.start { fail("stopped job finished") }
        assertSame(first, runs.stop())
        val second = runs.start { finishes++ }
        first.done()
        assertTrue(second.active)
        assertFalse(first.active)
        assertEquals(0, finishes)
        second.done()
        second.done()
        assertEquals(1, finishes)
        assertFalse(second.active)
    }

    @Test fun backgroundMatchIsHandedOffOnlyOnceAndCannotFloodTheScheduler() {
        val pending = ScanHandoff<Any>()
        val first = Any()
        val second = Any()
        assertTrue(pending.offer(first, 1))
        assertFalse(pending.offer(second, 2))
        assertSame(first, pending.take())
        assertNull(pending.take())
        assertFalse(pending.offer(second, 30_000))
        assertTrue(pending.offer(second, 30_001))
        pending.expire(first)
        assertSame(second, pending.take())
        pending.reset()
        assertTrue(pending.offer(first, 30_002))
        pending.expire(first)
        assertNull(pending.take())
        pending.reset()
        assertTrue(pending.offer(second, 30_003))
        pending.reset()
        assertNull(pending.take())
    }

    @Test fun rebootNeedsTheAdditionalOptInAndASelectionSurvivesUpdate() {
        val boot = "android.intent.action.BOOT_COMPLETED"
        val update = "android.intent.action.MY_PACKAGE_REPLACED"
        assertFalse(BootReceiver.restart(boot, true, false))
        assertFalse(BootReceiver.restart(boot, false, true))
        assertTrue(BootReceiver.restart(boot, true, true))
        assertFalse(BootReceiver.restart(update, false, true))
        assertTrue(BootReceiver.restart(update, true, false))
        assertFalse(BootReceiver.restart(null, true, true))
    }

    @Test fun batchingRequiresBothCapabilitiesAndFreshConnectableResults() {
        assertEquals(5000, ScanDelivery(true, true).delay)
        assertEquals(0, ScanDelivery(false, true).delay)
        assertEquals(0, ScanDelivery(true, false).delay)
        assertEquals(0, ScanDelivery(false, false).delay)
        assertFalse(freshScan(-1, true))
        assertFalse(freshScan(1, false))
        assertTrue(freshScan(0, true))
        assertTrue(freshScan(15_000, true))
        assertFalse(freshScan(15_001, true))
    }

    @Test fun throttlingPreservesThePlanAndRejectionFallsBackInTwoSteps() {
        val delivery = ScanDelivery(true, true)
        delivery.rejected(true)
        assertEquals(5000, delivery.delay)
        delivery.rejected(false)
        assertEquals(0, delivery.delay)
        assertFalse(delivery.callbackOnly)
        delivery.rejected(false)
        assertTrue(delivery.callbackOnly)
        val simple = ScanDelivery(false, false)
        simple.rejected(false)
        assertTrue(simple.callbackOnly)
    }

    @Test fun unsupportedAdvertisingDoesNotWakeForRetries() {
        val advertising = BleAdvertising()
        advertising.starting(10)
        advertising.result(11, false, unsupported = true)
        assertEquals(Long.MAX_VALUE, advertising.due)
        assertFalse(advertising.awaitingResult)
        val fresh = BleAdvertising()
        fresh.result(11, false)
        assertEquals(10_011, fresh.due)
    }

    @Test fun failedCallReportsOnlyStagesReachedAndDurations() {
        val setup = BleSetup(1000)
        assertEquals(" connect_ms=7", setup.report(1007, Outcome.FAILED))
        setup.advance(Stage.SEARCH, 1010)
        setup.advance(Stage.SEARCH, 1011)
        assertEquals(" connect_ms=10 search_ms=10000", setup.report(11010, Outcome.FAILED))
        setup.advance(Stage.SIZE, 1030)
        val sized = " connect_ms=10 search_ms=20 size_ms=3000"
        assertEquals(sized, setup.report(4030, Outcome.FAILED))
        setup.advance(Stage.SUBSCRIBE, 4030)
        setup.advance(Stage.SIZE, 4040)
        assertEquals("$sized subscribe_ms=15", setup.report(4045, Outcome.FAILED))
        setup.advance(Stage.FIRST_FRAME, 4045)
        assertEquals("$sized subscribe_ms=15 first_frame_ms=8000", setup.report(12045, Outcome.FAILED))
        setup.received(4050)
        setup.received(4060)
        assertEquals("$sized subscribe_ms=15 first_frame_ms=5", setup.report(12045, Outcome.FAILED))
        assertEquals("", setup.report(12045, Outcome.MOVED))
        assertEquals("", setup.report(12045, Outcome.IDLE))
    }

    @Test fun searchTimeoutMatchesTheDocumentedReportLine() {
        val setup = BleSetup(50)
        setup.advance(Stage.SEARCH, 470)
        val events = ReportEvents()
        events.add(10420, linkReport(setup, 23, 0, 0, 0, 50, 10470, Outcome.FAILED))
        assertEquals("+10420 ms ble central mtu=23 sent=0 received=0 bytes=0 ms=10420 connect_ms=420 search_ms=10000 FAILED",
            events.lines().single())
        assertEquals("ble peripheral mtu=23 sent=0 received=0 bytes=0 ms=50 FAILED",
            linkReport(null, 23, 0, 0, 0, 10, 60, Outcome.FAILED))
        assertEquals("ble central mtu=517 sent=4 received=4 bytes=6100 ms=1400 MOVED",
            linkReport(setup, 517, 4, 4, 6100, 0, 1400, Outcome.MOVED))
    }

    @Test fun oneResponsePerFrameWhenBothWriteModesAreAvailable() {
        val codec = GattFrames()
        for (mtu in listOf(23, 100, 517)) for (length in listOf(1, 501, 1013, 1024)) {
            val values = codec.split(ByteArray(length), mtu)
            assertEquals(1, values.count { needsResponse(it[0], true) })
            assertTrue(needsResponse(values.last()[0], true))
            assertTrue(values.all { needsResponse(it[0], false) })
        }
    }

    @Test fun aNewJobCannotSkipAPreviousFailurePause() {
        val peers = BlePeers()
        val label = peers.label("peer")
        peers.pauses.Encounter(label, true).ended(1, Outcome.FAILED, false, 0)
        peers.pauses.offered()
        assertFalse(peers.canCall("peer", 10_000))
        assertTrue(peers.canCall("peer", 10_001))
        assertTrue(peers.canCall("other", 2))
    }
}
