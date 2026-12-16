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
    /** New relay copies stored node-wide per window, across all links (reconnects included). */
    const val NODE_MAX_STORED_PER_WINDOW = 128
    const val NODE_WINDOW_MILLIS = 10L * 60 * 1000
    /** Stored sealed relay copies per clear id (content-keyed, so junk cannot pre-empt the genuine copy). */
    const val SEALED_COPIES_PER_ID = 2
    /**
     * Sealed copies addressed to this node that may be decrypted per link / node-wide per
     * [NODE_WINDOW_MILLIS]. Each costs an X25519 + HPKE open before the sender is known, so
     * copies over budget are refused (ACK 0, sender keeps them) before any decryption.
     */
    const val ENCOUNTER_MAX_SEALED_OPENS = 16
    const val NODE_MAX_SEALED_OPENS_PER_WINDOW = 64

    /**
     * Returns the copy to store (expiry and hop limit clamped) or null to refuse it.
     * Clamping changes only local residency and onward hop budget, not the ID.
     */
    fun clamp(message: Message, now: Long): Message? {
        // Message's constructor already enforces 0 <= hops <= hopLimit <= 255; recheck defensively.
        if (message.hops < 0 || message.hopLimit < 0 || message.hops > message.hopLimit) return null
        if (!message.isLive(now)) return null
        if (message.hops > MAX_HOP_LIMIT) return null
        val ceiling = if (now > Long.MAX_VALUE - MAX_TTL_MILLIS) Long.MAX_VALUE else now + MAX_TTL_MILLIS
        val expires = minOf(message.expires, ceiling)
        val hopLimit = minOf(message.hopLimit, MAX_HOP_LIMIT)
        return if (expires == message.expires && hopLimit == message.hopLimit) message
        else message.copy(expires = expires, hopLimit = hopLimit)
    }
}

/**
 * One queued copy as seen by [EvictionPolicy]. [own] must come from a local-origin
 * flag recorded when this node created the message, never from wire fields.
 */
data class QueuedEntry(val id: String, val own: Boolean, val expires: Long, val hops: Int, val size: Int,
                       val readable: Boolean = true)

/**
 * Admission with bounded bytes and count. When full, a relayed copy is rejected:
 * relayed copies never evict each other, because every ranking field (expiry, hops,
 * ID) is chosen by the sender and a flooder would always win it. Only a message
 * created here may displace relayed copies (soonest expiry, then most hops, then ID);
 * own copies are never evicted. Destination copies never enter the queue.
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
        if (!incoming.own || incoming.size > maxBytes) return null
        val victims = mutableListOf<String>()
        for (entry in queue.filter { it.readable && !it.own }.sortedWith(rank)) {
            victims += entry.id
            used -= entry.size
            count--
            if (fits()) return victims
        }
        return null
    }
}

/**
 * Node-wide cap on newly stored relay copies per fixed window, shared by all links,
 * so reconnecting (e.g. with a rotated BLE address) does not reset the budget.
 * Use a monotonic clock. Single-threaded use (BleTransport database worker).
 */
class RelayRateLimit(
    private val maxPerWindow: Int = AbuseLimits.NODE_MAX_STORED_PER_WINDOW,
    private val windowMillis: Long = AbuseLimits.NODE_WINDOW_MILLIS,
) {
    private var windowStart = Long.MIN_VALUE
    private var used = 0

    init { require(maxPerWindow >= 1 && windowMillis >= 1) }

    private fun roll(now: Long) {
        if (windowStart == Long.MIN_VALUE || now < windowStart || now - windowStart >= windowMillis) {
            windowStart = now; used = 0
        }
    }

    fun canStore(now: Long): Boolean { roll(now); return used < maxPerWindow }

    fun onStored(now: Long) { roll(now); used++ }
}

/** Per-link (per-encounter) receive budget; a fresh instance per link. */
class EncounterBudget(
    private val maxData: Int = AbuseLimits.ENCOUNTER_MAX_DATA,
    private val maxStored: Int = AbuseLimits.ENCOUNTER_MAX_STORED,
    private val maxOpens: Int = AbuseLimits.ENCOUNTER_MAX_SEALED_OPENS,
) {
    var dataFrames = 0
        private set
    var stored = 0
        private set

    var opens = 0
        private set

    init { require(maxData >= 1 && maxStored in 0..maxData && maxOpens >= 0) }

    /** False when this DATA frame exceeds the per-link frame budget: close the link. */
    fun onData(): Boolean = ++dataFrames <= maxData

    /** Whether another relay copy may be stored on this link. */
    val canStore: Boolean get() = stored < maxStored

    fun onStored() { stored++ }

    /** Whether another sealed copy addressed to this node may be decrypted on this link. */
    val canOpen: Boolean get() = opens < maxOpens

    fun onOpen() { opens++ }
}

/**
 * Pre-decryption gate for sealed copies addressed to this node: per-link [EncounterBudget] and a
 * node-wide [RelayRateLimit] window, both charged on every attempt (valid or not), before HPKE.
 */
class SealedOpenGate(private val node: RelayRateLimit =
                         RelayRateLimit(AbuseLimits.NODE_MAX_SEALED_OPENS_PER_WINDOW, AbuseLimits.NODE_WINDOW_MILLIS)) {
    /** True and charged if decryption may proceed; false (nothing charged) if over budget. */
    fun tryOpen(link: EncounterBudget, now: Long): Boolean {
        if (!link.canOpen || !node.canStore(now)) return false
        link.onOpen(); node.onStored(now)
        return true
    }
}
