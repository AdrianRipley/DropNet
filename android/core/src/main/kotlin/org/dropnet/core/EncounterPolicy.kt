// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.Random

/**
 * Offer order on one link: copies addressed to this very peer, then copies created here hidden among
 * an equal number of sealed relay copies plus [cover], then the other sealed ones, then plaintext.
 * Relay copies are shuffled, so a queue longer than one encounter does not always stop at the same ones.
 */
fun <T> mixOffers(direct: List<T>, own: List<T>, sealed: List<T>, plain: List<T>, random: Random, cover: Int = 8): List<T> {
    val relays = sealed.shuffled(random)
    val first = relays.take(own.size + cover)
    return direct + (own + first).shuffled(random) + relays.drop(first.size) + plain.shuffled(random)
}

/**
 * What this node still offers during one encounter. It stops before the receiver's frame limit, and stops
 * offering relay copies when the receiver keeps refusing: its budget or memory is full and airtime is scarce.
 */
class OfferQueue<T>(items: List<T>, private val own: (T) -> Boolean,
                    private val maxFrames: Int = AbuseLimits.ENCOUNTER_MAX_OFFERS,
                    private val maxRefusals: Int = AbuseLimits.ENCOUNTER_MAX_REFUSALS) {
    private val left = ArrayDeque(items)
    private var frames = 0
    private var refusals = 0

    /** Copies the neighbour did not take in this encounter. */
    var undelivered = 0
        private set
    val remaining: Int get() = left.size

    fun next(): T? = if (frames >= maxFrames) null else left.removeFirstOrNull()?.also { frames++ }

    /** A retry uses one more frame of the receiver's budget. */
    fun retried() { frames++ }

    fun answered(taken: Boolean) {
        if (taken) { refusals = 0; return }
        undelivered++
        if (++refusals == maxRefusals) {
            val before = left.size
            left.retainAll { own(it) }
            undelivered += before - left.size
        }
    }
}

/**
 * How long a neighbour is left alone after an encounter. Encounters that moved nothing double the pause
 * up to [idleMax], failed links up to [failedMax]; one that moved something starts again from [base].
 * A new local copy (another revision) ends a long idle pause. Monotonic milliseconds, bounded memory.
 */
class ReconnectPause(private val capacity: Int = 128, private val base: Long = 10_000,
                     private val idleMax: Long = 300_000, private val failedMax: Long = 60_000) {
    enum class Outcome { MOVED, IDLE, FAILED }
    private class State(val outcome: Outcome, val streak: Int, val shortEnd: Long, val end: Long, val revision: Long)
    private val states = LinkedHashMap<String, State>()

    init { require(capacity > 0 && base > 0 && idleMax >= base && failedMax >= base) }
    val size: Int get() = states.size

    fun record(address: String, now: Long, revision: Long, outcome: Outcome, jitter: Long = 0): Long {
        val previous = states.remove(address)
        val streak = if (outcome != Outcome.MOVED && previous?.outcome == outcome && previous.revision == revision)
            minOf(previous.streak + 1, 16) else 0
        val pause = minOf(base shl streak, if (outcome == Outcome.IDLE) idleMax else failedMax) + jitter
        if (states.size >= capacity) states.remove(states.keys.first())
        states[address] = State(outcome, streak, now + base + jitter, now + pause, revision)
        return pause
    }

    fun blocked(address: String, now: Long, revision: Long): Boolean {
        val state = states[address] ?: return false
        return now < state.shortEnd || now < state.end && (state.outcome == Outcome.FAILED || state.revision == revision)
    }

    fun clear() = states.clear()
}

/**
 * Hop count shown to the next node. Copies created here leave with 1..4 hops and relays sometimes do not
 * add theirs, so a low count does not point to the author. The limit still holds: a copy at its hop limit,
 * expired or not yet valid is never forwarded ([SealedFrame.forwarded] throws).
 */
object HopCover {
    const val MAX_START = 3

    fun outgoing(frame: SealedFrame, own: Boolean, start: Int, now: Long, random: Random): SealedFrame {
        val next = frame.forwarded(now)
        return when {
            own -> next.copy(hops = minOf(1 + start.coerceIn(0, MAX_START), frame.hopLimit))
            frame.hops > 0 && random.nextInt(4) == 0 -> frame
            else -> next
        }
    }
}
