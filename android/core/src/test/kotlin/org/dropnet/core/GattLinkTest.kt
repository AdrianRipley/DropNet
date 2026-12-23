// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.UUID
import org.junit.Assert.*
import org.junit.Test

class GattLinkTest {
    private val message = Message(
        UUID.fromString("00112233-4455-6677-8899-aabbccddeeff"),
        UUID.fromString("11111111-2222-3333-4444-555555555555"),
        UUID.fromString("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
        1000, 100000, "ciao ".repeat(60), 1, 8,
    )

    private fun v2Client(mtu: Int?): ClientSetup = ClientSetup().apply {
        assertEquals(ClientSetup.Step.RequestMtu, connected())
        assertEquals(ClientSetup.Step.Discover, mtuDone(mtu))
        assertEquals(ClientSetup.Step.ReadCaps, discovered(true, hasCaps = true))
        val write = capsRead(true, GattCaps.encodeCaps()) as ClientSetup.Step.WriteSelect
        assertArrayEquals(byteArrayOf(0xCB.toByte(), 2), write.value)
        assertEquals(ClientSetup.Step.Subscribe, selectWritten(true))
        assertEquals(ClientSetup.Step.None, subscribed(true))
    }

    private fun deliver(sender: LinkWire, receiver: LinkWire, frame: ByteArray): ByteArray {
        val r = Reassembler()
        var out: CompletedFrame? = null
        sender.fragment(frame, 70000).forEach {
            assertTrue("write size ${it.size}", receiver.acceptsWrite(it.size))
            out = r.accept("p", it, 0) ?: out
        }
        return out!!.bytes
    }

    @Test fun capsRoundTripAndBitmap() {
        assertArrayEquals(byteArrayOf(0xCA.toByte(), 3), GattCaps.encodeCaps())
        assertEquals(setOf(1, 2), GattCaps.decodeCaps(byteArrayOf(0xCA.toByte(), 3)))
        assertEquals(setOf(1, 2, 8), GattCaps.decodeCaps(byteArrayOf(0xCA.toByte(), 0x83.toByte())))
        assertEquals(2, GattCaps.decodeSelect(GattCaps.encodeSelect(2)))
    }

    @Test fun malformedCapsAndSelectRejected() {
        listOf(byteArrayOf(), byteArrayOf(0xCA.toByte()), byteArrayOf(0xCB.toByte(), 3), byteArrayOf(0xCA.toByte(), 3, 0))
            .forEach { v -> assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeCaps(v) } }
        listOf(byteArrayOf(0xCB.toByte(), 3), byteArrayOf(0xCB.toByte(), 0), byteArrayOf(0xCA.toByte(), 2), byteArrayOf(0xCB.toByte()))
            .forEach { v -> assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeSelect(v) } }
        assertThrows(IllegalArgumentException::class.java) { GattCaps.decodeSelect(GattCaps.encodeSelect(2), setOf(1)) }
    }

    @Test fun v2ClientWithV2ServerUsesMtu() {
        val client = v2Client(517)
        assertEquals(2, client.wire.version)
        assertEquals(512, client.wire.valueBytes)
        val server = LinkWire().apply { mtuChanged(517); selectVersion(GattCaps.decodeSelect(byteArrayOf(0xCB.toByte(), 2))) }
        val data = client.wire.encodeData(message)
        assertEquals(DataCodecV2.TAG, data[0].toInt() and 255)
        val frames = client.wire.fragment(data, 1)
        assertEquals(1, frames.size)
        assertEquals(message, server.decodeData(deliver(client.wire, server, data)))
    }

    @Test fun v2LinkBeforeMtuKeeps20Bytes() {
        val client = v2Client(null)
        assertEquals(20, client.wire.valueBytes)
        assertTrue(client.wire.fragment(ByteArray(100), 1).all { it.size <= 20 && it[0] == 0xF2.toByte() })
    }

    @Test fun v2ClientWithV1ServerFallsBack() {
        val client = ClientSetup()
        client.connected(); client.mtuDone(517)
        assertEquals(ClientSetup.Step.Subscribe, client.discovered(true, hasCaps = false))
        client.subscribed(true)
        assertEquals(1, client.wire.version)
        assertEquals(20, client.wire.valueBytes)
        // A released v1 server: only v1 frames, 13..20-byte writes.
        val v1Server = LinkWire()
        val data = client.wire.encodeData(message)
        assertArrayEquals(DataCodec.encode(message), data)
        assertEquals(message, DataCodec.decode(deliver(client.wire, v1Server, data)))
        assertTrue(client.wire.fragment(data, 5).all { it.size in 13..20 && it[0] == 0x44.toByte() })
    }

    @Test fun v1ClientWithV2ServerStaysV1() {
        // v1 client never writes SELECT: server link stays v1 even with a large MTU.
        val server = LinkWire().apply { mtuChanged(247) }
        assertFalse(server.isV2)
        assertEquals(20, server.valueBytes)
        assertFalse(server.acceptsWrite(21))
        assertTrue(server.acceptsWrite(20))
        assertFalse(server.acceptsWrite(12))
        val v1Client = LinkWire()
        assertEquals(message, server.decodeData(deliver(v1Client, server, DataCodec.encode(message))))
        assertThrows(IllegalArgumentException::class.java) { server.decodeData(DataCodecV2.encode(message)) }
        assertThrows(IllegalArgumentException::class.java) {
            server.decodeSummary(CompactCodecV2.encodeSummary(1, listOf(1)))
        }
    }

    @Test fun badCapsFallsBackAndRejectedSelectFails() {
        val a = ClientSetup().apply { connected(); mtuDone(null); discovered(true, true) }
        assertEquals(ClientSetup.Step.Subscribe, a.capsRead(true, byteArrayOf(1, 2, 3)))
        assertEquals(1, a.wire.version)
        val b = ClientSetup().apply { connected(); mtuDone(null); discovered(true, true) }
        assertEquals(ClientSetup.Step.Subscribe, b.capsRead(true, GattCaps.encodeCaps(setOf(1))))
        val c = ClientSetup().apply { connected(); mtuDone(null); discovered(true, true); capsRead(true, GattCaps.encodeCaps()) }
        assertTrue(c.selectWritten(false) is ClientSetup.Step.Fail)
        assertEquals(1, c.wire.version)
        val d = ClientSetup(setOf(1)).apply { connected(); mtuDone(517) }
        assertEquals(ClientSetup.Step.Subscribe, d.discovered(true, true))
    }

    @Test fun outOfOrderEventsIgnored() {
        val s = ClientSetup()
        assertEquals(ClientSetup.Step.None, s.mtuDone(517))
        s.connected()
        assertEquals(ClientSetup.Step.None, s.connected())
        s.mtuDone(100)
        assertEquals(ClientSetup.Step.None, s.mtuDone(517)) // late callback after timeout
        assertEquals(100, s.wire.mtu)
    }

    @Test fun oversizedAndMalformedWritesOnV2Link() {
        val server = LinkWire().apply { mtuChanged(185); selectVersion(2) }
        assertEquals(182, server.valueBytes)
        assertTrue(server.acceptsWrite(182))
        assertFalse(server.acceptsWrite(183))
        assertFalse(server.acceptsWrite(513))
        assertFalse(server.acceptsWrite(5))
        assertThrows(IllegalArgumentException::class.java) { server.selectVersion(2) }
        assertThrows(IllegalArgumentException::class.java) { LinkWire().selectVersion(3) }
        val huge = LinkWire().apply { mtuChanged(10000); selectVersion(2) }
        assertEquals(512, huge.valueBytes)
        assertFalse(huge.acceptsWrite(600))
        // Fragment header lies about count; reassembler rejects.
        assertThrows(IllegalArgumentException::class.java) { FragmentCodec.decode(byteArrayOf(0xF2.toByte(), 0, 1, 5, 2, 9)) }
    }

    @Test fun v2SummariesAndDigest() {
        val wire = LinkWire().apply { selectVersion(2) }
        val ids = listOf("a", "b", "c")
        val frames = wire.planSummaries(ids, 42, 128)
        assertTrue(frames.isNotEmpty() && CompactCodecV2.isV2Summary(frames[0]))
        val contains = wire.decodeSummary(frames[0])
        assertTrue(ids.all(contains))
        val digest = CompactCodecV2.encodeDigest(ids, 99)
        assertTrue(wire.digestMatches(digest, listOf("c", "a", "b")))
        assertFalse(wire.digestMatches(digest, listOf("a", "b")))
        assertThrows(IllegalArgumentException::class.java) { LinkWire().digestMatches(digest, ids) }
        // v1 summaries remain accepted on v2 links.
        assertTrue(wire.decodeSummary(CompactCodec.planFrames(ids, 3, 128)[0])("a"))
    }

    @Test fun summariesCoverTheWholeInventoryWithinTheirFrames() {
        val ids = List(1500) { "id-$it" }
        fun wire(version: Int, mtu: Int = 517) =
            LinkWire(WireVersion.WITH_SEALED).apply { mtuChanged(mtu); selectVersion(version) }
        val v3 = wire(WireVersion.V3)
        val frames = v3.planSummaries(ids, 42)
        assertEquals(6, frames.size)
        assertTrue(frames.all { it.size + 1 <= FragmentCodec.MAX_FRAME_BYTES })
        val tests = frames.map(v3::decodeSummary)
        assertTrue(ids.all { id -> tests.any { it(id) } })
        assertFalse(tests.any { it("missing") })
        assertEquals(8, v3.planSummaries(List(5000) { "id-$it" }, 42).size)
        // Released v2 peers read two frames; v1 keeps its single fixed-size summary; slow links stay short.
        assertEquals(2, wire(WireVersion.V2).planSummaries(ids, 42).size)
        assertEquals(CompactCodec.planFrames(ids, 42, 128).map { it.toList() }, LinkWire().planSummaries(ids, 42).map { it.toList() })
        val slow = wire(WireVersion.V3, mtu = 23)
        assertTrue(slow.planSummaries(ids, 42).sumOf { slow.fragment(byteArrayOf(2) + it, 1).size } <= 256)
        assertTrue(v3.planSummaries(emptyList(), 42).isEmpty())
    }

    @Test fun encounterEnd() {
        val e = EncounterEnd()
        assertTrue(e.markLocalDone()); assertFalse(e.markLocalDone())
        assertFalse(e.shouldClose(true, false, true))
        e.markPeerDone()
        assertFalse(e.shouldClose(false, false, true)) // our DONE not yet written
        assertFalse(e.shouldClose(true, true, true))
        assertFalse(e.shouldClose(true, false, false)) // partial inbound frame
        assertTrue(e.shouldClose(true, false, true))
    }

    @Test fun versionSelectionLocksOnce() {
        val a = LinkWire()
        a.selectVersion(1)
        assertThrows(IllegalArgumentException::class.java) { a.selectVersion(2) }
        assertEquals(1, a.version)
        val b = LinkWire().apply { lock() }
        assertThrows(IllegalArgumentException::class.java) { b.selectVersion(2) }
        assertFalse(b.isV2)
        assertEquals(20, b.apply { mtuChanged(517) }.valueBytes)
    }
}
