// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.nio.ByteBuffer
import java.util.UUID
import org.junit.Assert.*
import org.junit.Test

class LimitsTest {
    private val a = UUID(0, 1)
    private val b = UUID(0, 2)
    private fun message(expires: Long = 1000, hops: Int = 1, hopLimit: Int = 8) =
        Message(UUID(9, 9), a, b, 0, expires, "x", hops, hopLimit)
    private fun e(id: String, expires: Long, hops: Int = 1, size: Int = 100, own: Boolean = false) =
        QueuedEntry(id, own, expires, hops, size)

    @Test fun ttlIsClampedNotTrusted() {
        val clamped = AbuseLimits.clamp(message(expires = Long.MAX_VALUE), 5)!!
        assertEquals(5 + AbuseLimits.MAX_TTL_MILLIS, clamped.expires)
        val short = message(expires = 1000)
        assertSame(short, AbuseLimits.clamp(short, 5))
    }

    @Test fun hopLimitClampedAndExcessHopsRefused() {
        assertEquals(AbuseLimits.MAX_HOP_LIMIT, AbuseLimits.clamp(message(hopLimit = 255), 0)!!.hopLimit)
        assertNull(AbuseLimits.clamp(message(hops = AbuseLimits.MAX_HOP_LIMIT + 1, hopLimit = 255), 0))
        // Negative or inconsistent hop fields cannot even be constructed.
        assertThrows(IllegalArgumentException::class.java) { message(hops = -1) }
        assertThrows(IllegalArgumentException::class.java) { message(hops = Int.MIN_VALUE) }
        assertThrows(IllegalArgumentException::class.java) { message(hops = 0, hopLimit = -1) }
        assertThrows(IllegalArgumentException::class.java) { message(hops = 9, hopLimit = 8) }
        assertNotNull(AbuseLimits.clamp(message(hops = AbuseLimits.MAX_HOP_LIMIT, hopLimit = 255), 0))
    }

    @Test fun expiredOrNotYetCreatedCopiesAreRefused() {
        assertNull(AbuseLimits.clamp(message(expires = 1000), 1000))
        assertNull(AbuseLimits.clamp(message(expires = 1000), 5000))
        assertNull(AbuseLimits.clamp(Message(UUID(9, 9), a, b, 50, 1000, "x", 1), 10))
    }

    @Test fun nodeWideRelayRateIsSharedAndWindowed() {
        val rate = RelayRateLimit(maxPerWindow = 2, windowMillis = 1000)
        assertTrue(rate.canStore(0)); rate.onStored(0)
        assertTrue(rate.canStore(10)); rate.onStored(10)
        assertFalse(rate.canStore(999)) // e.g. a new link after an address rotation
        assertTrue(rate.canStore(1000))
        assertEquals(128, AbuseLimits.NODE_MAX_STORED_PER_WINDOW)
        assertEquals(600000L, AbuseLimits.NODE_WINDOW_MILLIS)
    }

    @Test fun fitsWithoutEviction() {
        assertEquals(emptyList<String>(), EvictionPolicy.plan(listOf(e("a", 10)), e("n", 5), 1000, 10))
    }

    @Test fun countCapEvictsSoonestExpiryThenMostHops() {
        val queue = listOf(e("late-few", 90, 1), e("early", 20), e("late-many", 90, 5))
        assertEquals(listOf("early"), EvictionPolicy.plan(queue, e("n", 95, own = true), 100000, 3))
        val queue2 = listOf(e("late-few", 90, 1), e("late-many", 90, 5), e("n", 95))
        assertEquals(listOf("late-many"), EvictionPolicy.plan(queue2, e("n2", 95, own = true), 100000, 3))
    }

    @Test fun byteCapEvictsAsManyAsNeeded() {
        val queue = listOf(e("a", 10, size = 300), e("b", 20, size = 300), e("c", 30, size = 300))
        assertEquals(listOf("a", "b"), EvictionPolicy.plan(queue, e("n", 99, size = 500, own = true), 1000, 100))
    }

