// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.junit.Assert.*
import org.junit.Test
import org.dropnet.core.GattFrames
import org.dropnet.core.GattSender
import org.dropnet.core.Session
import org.dropnet.core.Session.Outcome
import org.dropnet.demo.BleSetup.Stage
import org.dropnet.demo.BleSetup.Reason

class BlePolicyTest {
    @Test fun delayedDeliveryIsAvoidedWhereTheBatchFloorOutlastsTheSighting() {
        for (sdk in 26..35) assertEquals(5000, ScanDelivery(true, true, sdk).delay)
        for (sdk in 36..37) {
            val scan = ScanDelivery(true, true, sdk)
            assertEquals(0, scan.delay)
            for (age in listOf(19_000L, 39_000L, 79_000L)) {
                assertFalse(freshScan(age, true))
                assertFalse(scan.results(fresh = false, stale = true, listener = true))
                assertFalse(scan.failed)
                assertFalse(scan.callbackOnly)
            }
            scan.rejected(false)
            assertTrue(scan.callbackOnly)
        }
    }

    @Test fun staleBatchFallsBackOnceAndASightingOrARunningScanClearsFailure() {
        val scan = ScanDelivery(true, true, 35)
        scan.rejected(throttled = true)
        assertTrue(scan.failed)
        assertFalse(scan.results(fresh = false, stale = false, listener = true))
        assertTrue(scan.failed)
        assertFalse(scan.results(fresh = false, stale = true, listener = false))
        assertTrue(scan.results(fresh = false, stale = true, listener = true))
        assertTrue(scan.failed)
        assertEquals(0, scan.delay)
        assertFalse(scan.results(fresh = false, stale = true, listener = true))
        assertFalse(scan.callbackOnly)
        assertFalse(scan.results(fresh = true, stale = true, listener = true))
        assertFalse(scan.failed)
        scan.rejected(throttled = true)
        assertTrue(scan.failed)
        scan.settled()
        assertFalse(scan.failed)
        val mixed = ScanDelivery(true, true, 35)
        assertFalse(mixed.results(fresh = true, stale = true, listener = true))
        assertEquals(5000, mixed.delay)
    }

    @Test fun locationOffDropsBothRegistrationsAndResumesWithinQuota() {
        val windows = BleWindows()
        windows.tick(0, true, false, true)
        assertTrue(windows.pending)
        assertEquals(BleWindows.Mode.FAST, windows.mode)
        assertEquals(Long.MAX_VALUE, windows.tick(1, true, false, true, location = false))
        assertFalse(windows.pending)
        assertNull(windows.mode)
        windows.tick(2, true, false, true)
        assertTrue(windows.pending)
        assertEquals("0,0,2,2", windows.checkpoint())
        windows.tick(3, false, false, true, location = false)
        assertEquals(30_000, windows.tick(4, false, false, true))
        assertFalse(windows.pending)
        windows.tick(30_000, false, false, true)
        assertTrue(windows.pending)
        val callback = BleWindows()
        callback.tick(0, false, false)
        callback.tick(1, false, false, location = false)
        assertNull(callback.mode)
        assertEquals(420_002, callback.tick(2, false, false))
    }

    @Test fun advertisingCannotHideFailedScanOrLocation() {
        assertEquals(Host.Radio.ON, radioStatus(true, false, true))
        assertEquals(Host.Radio.ON_SCAN_ONLY, radioStatus(true, false, false))
        assertEquals(Host.Radio.ON_ADVERTISE_ONLY, radioStatus(true, true, true))
        assertEquals(Host.Radio.SCAN_FAILED, radioStatus(true, true, false))
        assertEquals(Host.Radio.LOCATION_OFF, radioStatus(false, true, false))
        assertEquals(Host.Radio.LOCATION_OFF_VISIBLE, radioStatus(false, false, true))
    }

