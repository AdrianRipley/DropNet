// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.File
import org.junit.Assert.*
import org.junit.Test

class GattFramesTest {
    @Test fun vectors() {
        val sections = File(System.getProperty("dropnet.vectors"), "values.txt").readText().split("[values of ").drop(1)
        assertEquals(3, sections.size)
        for (section in sections) {
            val mtu = section.substringBefore(" ").toInt() + 3
            fun rows(key: String) = section.lines().filter { it.startsWith(key) }
                .map { it.substringAfter('=').chunked(2).map { hex -> hex.toInt(16).toByte() }.toByteArray() }
            val codec = GattFrames()
            val frames = rows("frame_")
            val values = rows("value=")
            val actual = frames.flatMap { codec.split(it, mtu) }
            assertEquals(values.size, actual.size)
            values.indices.forEach { assertArrayEquals(values[it], actual[it]) }
            val restored = values.mapNotNull { codec.accept(it) }
            assertEquals(frames.size, restored.size)
            frames.indices.forEach { assertArrayEquals(frames[it], restored[it]) }
        }
    }

    @Test fun wrapAndLimits() {
        val codec = GattFrames()
        repeat(257) {
            val v = codec.split(byteArrayOf(9), 23).single()
            assertEquals((128 + it % 128).toByte(), v[0])
            assertArrayEquals(byteArrayOf(9), codec.accept(v))
        }
        val frame = ByteArray(1024) { it.toByte() }
        val parts = codec.split(frame, 517)
        assertEquals(listOf(512, 512, 3), parts.map { it.size })
        assertArrayEquals(frame, parts.mapNotNull { codec.accept(it) }.single())
        for (n in listOf(0, 1025)) assertThrows(IllegalArgumentException::class.java) { codec.split(ByteArray(n), 23) }
        for (bad in listOf(ByteArray(0), ByteArray(1), ByteArray(513), byteArrayOf(1, 0))) {
            assertThrows(IllegalArgumentException::class.java) { GattFrames().accept(bad) }
        }
        val receiver = GattFrames()
        repeat(2) { receiver.accept(ByteArray(512).apply { this[0] = it.toByte() }) }
        assertThrows(IllegalArgumentException::class.java) { receiver.accept(byteArrayOf(-126, 1, 2, 3)) }
    }

    @Test fun invalidVectorsFailAtTheOffendingValue() {
        val sections = File(System.getProperty("dropnet.vectors"), "invalid_values.txt").readText().split("[").drop(1)
        assertTrue(sections.any { it.startsWith("value of 513 bytes") })
        for (section in sections) {
            val codec = GattFrames()
            val values = section.lines().filter { it.startsWith("value=") }
                .map { it.substringAfter('=').chunked(2).map { hex -> hex.toInt(16).toByte() }.toByteArray() }
            values.dropLast(1).forEach { codec.accept(it) }
            assertThrows(IllegalArgumentException::class.java) { codec.accept(values.last()) }
        }
    }

    @Test fun staleLocalMtuOnlyLimitsSending() {
        val codec = GattFrames()
        assertEquals(20, codec.split(ByteArray(511), 23).first().size)
        assertArrayEquals(ByteArray(511), codec.accept(byteArrayOf(-128) + ByteArray(511)))
    }

    @Test fun onlyPollAfterTheFinalConfirmation() {
        val sender = GattSender(GattFrames())
        var polls = 0
        var closed = false
        val writes = mutableListOf<ByteArray>()
        val session = object : Session {
            override val closed = "done"
            override fun start() = Unit
            override fun tick() = Unit
            override fun end() = Session.Outcome.MOVED
            override fun received(frame: ByteArray) = Unit
            override fun poll() = when (++polls) {
                1 -> ByteArray(20)
                2 -> byteArrayOf(1)
                else -> null
            }
        }
        fun drain() = sender.drain(session, 23, { writes.add(it) }, { closed = true })
        for ((i, header) in listOf(0, 129, 130).withIndex()) {
            repeat(3) { drain() }
            assertFalse(closed)
            assertEquals(i + 1, writes.size)
            assertEquals(header.toByte(), writes.last()[0])
            assertEquals(if (i < 2) 1 else 2, polls)
            assertSame(writes.last(), sender.confirm())
        }
        drain()
        assertTrue(closed)
        assertEquals(3, polls)
    }

    @Test fun onlyOneLinkPerPhysicalConnection() {
        val subscription = GattSubscription<Any>()
        assertNull(subscription.subscribe { null })
        val link = subscription.subscribe { Any() }
        assertNotNull(link)
        assertSame(link, subscription.subscribe { error("duplicate") })
        assertSame(link, subscription.unsubscribe())
        assertNull(subscription.subscribe { error("reopened") })
        subscription.finish(checkNotNull(link), { error("not subscribed") }, { _, _ -> error("timer") }, {})
        assertNull(subscription.disconnected())
    }

    @Test fun anAbortedSessionSendsNoMoreFragmentsAfterThePendingConfirmation() {
        val session = object : Session {
            override var closed: String? = null
            override fun start() = Unit
            override fun tick() = Unit
            override fun received(frame: ByteArray) = Unit
            override fun poll() = ByteArray(1024)
            override fun end() = Session.Outcome.FAILED
        }
        val sender = GattSender(GattFrames())
        var sent = 0
        var stopped = false
        fun drain() = sender.drain(session, 23, { sent++ }, { stopped = true })
        drain()
        session.closed = "time over"
        drain()
        assertFalse(stopped)
        sender.confirm()
        drain()
        assertEquals(1, sent)
        assertTrue(stopped)
    }

    @Test fun closeOnceAndOnlyCancelAStillConnectedPeerAfterFiveSeconds() {
        for (disconnect in listOf(true, false)) {
            val subscription = GattSubscription<Any>()
            val link = checkNotNull(subscription.subscribe { Any() })
            val sent = mutableListOf<ByteArray>()
            var cancelled = false
            lateinit var fallback: () -> Unit
            repeat(2) {
                subscription.finish(link, { sent.add(it) }, { ms, task ->
                    assertEquals(5000L, ms)
                    fallback = task
                }, { cancelled = true })
            }
            assertArrayEquals(byteArrayOf(-128), sent.single())
            assertNull(subscription.link)
            assertNull(subscription.subscribe { error("reopened") })
            assertFalse(cancelled)
            if (disconnect) assertSame(link, subscription.disconnected())
            fallback()
            assertEquals(!disconnect, cancelled)
            assertNull(subscription.link)
            assertNull(subscription.disconnected())
        }
    }
}