    @Test fun relayedCopyNeverEvictsRelayedCopies() {
        // Ranking fields are sender-chosen, so even a "better" relayed copy is rejected when full.
        assertNull(EvictionPolicy.plan(listOf(e("keep", 90)), e("weak", 50), 100000, 1))
        assertNull(EvictionPolicy.plan(listOf(e("old", 10, hops = 9)), e("max-ttl", Long.MAX_VALUE, hops = 1), 100000, 1))
        assertNull(EvictionPolicy.plan(listOf(e("a", 10, size = 900)), e("b", 99, size = 200), 1000, 10))
    }

    @Test fun newNeighbourTakesPlaceFromTheOneHoldingMost() {
        fun via(id: String, name: String, age: Long = 0) = QueuedEntry(id, false, 50, 1, 100, via = name, age = age)
        val queue = listOf(via("x1", "x"), via("x2", "x"), via("x3", "x"), via("y1", "y"))
        assertEquals(listOf("x1"), EvictionPolicy.plan(queue, via("n", "y"), 100000, 4))
        assertEquals(listOf("x1"), EvictionPolicy.plan(queue, via("n", "z"), 100000, 4))
        // The one holding most displaces nobody, not even by waiting: only its own oldest copy leaves.
        assertNull(EvictionPolicy.plan(queue, via("n", "x"), 100000, 4))
        val stay = AbuseLimits.RELAY_MIN_STAY_MILLIS
        val old = listOf(via("x1", "x", stay), via("x2", "x", stay + 1), via("x3", "x"), via("y1", "y", 9 * stay))
        assertEquals(listOf("x2"), EvictionPolicy.plan(old, via("n", "x"), 100000, 4))
        // Balanced queue: the copy that has been here longest leaves, but only after its minimum stay.
        val even = listOf(via("a", "a", stay - 1), via("b", "b", 5))
        assertNull(EvictionPolicy.plan(even, via("n", "c"), 100000, 2))
        assertEquals(listOf("a"), EvictionPolicy.plan(listOf(via("a", "a", stay), via("b", "b", 5)), via("n", "c"), 100000, 2))
        assertNull(EvictionPolicy.plan(listOf(e("mine", 1, own = true), via("a", "a")), via("n", "c"), 100000, 2))
    }

    @Test fun everyNeighbourKeepsAShareOfTheWindow() {
        val rate = RelayRateLimit(maxPerWindow = 4, windowMillis = 1000, reserved = 2, ceiling = 7)
        repeat(4) { assertTrue(rate.canStore(0, "flood")); rate.onStored(0, "flood") }
        assertFalse(rate.canStore(1, "flood"))
        assertFalse(rate.canStore(1)) // unknown neighbour: common part only
        repeat(2) { assertTrue(rate.canStore(1, "calm")); rate.onStored(1, "calm") }
        assertFalse(rate.canStore(1, "calm"))
        assertTrue(rate.canStore(2, "third")); rate.onStored(2, "third")
        assertFalse(rate.canStore(2, "fourth")) // absolute ceiling
        assertTrue(rate.canStore(1000, "flood"))
    }

    @Test fun ownCopiesAreNeverEvicted() {
        assertNull(EvictionPolicy.plan(listOf(e("mine", 1, own = true)), e("flood", 99), 100000, 1))
        assertNull(EvictionPolicy.plan(listOf(e("mine", 1, own = true)), e("mine2", 99, own = true), 100000, 1))
    }

    @Test fun ownCopyMayEvictAnyRelayedCopy() {
        assertEquals(listOf("relay"), EvictionPolicy.plan(listOf(e("relay", 999)), e("mine", 1, own = true), 100000, 1))
    }

    @Test fun oversizeIncomingIsRejected() {
        assertNull(EvictionPolicy.plan(listOf(e("a", 1)), e("n", 99, size = 2000), 1000, 10))
    }