    @Test fun serverFailuresBackOffUntilReady() {
        val retry = BleBackoff()
        for (seconds in listOf(10, 20, 40, 80, 160, 300, 300)) {
            assertEquals(123 + seconds * 1000L, retry.failed(123))
        }
        retry.reset()
        assertEquals(10_456L, retry.failed(456))
    }

    @Test fun stopWhileOpeningStorageInvalidatesTheStartEvenAfterAnotherOptIn() {
        for (backgroundOnly in listOf(false, true)) {
            var allowed = true
            val gate = ParticipationGate(ParticipationMode.BACKGROUND) { allowed }
            val queued = gate.Start(backgroundOnly)
            val opening = gate.Start(backgroundOnly)
            assertNull(opening.open {
                gate.choose(ParticipationMode.PAUSED)
                assertFalse(gate.eligible())
                assertNull(queued.open { fail("opened after stop") })
                gate.choose(ParticipationMode.BACKGROUND)
                "node"
            })
            assertFalse(queued.allowed())
            assertEquals("node", gate.Start(backgroundOnly).open { "node" })
            assertNull(gate.Start(backgroundOnly).open { allowed = false; "node" })
            assertFalse(gate.eligible())
            allowed = true
            gate.choose(ParticipationMode.OPEN)
            assertFalse(gate.eligible())
            assertEquals(!backgroundOnly, gate.Start(backgroundOnly).allowed())
        }
    }

    @Test fun failedStopWriteIsReportedAndCannotReactivateAQueuedJob() {
        val gate = ParticipationGate(ParticipationMode.BACKGROUND) { true }
        val job = gate.Start(true)
        gate.choose(ParticipationMode.PAUSED)
        var writes = 0
        gate.stopSaved(saveStop { writes++; false })
        assertTrue(gate.stopNotSaved)
        assertEquals(2, writes)
        assertFalse(job.allowed())
        assertFalse(gate.eligible())
        assertFalse(gate.Start(false).allowed())
        gate.stopSaved(saveStop { if (++writes == 3) error("interrupted"); true })
        assertFalse(gate.stopNotSaved)
        assertEquals(4, writes)
        assertFalse(gate.eligible())
    }

    @Test fun bothExplicitChoicesSurviveRestartAndOnlyBackgroundCanStartOnUpdate() {
        val update = "android.intent.action.MY_PACKAGE_REPLACED"
        for (background in listOf(true, false)) {
            val saved = mapOf("backgroundWanted" to background, "whileOpenWanted" to !background)
            val restored = participationMode(saved)
            assertEquals(if (background) ParticipationMode.BACKGROUND else ParticipationMode.OPEN, restored)
            assertEquals(background, BootReceiver.restart(update, restored == ParticipationMode.BACKGROUND, true))
        }
        assertEquals(ParticipationMode.BACKGROUND, participationMode(mapOf("backgroundWanted" to true)))
        for (settings in listOf(emptyMap(), mapOf("backgroundWanted" to false),
                mapOf("whileOpenWanted" to true), mapOf("backgroundWanted" to "true"),
                mapOf("backgroundWanted" to false, "whileOpenWanted" to false),
                mapOf("backgroundWanted" to true, "whileOpenWanted" to 1),
                mapOf("backgroundWanted" to true, "whileOpenWanted" to true))) {
            assertEquals(ParticipationMode.PAUSED, participationMode(settings))
        }
    }

