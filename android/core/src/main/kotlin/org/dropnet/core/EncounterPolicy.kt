// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.UUID

/** Keep creation/ID order within each group after inventory suppression. */
fun planOffers(snapshot: List<Message>, peer: UUID, summaries: List<(String) -> Boolean>): List<Message> {
    val missing = snapshot.filterNot { message -> summaries.any { it(message.id.toString()) } }
    val (direct, relay) = missing.partition { it.destination == peer }
    return direct + relay
}

/** Monotonic milliseconds. Repeated encounters refresh insertion order. */
class PeerCooldown(private val capacity: Int = 128) {
    init { require(capacity > 0) }
    private val deadlines = linkedMapOf<String, Long>()
    val size get() = deadlines.size

    fun expire(now: Long) { deadlines.entries.removeAll { it.value <= now } }
    fun contains(address: String, now: Long): Boolean {
        expire(now)
        return address in deadlines
    }
    fun record(address: String, now: Long, duration: Long) {
        expire(now)
        deadlines.remove(address)
        if (size == capacity) deadlines.remove(deadlines.keys.first())
        deadlines[address] = now + duration
    }
    fun clear() = deadlines.clear()
}