    @Test fun storeDefaultsMatchDocumentedValues() {
        assertEquals(327680, AbuseLimits.STORE_MAX_BYTES)
        assertEquals(1024, AbuseLimits.DEDUP_MAX)
        assertEquals(48L * 3600 * 1000, AbuseLimits.RELAY_MAX_STAY_MILLIS)
        assertEquals(2L * 3600 * 1000, AbuseLimits.RELAY_MIN_STAY_MILLIS)
        assertEquals(56, AbuseLimits.ENCOUNTER_MAX_OFFERS)
        assertEquals(64, AbuseLimits.ENCOUNTER_MAX_SEALED_OPENS)
        assertEquals(256, AbuseLimits.NODE_MAX_SEALED_OPENS_PER_WINDOW)
        assertEquals(8, AbuseLimits.NEIGHBOUR_RESERVED_PER_WINDOW)
        assertEquals(512, AbuseLimits.NODE_STORED_CEILING)
        assertEquals(512, AbuseLimits.STORE_MAX_MESSAGES)
        assertEquals(16, AbuseLimits.MAX_HOP_LIMIT)
        assertEquals(64, AbuseLimits.ENCOUNTER_MAX_DATA)
        assertEquals(32, AbuseLimits.ENCOUNTER_MAX_STORED)
        // A queue of the largest copies reaches the count cap before the byte cap.
        assertTrue(AbuseLimits.STORE_MAX_MESSAGES * maxOf(DataCodec.MAX_BYTES, Sealed.MAX_FRAME_BYTES) <= AbuseLimits.STORE_MAX_BYTES)
    }

    @Test fun encounterBudget() {
        val budget = EncounterBudget(maxData = 3, maxStored = 2)
        assertTrue(budget.canStore)
        budget.onStored(); budget.onStored()
        assertFalse(budget.canStore)
        assertTrue(budget.onData()); assertTrue(budget.onData()); assertTrue(budget.onData())
        assertFalse(budget.onData())
    }

    // Strict parsing: counts/lengths from the wire are checked against the frame before allocation.

    @Test fun v1SummaryCountMustMatchFrameBeforeAllocation() {
        val frame = ByteBuffer.allocate(16).putInt(0x444E4353).put(1).put(1).putShort(-1).putLong(0).array()
        assertThrows(IllegalArgumentException::class.java) { CompactCodec.decodeSummary(frame) }
    }

    @Test fun v2SummaryCountBeyondMaxOrFrameIsRejected() {
        val huge = byteArrayOf(0xC2.toByte()) + Varint.encode(1L shl 40) + ByteArray(8)
        assertThrows(IllegalArgumentException::class.java) { CompactCodecV2.decodeSummary(huge) }
        val lying = byteArrayOf(0xC2.toByte()) + Varint.encode(1000) + ByteArray(8)
        assertThrows(IllegalArgumentException::class.java) { CompactCodecV2.decodeSummary(lying) }
    }

    @Test fun v2DigestCountBounded() {
        val frame = byteArrayOf(0xC3.toByte()) + Varint.encode(70000) + ByteArray(16)
        assertThrows(IllegalArgumentException::class.java) { CompactCodecV2.decodeDigest(frame) }
    }

    @Test fun v2DataTextLengthBoundedBeforeInflate() {
        val good = DataCodecV2.encode(message(), compress = false)
        // Text length varint sits just before the 1-byte body; claim 100000 bytes.
        val prefix = good.copyOfRange(0, good.size - 2)
        val forged = prefix + Varint.encode(100000) + byteArrayOf('x'.code.toByte())
        assertThrows(IllegalArgumentException::class.java) { DataCodecV2.decode(forged) }
    }

    @Test fun reassembledFramesAndFragmentCountsAreBounded() {
        // Any summary reaches the parser through a <= 1024-byte frame, so at most 126 v1 / 253 v2 tokens.
        assertEquals(1024, FragmentCodec.MAX_FRAME_BYTES)
        val v1 = ByteBuffer.allocate(13).putShort(0x4446).put(1).put(0).putInt(1).putShort(0).putShort(129).put(0).array()
        assertThrows(IllegalArgumentException::class.java) { FragmentCodec.decode(v1) }
        // A peer announcing 3 x 507-byte v2 fragments is cut off at 1024 buffered bytes.
        val receiver = Reassembler()
        fun part(i: Int) = byteArrayOf(0xF2.toByte(), 0, 7, i.toByte(), 3) + ByteArray(507)
        assertNull(receiver.accept("p", part(0), 0))
        assertNull(receiver.accept("p", part(1), 0))
        assertThrows(IllegalArgumentException::class.java) { receiver.accept("p", part(2), 0) }
        assertEquals(0, receiver.bufferedBytes)
    }

    @Test fun capsAndSelectAreFixedSize() {
        assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeSelect(ByteArray(3)) }
        assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeCaps(ByteArray(300)) }
    }
}
