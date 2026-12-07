// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.UUID
import org.junit.Assert.*
import org.junit.Test

class WireV2Test {
    private fun unhex(value: String) = value.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    private fun hex(value: ByteArray) = value.joinToString("") { "%02x".format(it.toInt() and 255) }
    private fun resource(name: String) = javaClass.getResourceAsStream("/$name")!!.bufferedReader().use { it.readText() }
    private fun uuid(h: String) = UUID(java.lang.Long.parseUnsignedLong(h.substring(0, 16), 16),
        java.lang.Long.parseUnsignedLong(h.substring(16), 16))
    private fun ids(col: String) = if (col.isEmpty()) emptyList() else col.split(',').map { utf8(unhex(it)) }
    private val small = Message(
        UUID.fromString("00112233-4455-6677-8899-aabbccddeeff"),
        UUID.fromString("11111111-2222-3333-4444-555555555555"),
        UUID.fromString("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
        1000, 2000, "é\u0000🙂", 1, 8,
    )

    @Test fun sharedPythonVectors() {
        val rows = resource("wire_v2_vectors.txt").lineSequence()
            .filter { it.isNotEmpty() && !it.startsWith("#") }.map { it.split('|') }.toList()
        val kinds = mutableSetOf<String>()
        for (r in rows) {
            kinds += r[0]
            val label = "${r[0]}/${r[1]}"
            when (r[0]) {
                "data" -> {
                    val m = Message(uuid(r[3]), uuid(r[4]), uuid(r[5]), r[6].toLong(), r[7].toLong(),
                        utf8(unhex(r[10])), r[8].toInt(), r[9].toInt())
                    val frame = unhex(r[11])
                    assertEquals(label, m, DataWire.decodeAny(frame))
                    val mine = DataWire.encode(m, WireVersion.V2, r[2] == "1")
                    assertEquals(label, m, DataWire.decodeAny(mine))
                    assertEquals(label, frame[1], mine[1])
                    // Uncompressed bytes are canonical; DEFLATE output may differ per zlib build.
                    if (frame[1].toInt() == 0) assertEquals(label, r[11], hex(mine))
                }
                "summary" -> {
                    val salt = java.lang.Long.parseUnsignedLong(r[2], 16)
                    val tokens = ids(r[3]).map { CompactCodecV2.fingerprint32(it, salt) }
                    val expected = if (r[4].isEmpty()) emptyList() else r[4].split(',')
                    assertEquals(label, expected, tokens.distinct()
                        .sortedWith { a, b -> Integer.compareUnsigned(a, b) }.map { "%08x".format(it) })
                    assertEquals(label, r[5], hex(CompactCodecV2.encodeSummary(salt, tokens)))
                    val s = CompactCodecV2.decodeSummary(unhex(r[5]))
                    assertEquals(salt, s.salt)
                    ids(r[3]).forEach { assertTrue(label, s.contains(it)) }
                }
                "digest" -> {
                    val salt = java.lang.Long.parseUnsignedLong(r[2], 16)
                    assertEquals(label, r[4], hex(CompactCodecV2.encodeDigest(ids(r[3]), salt)))
                    val d = CompactCodecV2.decodeDigest(unhex(r[4]))
                    assertEquals(ids(r[3]).toSet().size, d.count)
                    assertEquals(salt, d.salt)
                }
                "fragment" -> {
                    val frame = unhex(r[5])
                    val frags = r[6].split(',')
                    val mine = FragmentCodec.fragment(frame, r[3].toInt(), r[4].toInt(), r[2].toInt())
                    assertEquals(label, frags, mine.map { hex(it) })
                    val reassembler = Reassembler()
                    val done = mine.mapNotNull { reassembler.accept("p", it, 0) }.single()
                    assertArrayEquals(frame, done.bytes)
                }
                else -> {
                    val frame = unhex(r[2])
                    assertThrows(label, IllegalArgumentException::class.java) {
                        when (r[0]) {
                            "reject_data" -> DataWire.decodeAny(frame)
                            "reject_summary" -> CompactCodecV2.decodeSummary(frame)
                            "reject_digest" -> CompactCodecV2.decodeDigest(frame)
                            "reject_fragment" -> FragmentCodec.decode(frame)
                            else -> fail("unknown kind $label")
                        }
                    }
                }
            }
        }
        assertEquals(setOf("data", "summary", "digest", "fragment", "reject_data", "reject_summary",
            "reject_digest", "reject_fragment"), kinds)
    }

    @Test fun v1RemainsDefaultAndDecodable() {
        val frozen = resource("data_vector.hex").trim()
        assertEquals(frozen, hex(DataWire.encode(small)))
        assertEquals(small, DataWire.decodeAny(unhex(frozen)))
        val v1 = FragmentCodec.fragment(unhex(frozen), 7)
        assertEquals(1, FragmentCodec.decode(v1[0]).version)
    }

    @Test fun negotiation() {
        assertEquals(2, WireVersion.negotiate(setOf(1, 2), setOf(1, 2)))
        assertEquals(1, WireVersion.negotiate(setOf(1, 2), setOf(1)))
        assertEquals(1, WireVersion.negotiate(setOf(1, 2), null))
        assertThrows(IllegalArgumentException::class.java) { WireVersion.negotiate(setOf(1), setOf(2)) }
    }

    @Test fun varintBounds() {
        for (v in listOf(0L, 127L, 128L, 300L, 1L shl 35, Long.MAX_VALUE)) {
            val e = Varint.encode(v)
            assertEquals(v to e.size, Varint.decode(e, 0))
        }
        assertThrows(IllegalArgumentException::class.java) { Varint.encode(-1) }
        listOf(byteArrayOf(), byteArrayOf(0x80.toByte()), byteArrayOf(0x80.toByte(), 0), ByteArray(10) { -1 })
            .forEach { assertThrows(IllegalArgumentException::class.java) { Varint.decode(it, 0) } }
    }

    @Test fun compressionOnlyWhenSmaller() {
        assertEquals(0, DataCodecV2.encode(small)[1].toInt())
        val long = small.copy(text = "ciao ".repeat(100))
        val frame = DataCodecV2.encode(long)
        assertEquals(1, frame[1].toInt())
        assertTrue(frame.size < DataCodecV2.encode(long, compress = false).size)
        assertEquals(long, DataCodecV2.decode(frame))
    }

    @Test fun planMirrorsPython() {
        assertTrue(CompactCodecV2.planFrames(emptyList(), 0, 100).isEmpty())
        assertTrue(CompactCodecV2.planFrames(listOf("m"), 0, 13).isEmpty())
        assertEquals(listOf(14), CompactCodecV2.planFrames(listOf("m"), 0, 14).map { it.size })
        assertEquals(2, CompactCodecV2.planFrames(listOf("m"), 0, 28).size)
        val part = CompactCodecV2.planFrames((0 until 40).map { "m$it" }, 1, 128)
        assertEquals(listOf(126), part.map { it.size })
        assertEquals(29, CompactCodecV2.decodeSummary(part[0]).tokens.size)
    }

    @Test fun mtuAndV2TransferBounds() {
        assertEquals(20, FragmentCodec.valueBytesForMtu(23))
        assertEquals(512, FragmentCodec.valueBytesForMtu(517))
        assertThrows(IllegalArgumentException::class.java) { FragmentCodec.fragment(byteArrayOf(1), 65536, 20, 2) }
        val t = BoundedTransfer(ByteArray(81), 3, 20, fragmentVersion = WireVersion.V2)
        assertEquals(6, t.start(0).size) // ceil(81 / 15)
    }
}
