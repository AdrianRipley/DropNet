// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.util.Random

/** What the vectors do not cover in the encounter engine; after node/tests/test_encounter.py. */
class EncounterTest {
    private fun carrying(count: Int, seed: Long = 0, space: Int = Int.MAX_VALUE) =
        MemoryCarrier(space).also { node -> items(Random(seed), count).forEach { node.add(it.first) } }

    private fun engine(node: Carrier, initiator: Boolean, hour: Long = HOUR, room: Int = 64, pace: Pace = Pace(), seed: Long = 1) =
        Encounter(node, initiator, hour, room, ByteArray(8).also(Random(seed + if (initiator) 0 else 100)::nextBytes), pace)

    private class Met(val i: Encounter, val r: Encounter, val log: List<Pair<Char, ByteArray>>) {
        fun kinds(side: Char? = null) = log.filter { side == null || it.first == side }.map { it.second[0].toInt() }
    }

    private fun meet(a: Carrier, b: Carrier, seed: Long = 0, pace: Pace = Pace(), hours: Pair<Long, Long> = HOUR to HOUR,
                     rooms: Pair<Int, Int> = 64 to 64): Met {
        val i = engine(a, true, hours.first, rooms.first, pace, seed)
        val r = engine(b, false, hours.second, rooms.second, pace, seed)
        return Met(i, r, run(i, r, Random(seed)))
    }

    private fun helloOf(node: Carrier) = engine(node, true).also { it.start(0) }.outbox.first()

    @Test fun emptyAndEqualNodesOnlyGreet() {
        val shared = items(Random(1), 40)
        for (content in listOf(emptyList(), shared)) {
            val a = MemoryCarrier()
            val b = MemoryCarrier()
            content.forEach { a.add(it.first); b.add(it.first) }
            val met = meet(a, b)
            assertEquals(listOf(1, 1, 9, 9), met.kinds().sorted())
            assertEquals("done", met.i.closed)
            assertTrue(met.r.complete)
        }
    }

    @Test fun randomInventoriesConverge() {
        for (seed in 0L until 200) {
            val random = Random(seed)
            val a = MemoryCarrier()
            val b = MemoryCarrier()
            val hours = HOUR to HOUR + listOf(0L, 0, 0, 1, -1, 30)[random.nextInt(6)]
            val common = maxOf(hours.first, hours.second) + 1..minOf(hours.first, hours.second) + MAX_AHEAD_HOURS
            val scale = listOf(1, 5, 40, 400)[random.nextInt(4)]
            val expires: () -> Long = if (seed % 2 == 1L) ({ HOUR + 72 }) else ({ HOUR - 2 + random.nextInt(234) })
            for ((envelope, receipt) in items(random, random.nextInt(scale + 1), expires)) for (node in listOf(a, b)) {
                when (random.nextInt(6)) {
                    2, 3 -> node.add(envelope)
                    4 -> node.close(receipt)
                    5 -> node.remember(envelope)
                }
            }
            val before = listOf(a.ids(), b.ids())
            val live = before.flatMap { all -> all.filterValues { it.second in common }.keys }.toSet()
            val receipts = (a.receipts.keys + b.receipts.keys).intersect(live)
            val carried = (a.envelopes.keys + b.envelopes.keys).intersect(live) - receipts
            val met = meet(a, b, seed, hours = hours, rooms = 256 to 256)
            assertEquals("$seed", "done", met.i.closed)
            assertTrue("$seed", met.r.complete && met.i.outbox.isEmpty() && met.r.outbox.isEmpty())
            for ((node, old) in listOf(a, b).zip(before)) {
                assertEquals("$seed", receipts, node.receipts.keys.intersect(live))
                assertTrue("$seed", node.ids().keys.containsAll(carried))
                assertTrue("$seed", receipts.none { it in node.envelopes })
                // Nothing that is not live for both sides has crossed the link.
                assertEquals("$seed", old.filterKeys { it !in live }.keys, node.ids().filterKeys { it !in live }.keys)
            }
            val sent = met.log.filter { it.second[0].toInt() == 6 }.map { (Frame.decode(it.second) as Frame.Data).envelope.id }
            assertEquals("an envelope crossed the link twice", sent.size, sent.toSet().size)
            assertTrue("an envelope with a known receipt was sent", sent.none { it in receipts })
        }
    }

