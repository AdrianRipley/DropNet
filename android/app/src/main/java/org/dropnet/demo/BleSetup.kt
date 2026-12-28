// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.Session

/** Monotonic time spent in each part of an outgoing call, including worker queueing. */
internal class BleSetup(private val start: Long) {
    enum class Stage { CONNECT, SEARCH, SIZE, SUBSCRIBE, FIRST_FRAME }
    private val entered = LongArray(Stage.entries.size) { start }
    private var firstFrame: Long? = null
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

    fun report(now: Long, outcome: Session.Outcome): String {
        if (outcome != Session.Outcome.FAILED) return ""
        return buildString {
            for (i in 0..stage.ordinal) {
                val end = if (i < stage.ordinal) entered[i + 1] else firstFrame ?: now
                append(' ').append(Stage.entries[i].name.lowercase()).append("_ms=").append(end - entered[i])
            }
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
