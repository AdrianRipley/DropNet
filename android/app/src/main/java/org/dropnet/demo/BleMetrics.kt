// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.GattSender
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
    private var failedTransfers = 0L
    private var completedWrites = 0L
    private var durableAcks = 0L
    private val scanWakes = LinkedHashMap<Long, Long>()

    // One PendingIntent delivery, even for an entire batch. Hours since report
    // origin, keeping at most 24 non-empty buckets. No wall clock or peer data.
    fun scanWake(elapsed: Long) {
        val hour = elapsed.coerceAtLeast(0) / 3_600_000
        scanWakes[hour] = (scanWakes[hour] ?: 0) + 1
        if (scanWakes.size > 24) scanWakes.remove(scanWakes.keys.first())
    }

    fun confirm(sender: GattSender): ByteArray = sender.confirm().also { completedWrites++ }

    // Only the core knows whether a STORED reply matches outstanding DATA.
    // These in-memory counters cannot change on another link during received().
    fun receive(session: Session, frame: ByteArray, counters: () -> Map<String, Long>) {
        if (frame.firstOrNull() != 7.toByte()) return session.received(frame)
        val before = counters()["envelopes_taken"] ?: 0L
        session.received(frame)
        if ((counters()["envelopes_taken"] ?: 0L) > before) durableAcks++
    }

    fun finish(session: Session?, sender: GattSender, aborted: Boolean = false): Session.Outcome {
        if (session == null) return Session.Outcome.FAILED
        val outcome = runCatching { session.end() }.getOrDefault(Session.Outcome.FAILED)
        // Polling receipts can mark the session MOVED before the first write.
        if (aborted || sender.pending != null || outcome == Session.Outcome.FAILED ||
            session.closed?.let { it != "done" } == true) {
            failedTransfers++
            return Session.Outcome.FAILED
        }
        return outcome
    }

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
        "ble link_wake_s=${wakeMillis / 1000} max_setup_queue_ms=$maxQueue",
        "ble transfers_failed=$failedTransfers writes_completed=$completedWrites durable_acks=$durableAcks",
        "ble scan_wakes_by_hour=" + scanWakes.entries.joinToString(",") { "${it.key}:${it.value}" }.ifEmpty { "none" })

    companion object { const val WAKE_MS = 100_000L }
}