    @Test fun oneNoveltyAmongManyIsCheap() {
        val random = Random(3)
        val a = MemoryCarrier()
        val b = MemoryCarrier()
        items(random, 2_000).forEach { a.add(it.first); b.add(it.first) }
        val new = items(random, 1)[0].first
        b.add(new)
        val met = meet(a, b)
        assertTrue(new.id in a.envelopes)
        assertTrue(met.log.sumOf { it.second.size } - 502 < 800)
    }

    @Test fun aCutListGoesOnAtTheNextEncounters() {
        for (swapped in listOf(false, true)) {
            val random = Random(9)
            val a = MemoryCarrier()
            val b = MemoryCarrier()
            for ((node, count) in listOf(a to 20, b to 40)) items(random, count).forEachIndexed { n, (envelope, receipt) ->
                if (n % 3 == 0) node.close(receipt) else node.add(envelope)
            }
            val everything = a.ids().keys + b.ids().keys
            for (encounter in 0L until 40) {
                val met = if (swapped) meet(b, a, encounter, Pace(listed = 7)) else meet(a, b, encounter, Pace(listed = 7))
                assertEquals("done", met.i.closed)
                val lists = met.log.filter { it.second[0].toInt() == 4 }.map { Frame.decode(it.second) as Frame.Listed }
                assertTrue(lists.all { it.tokens.size <= 7 })
                if (encounter == 0L) {
                    assertEquals(listOf(CUT), lists.map { it.end })
                    assertNotEquals(a.ids().keys, b.ids().keys)
                }
            }
            assertEquals(everything to everything, a.ids().keys to b.ids().keys)
            assertEquals(a.receipts.keys, b.receipts.keys)
        }
    }

    @Test fun limitsOfRoomRefusalsAndReceipts() {
        val a = carrying(30, 4)
        var read = 0
        val b = object : MemoryCarrier(0) {
            override fun receipt(id: Id) = super.receipt(id).also { read++ }
        }
        items(Random(5), 30).forEach { b.add(it.first) }
        items(Random(6), 300).forEach { b.close(it.second) }
        val met = meet(a, b, rooms = 5 to 64)
        assertEquals("done", met.i.closed)
        assertEquals(5, met.kinds('R').count { it == 6 })
        assertEquals(5, met.i.received)
        assertTrue("${met.r.received}", met.r.received in 4..7)
        // More than 256 receipts wait for another encounter.
        assertEquals(256, met.log.filter { it.second[0].toInt() == 8 }.sumOf { (Frame.decode(it.second) as Frame.Receipts).receipts.size })
        assertEquals(256, a.receipts.size)
        assertEquals("receipts are read only as many as may leave", 256, read)
        val fromR = met.log.withIndex().filter { it.value.first == 'R' }
        assertTrue(fromR.last { it.value.second[0].toInt() == 8 }.index < fromR.first { it.value.second[0].toInt() == 6 }.index)
    }

    @Test fun anExaggeratedRoomCountsAs256() {
        val b = MemoryCarrier()
        meet(carrying(300), b, rooms = 64 to 65_535)
        assertEquals(256, b.envelopes.size)
    }

    @Test fun onlyWhatWasStoredCountsAsTaken() {
        val a = carrying(6)
        val b = MemoryCarrier(space = 2)
        meet(a, b)
        assertEquals(b.envelopes.keys, a.takenIds.toSet())
        assertEquals(2, a.takenIds.size)
    }

