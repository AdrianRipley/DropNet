// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.dropnet.core.Session.Outcome.*

/**
 * How long a neighbour is not called again after an encounter started here (ARCHITECTURE §10): ten seconds when
 * something moved, fifteen minutes when nothing did (five if others cannot find this device), ten seconds
 * doubling to five minutes after a failure. Monotonic milliseconds, bounded memory.
 */
class ReconnectPause(private val capacity: Int = 128) {
    private class State(val outcome: Session.Outcome, val streak: Int, val shortEnd: Long, val end: Long, val revision: Long)
    private val states = LinkedHashMap<String, State>()

    init { require(capacity > 0) }
    val size: Int get() = states.size

    /** [revision] is the one of the start of the encounter; [hidden] says that others cannot find this device. */
    fun record(address: String, now: Long, revision: Long, outcome: Session.Outcome, jitter: Long = 0,
               hidden: Boolean = false): Long {
        val previous = states.remove(address)
        val streak = if (outcome == FAILED && previous?.outcome == FAILED) minOf(previous.streak + 1, 5) else 0
        val pause = jitter + when (outcome) {
            MOVED -> SHORT
            IDLE -> if (hidden) 300_000L else 900_000L
            FAILED -> minOf(SHORT shl streak, 300_000L)
        }
        if (states.size >= capacity)
            states.remove(states.keys.firstOrNull { !blocked(it, now, revision) } ?: states.keys.first())
        states[address] = State(outcome, streak, now + SHORT + jitter, now + pause, revision)
        return pause
    }

    /** Something newer than the start of an idle encounter ends its pause after ten seconds. */
    fun blocked(address: String, now: Long, revision: Long): Boolean {
        val state = states[address] ?: return false
        return now < if (state.outcome == IDLE && revision > state.revision) state.shortEnd else state.end
    }

    fun clear() = states.clear()

    private companion object { const val SHORT = 10_000L }
}
