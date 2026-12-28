// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.Random

/** Local limits of a phone and the choices the protocol leaves to a node (protocol/SPEC.md, sections 3, 5, 8 and 11). */
internal object Limits {
    const val CARRIED = 2_048
    const val RECEIPTS = 4_096
    const val OTHER_IDS = 4_096
    const val INVENTORY = CARRIED + RECEIPTS + OTHER_IDS
    const val ROOM = 64
    const val STORED_PER_WINDOW = 256
    const val NEIGHBOUR_SHARE = 8
    const val STORED_CEILING = 512
    const val TRIED_PER_WINDOW = 512
    const val TRIED_PER_NEIGHBOUR = 256
    const val RECEIPTS_PER_WINDOW = 1_024
    const val WINDOW_MILLIS = 600_000L
    const val LINKS = 3

    /** Of the links, those started by neighbours: one place stays for the links started here. */
    const val LINKS_INCOMING = 2

    /** New items taken from one file, items looked at in it, and items handled in one step. */
    const val FILE_ITEMS = 4_096
    const val FILE_SEEN = 100_000
    const val FILE_STEP = 16
    const val ON_THE_WAY = 200
    const val MIN_STAY_MILLIS = 2 * HOUR_MILLIS

    /** Pairs of sender and commitment remembered as delivered, in all and from one contact. */
    const val DELIVERED = 100_000
    const val DELIVERED_PER_CONTACT = 10_000
    // Usually four. Allow for keys awaiting a second expiry observation and keys from a clock set ahead.
    const val RECEIVE_KEYS = 64
    const val NEW_KEY_HOURS = 168L

    /** All zeroes is the on-wire choice to request no receipt, never the sender's secret. */
    fun secret(random: java.security.SecureRandom): ByteArray {
        val bytes = ByteArray(16)
        do { random.nextBytes(bytes) } while (bytes.all { it == 0.toByte() })
        return bytes
    }

    /** `room` of HELLO: the lower of the limit per link and [left], rounded down to 0, 4, 8, 16, 32 or 64. */
    fun room(left: Int): Int = minOf(ROOM, left).let { if (it < 4) 0 else Integer.highestOneBit(it) }

    /** Hour of expiry: [days] from [now], moved by up to 12 hours either way (6 for one day), rounded up to the hour. */
    fun expires(now: Long, days: Int, random: Random): Long {
        require(days == 1 || days == 3 || days == 7) { "days" }
        val spread = (if (days == 1) 6 else 12) * HOUR_MILLIS
        val end = now + days * 24 * HOUR_MILLIS - spread + (random.nextDouble() * (2 * spread + 1)).toLong()
        return (end + HOUR_MILLIS - 1) / HOUR_MILLIS
    }

    /** A receipt is published 10 to 60 minutes after the message was opened. */
    fun receiptDelay(random: Random): Long = 600_000 + (random.nextDouble() * 3_000_000).toLong()

    /**
     * SPEC 8: when the neighbour misses more than it has room for, those offered are chosen at random and go in random
     * order. Nothing here may look at who wrote an envelope: a neighbour would see which ones were written here.
     */
    fun offers(ids: List<Id>, count: Int, random: Random): List<Id> = ids.shuffled(random).take(count)

    /** [differing] of the [met] different neighbours of the last 24 hours announced an hour 2 or more away from ours. */
    fun clockSuspect(met: Int, differing: Int): Boolean = differing >= 2 && 2 * differing > met
}

/** How many envelopes one neighbour gave of those carried for others, and when the oldest of them arrived. */
internal class Holding(val via: String, val count: Int, val oldest: Long)

internal object Eviction {
    /**
     * The neighbour that loses its oldest envelope to a new one from [giver] when the store is full, or null to refuse
     * it. The one that occupies most, if that is more than the giver would then occupy; otherwise the one with the oldest
     * envelope that has been here for two hours, among those that occupy at least as much as the giver. Arrival and
     * neighbour are facts the node observed itself; own messages are not among [holdings].
     */
    fun loser(holdings: List<Holding>, giver: String, now: Long): String? {
        val mine = holdings.firstOrNull { it.via == giver }?.count ?: 0
        val most = holdings.maxWithOrNull(compareBy<Holding>({ it.count }, { -it.oldest }, { it.via })) ?: return null
        if (most.count > mine + 1) return most.via
        return holdings.filter { it.count >= mine && now - it.oldest >= Limits.MIN_STAY_MILLIS }
            .minWithOrNull(compareBy<Holding>({ it.oldest }, { it.via }))?.via
    }
}

/**
 * Envelopes tried "in any 10 minutes", in all and from one neighbour, with those promised to open links. [now] comes
 * from a clock that never goes back.
 */
internal class Tries(private val limit: Int = Limits.TRIED_PER_WINDOW, private val each: Int = Limits.TRIED_PER_NEIGHBOUR,
                     private val span: Long = Limits.WINDOW_MILLIS) {
    private val used = ArrayDeque<Pair<Long, String>>()
    private val promised = HashMap<String, Int>()

    fun left(now: Long, via: String): Int {
        while (used.isNotEmpty() && now - used.first().first >= span) used.removeFirst()
        val all = limit - used.size - promised.values.sum()
        val own = each - used.count { it.second == via } - (promised[via] ?: 0)
        return maxOf(0, minOf(all, own))
    }

    fun reserve(via: String, count: Int) = giveBack(via, -count)

    /** One of the tries reserved for [via] has been used. */
    fun use(now: Long, via: String) {
        giveBack(via, 1)
        used.addLast(now to via)
    }

    fun giveBack(via: String, count: Int) {
        val rest = (promised[via] ?: 0) - count
        if (rest == 0) promised.remove(via) else promised[via] = rest
    }
}

/** Events "in any 10 minutes" with one limit for all links together. */
internal class Window(private val limit: Int, private val span: Long = Limits.WINDOW_MILLIS) {
    private val times = ArrayDeque<Long>()

    fun full(now: Long) = left(now) == 0

    fun left(now: Long): Int {
        while (times.isNotEmpty() && now - times.first() >= span) times.removeFirst()
        return (limit - times.size).coerceAtLeast(0)
    }

    fun add(now: Long) {
        times.addLast(now)
    }
}

/**
 * New envelopes stored "in any 10 minutes", all links together. When the common part is used up, a neighbour that has
 * stored less than its share in the window still may, up to the ceiling.
 */
internal class StoredWindow(private val limit: Int = Limits.STORED_PER_WINDOW, private val share: Int = Limits.NEIGHBOUR_SHARE,
                            private val ceiling: Int = Limits.STORED_CEILING, private val span: Long = Limits.WINDOW_MILLIS) {
    private val events = ArrayDeque<Pair<Long, String>>()

    fun allows(now: Long, via: String): Boolean {
        while (events.isNotEmpty() && now - events.first().first >= span) events.removeFirst()
        return events.size < limit || events.size < ceiling && events.count { it.second == via } < share
    }

    fun stored(now: Long, via: String) {
        events.addLast(now to via)
    }
}