    @Test fun onlyRefusalsInARowStopTheOffers() {
        val a = carrying(20)
        val answers = List(5) { listOf(0, 0, 0, 1) }.flatten().iterator()
        val b = object : MemoryCarrier() { override fun admit(envelope: Envelope) = answers.next() }
        val met = meet(a, b)
        assertEquals(20 to 5, met.r.received to a.takenIds.size)
        val stubborn = object : MemoryCarrier() { override fun admit(envelope: Envelope) = REFUSED }
        // Four refusals in a row end the offers; up to three more envelopes were already on the link.
        assertTrue(meet(carrying(20), stubborn).r.received in 4..7)
    }

    @Test fun windowOfUnansweredEnvelopes() {
        val i = engine(carrying(20, 8), true)
        val r = engine(MemoryCarrier(), false)
        i.start(0)
        r.start(0)
        while (r.ready || i.ready && i.outbox.firstOrNull()?.get(0)?.toInt() != 6) {
            if (r.ready) i.receive(r.poll(0)!!, 0) else r.receive(i.poll(0)!!, 0)
        }
        assertEquals(List(4) { 6 }, i.outbox.map { it[0].toInt() })
        r.receive(i.poll(0)!!, 0)
        i.receive(r.poll(0)!!, 0)
        assertEquals(List(4) { 6 }, i.outbox.map { it[0].toInt() })
    }

    private fun offering(carrier: MemoryCarrier): Encounter {
        val i = engine(carrier, true)
        val r = engine(MemoryCarrier(), false)
        i.start(0)
        r.start(0)
        while (r.ready || i.ready && i.outbox.firstOrNull()?.get(0)?.toInt() != 6) {
            if (r.ready) i.receive(r.poll(0)!!, 0) else r.receive(i.poll(0)!!, 0)
        }
        return i
    }

    @Test fun anAckCannotClaimAnEnvelopeStillInTheQueue() {
        val carrier = carrying(20, 8)
        val i = offering(carrier)
        val queued = (Frame.decode(i.outbox.first()) as Frame.Data).envelope.id
        i.receive(Frame.Ack(queued, STORED).encode(), 0)
        assertTrue(carrier.takenIds.isEmpty())
        assertTrue(i.closed?.startsWith("error") == true)
        assertNull(i.poll(0))
    }

    @Test fun fourRefusalsStopRefillingTheWindowEvenIfLaterAnswersArePositive() {
        val i = offering(carrying(20, 8))
        repeat(4) {
            val sent = (Frame.decode(i.poll(0)!!) as Frame.Data).envelope.id
            i.receive(Frame.Ack(sent, REFUSED).encode(), 0)
        }
        repeat(3) {
            val sent = (Frame.decode(i.poll(0)!!) as Frame.Data).envelope.id
            i.receive(Frame.Ack(sent, STORED).encode(), 0)
        }
        assertSame(Frame.Done, Frame.decode(i.poll(0)!!))
        assertNull(i.poll(0))
    }

    @Test fun whatChangesInTheStoreMeanwhileIsNotSent() {
        val content = items(Random(10), 6)
        val a = MemoryCarrier()
        content.forEach { a.add(it.first) }
        val b = object : MemoryCarrier() {
            override fun admit(envelope: Envelope): Int {
                content.filter { it.first.id != envelope.id }.forEach { a.close(it.second) }
                return super.admit(envelope)
            }
        }
        val met = meet(a, b)
        // The four already on the link arrive; the two closed meanwhile are never sent.
        assertEquals("done" to 4, met.i.closed to met.r.received)
    }