    @Test fun timeoutAndCallbackFailureAreNotInferredFromElapsedTime() {
        val setup = BleSetup(0)
        setup.advance(Stage.SEARCH, 10)
        setup.failed(Reason.STAGE_TIMEOUT)
        assertEquals(" connect_ms=10 search_ms=10000 stage=search reason=stage_timeout stage_time=ge10s",
            setup.report(10_010, Outcome.FAILED))
        setup.arrived(Stage.SEARCH, 0, 20)
        assertTrue("search_pending_ms=9990" in setup.report(10_010, Outcome.FAILED))
        setup.dispatched(Stage.SEARCH, 30)
        setup.advance(Stage.SIZE, 30)
        setup.advance(Stage.SUBSCRIBE, 40)
        assertTrue("stage=subscribe reason=stage_timeout search_status=0 search_queue_ms=10" in
            setup.report(10_040, Outcome.FAILED))
        setup.failed(Reason.SETUP_TIMEOUT)
        assertTrue("stage=subscribe reason=setup_timeout" in setup.report(15_000, Outcome.FAILED))
        setup.arrived(Stage.SUBSCRIBE, 133, 500)
        setup.dispatched(Stage.SUBSCRIBE, 10_040)
        setup.failed(Reason.CALLBACK)
        val text = setup.report(10_040, Outcome.FAILED)
        assertTrue("stage=subscribe reason=callback" in text)
        assertTrue("subscribe_status=133 subscribe_queue_ms=9540" in text)
        setup.advance(Stage.FIRST_FRAME, 10_041)
        setup.received(10_042)
        setup.failed(Reason.WRITE_TIMEOUT)
        assertTrue("stage=transfer reason=write_timeout" in setup.report(20_042, Outcome.FAILED))
    }

    @Test fun reportHeaderIncludesOnlyMajorReleaseAndRelativeTime() {
        fun header(os: String) = reportHeader("0.7.0-dev", 4, "abcd", os, ParticipationMode.OPEN,
            Host.Radio.ON_ADVERTISE_ONLY, 1234)
        assertEquals("DropNet 0.7.0-dev build=4 dex=abcd Android 16\n" +
            "role=phone mode=OPEN radio=ON_ADVERTISE_ONLY elapsed_ms=1234", header("16.1.2"))
        assertTrue("Android 8\n" in header("8.1.0"))
        assertTrue("Android ?\n" in header("unexpected"))
    }

    @Test fun batteryCountersSeparateTransportDelayFromQueueAgeAndSumCappedHolds() {
        val metrics = BleMetrics()
        for (age in listOf(-1L, 0, 5000, 5001, 15000, 15001)) metrics.sighting(1, age + 1, age + 2)
        metrics.queued(700)
        metrics.queued(10)
        metrics.attempt(true)
        metrics.ended(true, Outcome.FAILED, 150_000)
        metrics.attempt(false)
        metrics.ended(false, Outcome.MOVED, 1750)
        metrics.attempt(true)
        metrics.ended(true, Outcome.IDLE)
        assertEquals(listOf("ble arrival_le5s=2 arrival_5to15s=2 arrival_gt15s=1 arrival_future=1",
            "ble dispatch_le5s=2 dispatch_5to15s=2 dispatch_gt15s=2 dispatch_future=0",
            "ble calls=2 calls_ok=1 answers=1 answers_ok=1",
            "ble link_wake_s=101 max_setup_queue_ms=700",
            "ble transfers_failed=0 writes_completed=0 durable_acks=0",
            "ble scan_wakes_by_hour=none"), metrics.report())
    }

