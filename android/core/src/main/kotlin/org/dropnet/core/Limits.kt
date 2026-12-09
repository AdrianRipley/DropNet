// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * Local resource limits against hostile or buggy peers (v0.6, no identities).
 *
 * These bound what one peer, or one encounter, can make this node store, parse or
 * send. They are not authentication and do not stop Sybil attacks: node IDs and
 * message sources are free to forge, so nothing here trusts a sender ID. Values are
 * documented with rationale in docs/ANDROID.md and simulator/SPEC.md (v0.6).
 */
object AbuseLimits {
    /** Relay queue bytes (encoded DATA v1 size), unchanged from v0.1. */
    const val STORE_MAX_BYTES = 65536
    /** Relay queue entries; 65536 / 128 so tiny messages cannot create huge row counts. */
    const val STORE_MAX_MESSAGES = 512
    /** Residency bound: stored expiry is clamped to now + 7 days, never trusted. */
    const val MAX_TTL_MILLIS = 7L * 24 * 3600 * 1000
    /** Peer hop limits above this are lowered; copies already past it are refused. */
    const val MAX_HOP_LIMIT = 16
    /** DATA frames processed per link before the link is closed. */
    const val ENCOUNTER_MAX_DATA = 64
    /** New relay copies stored per link; further copies get ACK REJECTED (sender keeps them). */
    const val ENCOUNTER_MAX_STORED = 32

    /**
     * Returns the copy to store (expiry and hop limit clamped) or null to refuse it.
     * Clamping changes only local residency and onward hop budget, not the ID.
     */
    fun clamp(message: Message, now: Long): Message? {
        if (message.hops > MAX_HOP_LIMIT) return null
        val ceiling = if (now > Long.MAX_VALUE - MAX_TTL_MILLIS) Long.MAX_VALUE else now + MAX_TTL_MILLIS
        val expires = minOf(message.expires, ceiling)
        val hopLimit = minOf(message.hopLimit, MAX_HOP_LIMIT)
        return if (expires == message.expires && hopLimit == message.hopLimit) message
        else message.copy(expires = expires, hopLimit = hopLimit)
    }
}

/** One queued copy as seen by [EvictionPolicy]. [own] = created here (source is self and hops == 0). */
data class QueuedEntry(val id: String, val own: Boolean, val expires: Long, val hops: Int, val size: Int)

/**
 * Admission with bounded bytes and count. Not FIFO: arrival order gives a flooder
 * nothing. Own copies are never evicted; destination copies never enter the queue.
 * A relayed copy may only evict relayed copies ranked strictly below it (sooner
 * expiry, then more hops, then ID); an own copy may evict any relayed copy.
 */
object EvictionPolicy {
    private val rank = compareBy<QueuedEntry>({ it.expires }, { -it.hops }, { it.id })

    /** IDs to delete before inserting [incoming] (empty if it fits), or null to reject it. */
    fun plan(queue: List<QueuedEntry>, incoming: QueuedEntry,
             maxBytes: Int = AbuseLimits.STORE_MAX_BYTES,
             maxMessages: Int = AbuseLimits.STORE_MAX_MESSAGES): List<String>? {
        require(maxBytes >= 0 && maxMessages >= 1)
        var used = queue.sumOf { it.size.toLong() }
        var count = queue.size
        fun fits() = used + incoming.size <= maxBytes && count + 1 <= maxMessages
        if (fits()) return emptyList()
        if (incoming.size > maxBytes) return null
        val victims = mutableListOf<String>()
        for (entry in queue.filter { !it.own }.sortedWith(rank)) {
            if (!incoming.own && rank.compare(entry, incoming) >= 0) break
            victims += entry.id
            used -= entry.size
            count--
            if (fits()) return victims
        }
        return null
    }
}

/** Per-link (per-encounter) receive budget; a fresh instance per link. */
class EncounterBudget(
    private val maxData: Int = AbuseLimits.ENCOUNTER_MAX_DATA,
    private val maxStored: Int = AbuseLimits.ENCOUNTER_MAX_STORED,
) {
    var dataFrames = 0
        private set
    var stored = 0
        private set

    init { require(maxData >= 1 && maxStored in 0..maxData) }

    /** False when this DATA frame exceeds the per-link frame budget: close the link. */
    fun onData(): Boolean = ++dataFrames <= maxData

    /** Whether another relay copy may be stored on this link. */
    val canStore: Boolean get() = stored < maxStored

    fun onStored() { stored++ }
}