    @Test fun aListFrameIsMadeOnlyWhenItCanLeaveAndALateOneIsTheLast() {
        fun listing(count: Int, pace: Pace = Pace()): Encounter {
            val i = engine(carrying(count, 11), true, pace = pace)
            val r = engine(carrying(count * 2 + 2, 12), false)
            i.start(0)
            r.start(0)
            while (!i.ready || i.outbox.isNotEmpty()) {
                if (i.ready) r.receive(i.poll(0)!!, 0) else i.receive(r.poll(0)!!, 0)
            }
            return i
        }
        fun list(engine: Encounter, now: Long) = Frame.decode(engine.poll(now)!!) as Frame.Listed
        // Nothing of the list exists before it is asked for.
        val slow = listing(700)
        assertTrue(slow.ready && slow.outbox.isEmpty())
        assertEquals(GO_ON to 255, list(slow, 29_999).let { it.end to it.tokens.size })
        assertTrue(slow.ready && slow.outbox.isEmpty())
        // 30 s after the start the frame that leaves is the last: the rest waits for another encounter.
        val last = list(slow, 30_000)
        assertEquals(CUT to 255, last.end to last.tokens.size)
        assertFalse(slow.ready)
        slow.receive(Frame.Missing(END, ByteArray(64)).encode(), 30_000)
        assertNull("the bitmap is for the 510 tokens that left", slow.closed)
        // If that frame ends the list anyway, it says so.
        val short = listing(300)
        list(short, 0)
        assertEquals(END to 45, list(short, 40_000).let { it.end to it.tokens.size })
        // A lister in time sends everything, up to its limit.
        val quick = listing(700)
        assertEquals(listOf(GO_ON to 255, GO_ON to 255, END to 190), List(3) { list(quick, 29_000).let { it.end to it.tokens.size } })
        val limited = listing(700, Pace(listed = 300))
        assertEquals(listOf(GO_ON to 255, CUT to 45), List(2) { list(limited, 0).let { it.end to it.tokens.size } })
        // While the list is not complete nothing is expected from the neighbour.
        val early = listing(700)
        list(early, 0)
        early.receive(Frame.Missing(END, ByteArray(32)).encode(), 0)
        assertTrue(early.closed!!.startsWith("error"))
        assertEquals(10_240 to 100_000, paceOf(LinkKind.BLUETOOTH).listed to paceOf(LinkKind.NETWORK).listed)
    }

    @Test fun anEnvelopeWithdrawnBeforeItLeavesIsNotARefusal() {
        val a = carrying(9, 8)
        val i = engine(a, true)
        val r = engine(MemoryCarrier(), false)
        i.start(0)
        r.start(0)
        while (r.ready || i.ready && i.outbox.firstOrNull()?.get(0)?.toInt() != 6) {
            if (r.ready) i.receive(r.poll(0)!!, 0) else r.receive(i.poll(0)!!, 0)
        }
        // Four are queued; the link finds each gone when its turn comes, and another takes its place.
        val gone = List(5) { (Frame.decode(i.poll(0)!!) as Frame.Data).envelope.id.also { id -> i.withdraw(id, 0) } }
        assertEquals(5, gone.toSet().size)
        assertEquals(List(4) { 6 }, i.outbox.map { it[0].toInt() })
        assertNull(i.closed)
        while (i.ready || r.ready) {
            if (i.ready) r.receive(i.poll(0)!!, 0) else i.receive(r.poll(0)!!, 0)
        }
        // Five withdrawals in a row did not stop the offers as four refusals would: the other four arrived.
        assertEquals("done" to 4, i.closed to r.received)
        // Nobody may answer for an envelope that did not leave.
        val other = engine(carrying(2, 8), true)
        val peer = engine(MemoryCarrier(), false)
        other.start(0)
        peer.start(0)
        while (peer.ready || other.ready && other.outbox.firstOrNull()?.get(0)?.toInt() != 6) {
            if (peer.ready) other.receive(peer.poll(0)!!, 0) else peer.receive(other.poll(0)!!, 0)
        }
        val id = (Frame.decode(other.poll(0)!!) as Frame.Data).envelope.id
        other.withdraw(id, 0)
        other.receive(Frame.Ack(id, STORED).encode(), 0)
        assertTrue(other.closed!!.startsWith("error"))
    }