    @Test fun aRejectedReceiptDoesNotResetThePauseOrCountAsAWrite() {
        val metrics = BleMetrics()
        val pauses = BlePauses()
        pauses.Encounter("peer", true).ended(0, Outcome.FAILED, true, 0)
        var taken = 0L
        val session = object : Session {
            var moved = false
            override fun start() = Unit
            override fun tick() = Unit
            override fun received(frame: ByteArray) { if (frame.last() == 1.toByte()) taken++ }
            override fun poll() = ByteArray(54).also { it[0] = 8; moved = true }
            override val closed: String? = null
            override fun end() = if (moved) Outcome.MOVED else Outcome.FAILED
        }
        val sender = GattSender(GattFrames())
        val encounter = pauses.Encounter("peer", true)
        metrics.attempt(true)
        sender.drain(session, 23, { value ->
            assertEquals(8, value[1].toInt())
            assertTrue(value[0] >= 0)
            val outcome = metrics.finish(session, sender)
            assertEquals(Outcome.FAILED, outcome)
            metrics.ended(true, outcome)
            encounter.ended(10_000, outcome, true, 0)
        }, { fail() })
        assertTrue(pauses.blocked("peer", 29_999))
        assertFalse(pauses.blocked("peer", 30_000))
        assertTrue("ble calls=1 calls_ok=0 answers=0 answers_ok=0" in metrics.report())
        assertTrue("ble transfers_failed=1 writes_completed=0 durable_acks=0" in metrics.report())
        val next = GattSender(GattFrames())
        next.drain(session, 517, {}, { fail() })
        metrics.confirm(next)
        for (status in listOf(0, 1, 2)) {
            metrics.receive(session, byteArrayOf(7, status.toByte())) { mapOf("envelopes_taken" to taken) }
        }
        assertTrue("ble transfers_failed=1 writes_completed=1 durable_acks=1" in metrics.report())
        // A later disconnect can still break this exchange after one valid ACK.
        assertEquals(Outcome.FAILED, metrics.finish(session, next, aborted = true))
        assertTrue("ble transfers_failed=2 writes_completed=1 durable_acks=1" in metrics.report())
    }

    @Test fun backgroundWakesCountBatchesOnceInBoundedRelativeHours() {
        val metrics = BleMetrics()
        metrics.scanWake(-1)
        repeat(30) { metrics.sighting(0, 1, 2) }
        metrics.scanWake(3_599_999)
        metrics.scanWake(3_600_000)
        assertTrue("ble scan_wakes_by_hour=0:2,1:1" in metrics.report())
        for (hour in 2..24) metrics.scanWake(hour * 3_600_000L)
        assertEquals("ble scan_wakes_by_hour=" + (1..24).joinToString(",") { "$it:1" }, metrics.report().last())
    }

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

    @Test fun crossedSubscriptionsChooseTheSameCallerInEitherCallbackOrder() {
        class Phone(nonce: Long) {
            val slots = BleSlots<Int>(36, lowRam = true)
            val hello = byteArrayOf(1, 4, 0) + java.nio.ByteBuffer.allocate(8).putLong(nonce).array() + ByteArray(15)
            var calling = false
            val call = BleCall {
                slots.ended(1, true)
                calling = false
            }
            fun dial() { calling = slots.call(1, 0); assertTrue(calling) }
            fun subscription() = slots.subscribe(1, 1, calling && !call.answered)
            fun write(mtu: Int): List<ByteArray> = GattFrames().split(hello, mtu).also { call.sending(it.first()) }
            fun receive(values: List<ByteArray>): Boolean {
                val codec = GattFrames()
                val frame = values.mapNotNull(codec::accept).single()
                return !calling || call.accept(frame)
            }
        }
        for (mtu in listOf(23, 517)) for (reverse in listOf(true, false)) {
            val a = Phone(0x7f)
            val b = Phone(0x80)
            a.dial()
            b.dial()
            assertTrue(a.subscription())
            assertTrue(b.subscription())
            val first = a.write(mtu)
            val second = b.write(mtu)
            if (reverse) assertFalse(a.receive(second))
            assertTrue(b.receive(first))
            if (!reverse) assertFalse(a.receive(second))
            assertTrue(a.calling)
            assertFalse(b.calling)
            a.call.answered()
            a.slots.ended(1, false)
            assertFalse(a.subscription())
            assertFalse(b.slots.call(1, 5000))
        }
        val tied = Phone(7)
        val same = Phone(7)
        tied.dial()
        same.dial()
        assertTrue(tied.subscription())
        assertTrue(same.subscription())
        val left = tied.write(23)
        val right = same.write(23)
        assertTrue(tied.receive(right))
        assertTrue(same.receive(left))
        val fast = Phone(2)
        val slow = Phone(1)
        fast.dial()
        slow.dial()
        assertTrue(slow.subscription())
        assertTrue(slow.receive(fast.write(23)))
        assertFalse(slow.calling)
        val single = Phone(3)
        assertTrue(single.subscription())
        assertTrue(single.receive(fast.write(517)))
    }

