// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.Random
import org.junit.Assert.*
import org.junit.Test

/**
 * Whole encounters between nodes built from the same policies the app uses, without radio or SQLite:
 * store admission, per-neighbour shares, summaries, offer order and limits. Synthetic, seeded, simulated time.
 */
class DeliveryEngineTest {
    private val random = Random(20261223)
    private var now = 0L

    private inner class Node(val name: String) {
        inner class Copy(val key: String, val own: Boolean, val via: String?, val stored: Long, val forMe: Boolean = false)
        val queue = LinkedHashMap<String, Copy>()
        val seen = LinkedHashSet<String>()
        val inbox = mutableListOf<String>()
        val rate = RelayRateLimit()

        fun write(key: String) { assertTrue(admit(Copy(key, true, null, now))) }

        private fun admit(copy: Copy): Boolean {
            fun entry(c: Copy) = QueuedEntry(c.key, c.own, 1_000_000_000, 1, 350, via = c.via, age = now - c.stored)
            val victims = EvictionPolicy.plan(queue.values.map(::entry), entry(copy)) ?: return false
            victims.forEach(queue::remove)
            queue[copy.key] = copy
            remember(copy.key)
            return true
        }

        private fun remember(key: String) {
            seen += key
            while (seen.size > AbuseLimits.DEDUP_MAX) seen.remove(seen.first())
        }

        /** ACK status: 0 refused, 1 taken, 3 already known. */
        fun receive(key: String, via: String, budget: EncounterBudget): Int {
            if (!budget.onData()) fail("the receiver would hang up")
            if (key in seen || key in queue) return 3
            if (key.startsWith("to:$name:")) { inbox += key; remember(key); return 1 }
            if (!budget.canStore || !rate.canStore(now, via)) return 0
            if (!admit(Copy(key, false, via, now))) return 0
            budget.onStored(); rate.onStored(now, via)
            return 1
        }

        fun offersFor(peer: Node): OfferQueue<Copy> {
            val wire = LinkWire(WireVersion.WITH_SEALED).apply { mtuChanged(517); selectVersion(WireVersion.V3) }
            val known = wire.planSummaries(peer.seen + peer.queue.keys, random.nextLong()).map(wire::decodeSummary)
            val missing = queue.values.filter { copy -> known.none { it(copy.key) } }
            return OfferQueue(mixOffers(emptyList(), missing.filter { it.own }, missing.filterNot { it.own }, emptyList(), random), { it.own })
        }
    }

    /** One encounter in both directions; returns how many copies moved. */
    private fun meet(a: Node, b: Node): Int {
        var moved = 0
        for ((from, to) in listOf(a to b, b to a)) {
            val offers = from.offersFor(to)
            val budget = EncounterBudget()
            while (true) {
                val status = to.receive((offers.next() ?: break).key, from.name, budget)
                offers.answered(status != 0)
                if (status == 1) moved++
            }
        }
        return moved
    }

    @Test fun largeBacklogArrivesAcrossEncounters() {
        val sender = Node("sender"); val target = Node("target")
        repeat(250) { sender.write("to:target:$it") }
        var encounters = 0
        while (target.inbox.size < 250 && encounters < 10) { meet(sender, target); encounters++; now += 30_000 }
        assertEquals(250, target.inbox.toSet().size)
        assertEquals(250, target.inbox.size) // no double delivery
        assertTrue("$encounters encounters", encounters <= 6)
    }

    @Test fun alternatingConversationNeverStalls() {
        val a = Node("a"); val b = Node("b")
        repeat(120) {
            a.write("to:b:$it"); b.write("to:a:$it")
            meet(a, b); now += 60_000
            assertEquals(it + 1, b.inbox.size); assertEquals(it + 1, a.inbox.size)
        }
    }

    @Test fun newCopyPassesDespiteALongSharedQueue() {
        val a = Node("a"); val b = Node("b"); val c = Node("c")
        repeat(220) { a.write("to:nobody:$it") }
        repeat(20) { meet(a, b); now += 600_000 }
        assertEquals(220, b.queue.size)
        a.write("to:c:new")
        meet(a, b)
        assertTrue("to:c:new" in b.queue)
        now += 600_000
        var encounters = 0
        while (c.inbox.isEmpty() && encounters < 10) { meet(b, c); encounters++; now += 600_000 }
        assertEquals(listOf("to:c:new"), c.inbox)
    }

    @Test fun floodingNeighbourCannotTakeTheStore() {
        for (rotates in listOf(false, true)) {
            val relay = Node("relay"); val honest = Node("honest"); val target = Node("target")
            var junk = 0
            fun flood(links: Int) = repeat(links) {
                val attacker = if (rotates) "attacker$junk" else "attacker"
                val budget = EncounterBudget()
                repeat(32) { relay.receive("to:nobody:junk${junk++}", attacker, budget) }
                now += 15_000
            }
            flood(240) // one hour: long enough to fill the queue
            assertTrue("rotates=$rotates queue=${relay.queue.size}", relay.queue.size >= 500)
            honest.write("to:target:real")
            meet(honest, relay)
            assertTrue("rotates=$rotates: the honest copy was refused", "to:target:real" in relay.queue)
            flood(40) // ten more minutes
            assertTrue("rotates=$rotates: the honest copy was pushed out", "to:target:real" in relay.queue)
            var encounters = 0
            while (target.inbox.isEmpty() && encounters < 40) { meet(relay, target); encounters++; now += 15_000 }
            assertEquals(listOf("to:target:real"), target.inbox)
        }
    }

    @Test fun messageCrossesAChainThatIsNeverConnectedEndToEnd() {
        val nodes = List(6) { Node("n$it") }
        nodes.first().write("to:n5:hello")
        for (i in 0 until 5) { meet(nodes[i], nodes[i + 1]); now += 3_600_000 }
        assertEquals(listOf("to:n5:hello"), nodes.last().inbox)
        assertTrue(nodes.drop(1).dropLast(1).all { it.inbox.isEmpty() })
    }
}