    @Test fun answerIsQueuedBeforeTheEnvelopeIsOpened() {
        val answers = ArrayList<Int>()
        lateinit var r: Encounter
        val b = object : MemoryCarrier() {
            override fun consider(envelope: Envelope) { answers += r.outbox.last()[0].toInt() }
        }
        r = engine(b, false)
        run(engine(carrying(1, 5), true), r)
        assertEquals(listOf(7), answers)
    }

    @Test fun unexpectedFramesAndExcessesCloseTheLink() {
        val (first, second) = items(Random(6), 2)
        val (envelope, receipt) = first
        fun transferring(room: Int = 1) = engine(MemoryCarrier(), false, room = room).also {
            it.start(0)
            it.receive(helloOf(MemoryCarrier()), 0)
            assertNull(it.closed)
        }
        fun refuses(engine: Encounter, vararg frames: ByteArray) {
            frames.forEachIndexed { n, frame ->
                assertNull("$n", engine.closed)
                engine.receive(frame, 0)
            }
            assertTrue(engine.closed!!.startsWith("error"))
            assertTrue(engine.outbox.isEmpty())
        }
        val data = Frame.Data(envelope).encode()
        val done = Frame.Done.encode()
        val receipts = Frame.Receipts(List(19) { receipt }).encode()
        for (frame in listOf(data, done, Frame.Listed(END, LongArray(0)).encode()))
            refuses(engine(MemoryCarrier(), false).also { it.start(0) }, frame)
        refuses(transferring(), data, Frame.Data(second.first).encode())
        refuses(transferring(), done, done)
        refuses(transferring(), done, data)
        refuses(transferring(), done, Frame.Receipts(listOf(receipt)).encode())
        refuses(transferring(), data, helloOf(MemoryCarrier()))
        refuses(transferring(), *Array(14) { receipts })
        refuses(transferring(), byteArrayOf(7) + envelope.id.bytes + byteArrayOf(1))
        refuses(transferring(), ByteArray(0))
        refuses(transferring(), ByteArray(MAX_FRAME_BYTES + 1) { 6 })
        // 13 frames of 19 are 247 receipts: still allowed, and a wrong link leaves nothing behind in the queue.
        val patient = transferring()
        repeat(13) { patient.receive(receipts, 0) }
        assertNull(patient.closed)
    }

    /** A lister that has sent its tokens and a checker that has received all but the last frame. */
    private fun comparing(count: Int): Pair<Encounter, Encounter> {
        val i = engine(carrying(count, 11), true)
        val r = engine(carrying(count * 2 + 2, 12), false)
        i.start(0)
        r.start(0)
        while (!i.ready || i.outbox.isNotEmpty()) {
            if (i.ready) r.receive(i.poll(0)!!, 0) else i.receive(r.poll(0)!!, 0)
        }
        while (true) {
            val frame = i.poll(0)!!
            if ((Frame.decode(frame) as Frame.Listed).end != GO_ON) break
            r.receive(frame, 0)
        }
        return i to r
    }

    @Test fun listsAndBitmapsAreCheckedAsAWhole() {
        fun wrong(engine: Encounter, frame: Frame, why: String) {
            engine.receive(frame.encode(), 0)
            assertTrue(why, engine.closed?.startsWith("error") == true)
        }
        wrong(comparing(300).second, Frame.Listed(END, longArrayOf(1)), "not increasing over two frames")
        wrong(comparing(300).second, Frame.Listed(END, LongArray(0)), "empty last frame")
        for (bitmap in listOf(ByteArray(0), ByteArray(37), ByteArray(39), ByteArray(37) + byteArrayOf(1)))
            wrong(comparing(300).first, Frame.Missing(END, bitmap), "bitmap of ${bitmap.size} bytes")
        val lister = comparing(300).first
        lister.receive(Frame.Missing(END, ByteArray(38)).encode(), 0)
        assertNull(lister.closed)
        wrong(comparing(1022 * 8).first, Frame.Missing(GO_ON, ByteArray(1022)), "complete bitmap marked non-final")
        val long = comparing(1022 * 8 + 1).first
        long.receive(Frame.Missing(GO_ON, ByteArray(1022)).encode(), 0)
        assertNull(long.closed)
        wrong(long, Frame.Missing(END, ByteArray(0)), "empty last frame")
    }