    @Test fun overallLimitAfterSlowConnectionDoesNotHoldOffThePeer() {
        for (spent in listOf(DISCOVERY_MS - 1 to false, DISCOVERY_MS to true)) {
            val setup = BleSetup(0)
            setup.advance(Stage.SEARCH, 15_000 - spent.first)
            setup.failed(Reason.SETUP_TIMEOUT, 15_000)
            assertEquals(spent.second, setup.stalled)
        }
        val setup = BleSetup(0)
        setup.advance(Stage.SEARCH, 100)
        setup.failed(Reason.STAGE_TIMEOUT, 100 + DISCOVERY_MS)
        assertTrue(setup.stalled)
    }

    @Test fun onlySearchAndSubscribeTimeoutsHoldOffCallsButNeverAnswers() {
        assertTrue(DISCOVERY_MS in 4000L..5000L)
        for (stage in Stage.entries) for (reason in Reason.entries) {
            val setup = BleSetup(0)
            for (step in Stage.entries.take(stage.ordinal + 1)) setup.advance(step, 1)
            setup.failed(reason)
            val stalled = stage in listOf(Stage.SEARCH, Stage.SUBSCRIBE) &&
                reason in listOf(Reason.STAGE_TIMEOUT, Reason.SETUP_TIMEOUT)
            assertEquals(stalled, setup.stalled)
            val peers = BlePeers()
            val label = peers.label("peer")
            peers.pauses.Encounter(label, true).ended(1, Outcome.FAILED, true, 0, setup.stalled)
            peers.pauses.offered()
            assertTrue(BleSlots<String>().subscribe("peer", 2))
            peers.pauses.Encounter(label, false).ended(3, Outcome.MOVED, false, 0)
            assertTrue(peers.canCall("other", 2))
            assertEquals(!stalled, peers.canCall("peer", STALLED_FIRST_MS))
            assertTrue(peers.canCall("peer", STALLED_FIRST_MS + 1))
        }
    }

    @Test fun repeatedStallsDoubleThePauseUpToFiveMinutesAndSuccessResetsIt() {
        val pauses = BlePauses()
        var now = 0L
        for (pause in listOf(20_000L, 40_000L, 80_000L, 160_000L, 300_000L, 300_000L)) {
            pauses.Encounter("peer", true).ended(now, Outcome.FAILED, true, 0, true)
            assertTrue(pauses.blocked("peer", now + pause - 1))
            now += 1_000_000
            assertFalse(pauses.blocked("peer", now))
        }
        pauses.Encounter("peer", true).ended(now, Outcome.MOVED, true, 0)
        now += 1_000_000
        pauses.Encounter("peer", true).ended(now, Outcome.FAILED, true, 0, true)
        assertTrue(pauses.blocked("peer", now + 19_999))
        assertFalse(pauses.blocked("peer", now + 1_000_000))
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
        val first = Candidate(Any(), 1)
        val second = Candidate(Any(), 2)
        assertTrue(pending.offer(sequenceOf(first), 1))
        assertFalse(pending.offer(sequenceOf(second), 2))
        assertEquals(listOf(second, first), pending.take(emptyList()))
        assertTrue(pending.take(emptyList()).isEmpty())
        assertFalse(pending.offer(sequenceOf(second), 30_000))
        assertTrue(pending.offer(sequenceOf(second), 30_001))
        pending.expire(1)
        assertSame(second, pending.take(emptyList()).single())
        pending.reset()
        assertTrue(pending.offer(sequenceOf(first), 30_002))
        pending.expire(30_002)
        assertTrue(pending.take(emptyList()).isEmpty())
        pending.reset()
        assertTrue(pending.offer(sequenceOf(second), 30_003))
        pending.reset()
        assertTrue(pending.take(emptyList()).isEmpty())
    }

