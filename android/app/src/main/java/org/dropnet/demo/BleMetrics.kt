// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.Session

/** Worker only. No peer information or individual sightings survive a callback. */
internal class BleMetrics {
    private class Ages {
        private val counts = LongArray(4)
        fun add(age: Long) {
            counts[when {
                age < 0 -> 3
                age <= 5000 -> 0
                age <= FRESH_MS -> 1
                else -> 2
            }]++
        }

        fun report(at: String) = "ble ${at}_le5s=${counts[0]} ${at}_5to15s=${counts[1]} " +
            "${at}_gt15s=${counts[2]} ${at}_future=${counts[3]}"
    }

    private val arrival = Ages()
    private val dispatch = Ages()
    private var calls = 0L
    private var answers = 0L
    private var callsOk = 0L
    private var answersOk = 0L
    private var wakeMillis = 0L
    private var maxQueue = 0L

    fun sighting(seen: Long, received: Long, handled: Long) {
        arrival.add(received - seen)
        dispatch.add(handled - seen)
    }

    fun queued(millis: Long) { maxQueue = maxOf(maxQueue, millis) }

    fun attempt(central: Boolean) { if (central) calls++ else answers++ }

    // Sum per-link holds, including overlaps. The system holds its own lock for a short job.
    fun ended(central: Boolean, outcome: Session.Outcome, held: Long = 0) {
        wakeMillis += held.coerceIn(0, WAKE_MS)
        if (outcome != Session.Outcome.FAILED) {
            if (central) callsOk++ else answersOk++
        }
    }

    fun report() = listOf(arrival.report("arrival"), dispatch.report("dispatch"),
        "ble calls=$calls calls_ok=$callsOk answers=$answers answers_ok=$answersOk",
        "ble link_wake_s=${wakeMillis / 1000} max_setup_queue_ms=$maxQueue")

    companion object { const val WAKE_MS = 100_000L }
}