    @Test fun moreThan100000TokensCloseTheLink() {
        for ((last, accepted) in listOf(40 to true, 41 to false)) {
            val r = engine(carrying(3), false)
            r.start(0)
            r.receive(helloOf(carrying(1)), 0)
            r.receive(Frame.Sketch(LongArray(1) { 5 }).encode(), 0)
            var next = 1L
            repeat(392) {
                r.receive(Frame.Listed(GO_ON, LongArray(255) { next++ }).encode(), 0)
                assertNull(r.closed)
            }
            // 99,960 so far.
            r.receive(Frame.Listed(END, LongArray(last) { next++ }).encode(), 0)
            assertEquals(accepted, r.closed == null)
        }
    }

    @Test fun whatIsNotLiveForBothStaysWhereItIs() {
        val random = Random(2)
        val a = MemoryCarrier()
        val b = MemoryCarrier()
        val old = items(random, 3) { HOUR }.onEach { a.add(it.first) }
        val far = items(random, 3) { HOUR + 193 }.onEach { a.add(it.first) }
        val closing = items(random, 1) { HOUR + 200 }.single().also { a.close(it.second); b.add(it.first) }
        val good = items(random, 2).onEach { a.add(it.first) }
        val met = meet(a, b, hours = HOUR to HOUR + 1)
        assertEquals("done", met.i.closed)
        assertEquals(good.map { it.first.id }.toSet() + closing.first.id, b.envelopes.keys)
        assertTrue(b.receipts.isEmpty() && (old + far).none { it.first.id in b.ids() })
        // The initiator counts in HELLO only what is live at its own hour.
        assertEquals(2, (Frame.decode(met.log.first { it.first == 'I' }.second) as Frame.Hello).size)
    }

    @Test fun silenceTotalTimeAndTheEnd() {
        val alone = engine(MemoryCarrier(), true)
        alone.start(100)
        alone.tick(8_099)
        assertNull(alone.closed)
        alone.tick(8_100)
        assertEquals("silence", alone.closed)

        val hello = helloOf(carrying(3))
        fun greeted() = engine(carrying(1), false).also { it.start(0); it.receive(hello, 1_000) }
        val quiet = greeted()
        quiet.tick(20_999)
        assertNull(quiet.closed)
        quiet.tick(21_000)
        assertEquals("silence", quiet.closed)

        val sending = greeted()
        while (sending.poll(20_000) != null) Unit
        assertNull(sending.poll(30_000))
        sending.tick(39_999)
        assertNull("a frame that leaves is a sign of life", sending.closed)
        sending.tick(40_000)
        assertEquals("asking in vain is not", "silence", sending.closed)

        val busy = engine(carrying(1), false, pace = Pace(silence = 1_000_000))
        busy.start(0)
        busy.receive(hello, 1_000)
        busy.tick(89_999)
        assertNull(busy.closed)
        busy.tick(90_000)
        assertEquals("time over", busy.closed)
        assertNull("nothing leaves after an interrupted encounter", busy.poll(90_000))

        val ended = engine(MemoryCarrier(), false)
        ended.start(0)
        ended.receive(helloOf(MemoryCarrier()), 1_000)
        ended.receive(Frame.Done.encode(), 2_000)
        assertTrue(ended.complete)
        ended.tick(6_999)
        assertNull(ended.closed)
        ended.tick(7_000)
        assertEquals("done", ended.closed)
    }
}