    @Test fun coldHandoffRecoversDistinctFreshAlternativesAndChecksTheChannel() {
        val original = ScanHandoff<Int>()
        assertTrue(original.offer(sequenceOf(Candidate(1, 0), Candidate(2, 1), Candidate(3, 3),
            Candidate(4, 4), Candidate(2, 2)), 5))
        val recovered = ScanHandoff<Int>().take(original.candidates)
        assertEquals(listOf(4, 3, 2), recovered.map { it.device })
        assertEquals(3, recovered.first { it.fresh(15_003) && it.device != 4 }.device)
        assertFalse(recovered.any { it.fresh(15_005) })
        assertFalse(stopVisible(false, false))
        assertFalse(stopVisible(true, true))
        assertTrue(stopVisible(true, false))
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
        assertEquals(5000, ScanDelivery(true, true, 35).delay)
        assertEquals(0, ScanDelivery(false, true, 35).delay)
        assertEquals(0, ScanDelivery(true, false, 35).delay)
        assertEquals(0, ScanDelivery(false, false, 35).delay)
        assertFalse(freshScan(-1, true))
        assertFalse(freshScan(1, false))
        assertTrue(freshScan(0, true))
        assertTrue(freshScan(15_000, true))
        assertFalse(freshScan(15_001, true))
    }

    @Test fun throttlingPreservesThePlanAndRejectionFallsBackInTwoSteps() {
        val delivery = ScanDelivery(true, true, 35)
        delivery.rejected(true)
        assertEquals(5000, delivery.delay)
        delivery.rejected(false)
        assertEquals(0, delivery.delay)
        assertFalse(delivery.callbackOnly)
        delivery.rejected(false)
        assertTrue(delivery.callbackOnly)
        val simple = ScanDelivery(false, false, 35)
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
        assertEquals(" connect_ms=7 stage=connect stage_time=lt1s", setup.report(1007, Outcome.FAILED))
        setup.advance(Stage.SEARCH, 1010)
        setup.advance(Stage.SEARCH, 1011)
        assertEquals(" connect_ms=10 search_ms=10000 stage=search stage_time=ge10s", setup.report(11010, Outcome.FAILED))
        setup.advance(Stage.SIZE, 1030)
        val sized = " connect_ms=10 search_ms=20 size_ms=3000"
        assertEquals("$sized stage=size stage_time=1to5s", setup.report(4030, Outcome.FAILED))
        setup.advance(Stage.SUBSCRIBE, 4030)
        setup.advance(Stage.SIZE, 4040)
        assertEquals("$sized subscribe_ms=15 stage=subscribe stage_time=lt1s", setup.report(4045, Outcome.FAILED))
        setup.advance(Stage.FIRST_FRAME, 4045)
        assertEquals("$sized subscribe_ms=15 first_frame_ms=8000 stage=first_frame stage_time=5to10s", setup.report(12045, Outcome.FAILED))
        setup.received(4050)
        setup.received(4060)
        assertEquals("$sized subscribe_ms=15 first_frame_ms=5 stage=transfer stage_time=5to10s", setup.report(12045, Outcome.FAILED))
        assertEquals("", setup.report(12045, Outcome.MOVED))
        assertEquals("", setup.report(12045, Outcome.IDLE))
    }

    @Test fun searchTimeoutMatchesTheDocumentedReportLine() {
        val setup = BleSetup(50)
        setup.advance(Stage.SEARCH, 470)
        setup.failed(Reason.STAGE_TIMEOUT)
        val events = ReportEvents()
        events.add(420 + DISCOVERY_MS, linkReport(setup, 23, 0, 0, 0, 50, 470 + DISCOVERY_MS, Outcome.FAILED))
        assertEquals("+4420 ms ble central mtu=23 sent=0 received=0 bytes=0 ms=4420 connect_ms=420 search_ms=4000 stage=search reason=stage_timeout stage_time=1to5s FAILED",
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
