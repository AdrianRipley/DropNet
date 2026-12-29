// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.Session

// Unmeasured. Leave time to answer a peer whose service we could not find.
internal const val DISCOVERY_MS = 4_000L
// One stall can be chance. The pause doubles from the first value to the last while stalls repeat.
internal const val STALLED_FIRST_MS = 20_000L
internal const val STALLED_PAUSE_MS = 300_000L

/** Monotonic time spent in each part of an outgoing call, including worker queueing. */
internal class BleSetup(private val start: Long) {
    enum class Stage { CONNECT, SEARCH, SIZE, SUBSCRIBE, FIRST_FRAME }
    enum class Reason { SETUP_TIMEOUT, STAGE_TIMEOUT, WRITE_TIMEOUT, REJECTED, CALLBACK, DISCONNECTED, STOPPED, ERROR, YIELDED }
    private val entered = LongArray(Stage.entries.size) { start }
    private var firstFrame: Long? = null
    // A timer can already be ahead of the callback in the storage queue.
    private class Callback(val at: Long, val status: Int, var dispatched: Long? = null)
    @Volatile private var search: Callback? = null
    @Volatile private var subscribe: Callback? = null
    private var reason: Reason? = null
    var stage = Stage.CONNECT
        private set

    fun advance(to: Stage, now: Long) {
        if (to.ordinal != stage.ordinal + 1) return
        entered[to.ordinal] = now
        stage = to
    }

    fun received(now: Long) {
        if (firstFrame == null && stage == Stage.FIRST_FRAME) firstFrame = now
    }

    private var short = false
    // The overall limit can end a search that a slow connection left too little time. That says nothing about the peer.
    val stalled get() = (stage == Stage.SEARCH || stage == Stage.SUBSCRIBE) &&
        (reason == Reason.STAGE_TIMEOUT || reason == Reason.SETUP_TIMEOUT && !short)

    fun failed(why: Reason, now: Long? = null) {
        reason = why
        short = now != null && now - entered[stage.ordinal] < DISCOVERY_MS
    }

    fun arrived(which: Stage, status: Int, now: Long) {
        val callback = Callback(now, status)
        if (which == Stage.SEARCH) search = callback else subscribe = callback
    }

    fun dispatched(which: Stage, now: Long) {
        (if (which == Stage.SEARCH) search else subscribe)?.dispatched = now
    }

    fun report(now: Long, outcome: Session.Outcome): String {
        if (outcome != Session.Outcome.FAILED) return ""
        return buildString {
            for (i in 0..stage.ordinal) {
                val end = if (i < stage.ordinal) entered[i + 1] else firstFrame ?: now
                append(' ').append(Stage.entries[i].name.lowercase()).append("_ms=").append(end - entered[i])
            }
            val phase = if (firstFrame == null) stage.name.lowercase() else "transfer"
            append(" stage=$phase")
            reason?.let { append(" reason=${it.name.lowercase()}") }
            fun callback(name: String, result: Callback?) {
                if (result == null || result.at > now) return
                append(" ${name}_status=${result.status}")
                val handled = result.dispatched
                if (handled == null) append(" ${name}_pending_ms=${now - result.at}")
                else append(" ${name}_queue_ms=${handled - result.at}")
            }
            callback("search", search)
            callback("subscribe", subscribe)
            val elapsed = now - (firstFrame ?: entered[stage.ordinal])
            append(" stage_time=").append(when {
                elapsed < 1000 -> "lt1s"
                elapsed < 5000 -> "1to5s"
                elapsed < 10_000 -> "5to10s"
                else -> "ge10s"
            })
        }
    }
}

internal fun linkReport(setup: BleSetup?, mtu: Int, sent: Int, received: Int, bytes: Int,
                        started: Long, ended: Long, outcome: Session.Outcome): String {
    val role = if (setup == null) "peripheral" else "central"
    val detail = setup?.report(ended, outcome).orEmpty()
    return "ble $role mtu=$mtu sent=$sent received=$received bytes=$bytes ms=${ended - started}$detail $outcome"
}

// Protocol 4 §9 requires the last value of every frame to use a write with response.
internal fun needsResponse(header: Byte, supportsCommands: Boolean) = header < 0 || !supportsCommands
