// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * Wall clock guarded by a persisted high-water mark. Turning the clock back cannot make expired envelopes live again.
 * A single wrong jump forward must not block reception for ever, so the mark may lead the wall clock by at most
 * [MAX_LEAD_MILLIS]; beyond that it is treated as a glitch and reset. Delivered ids are therefore kept [MAX_LEAD_MILLIS]
 * after they expire.
 */
object GuardedClock {
    const val MAX_LEAD_MILLIS = 24L * 3600 * 1000

    /** [now] is the time to use; [mark] is the value to persist. */
    data class Reading(val now: Long, val mark: Long, val glitch: Boolean)

    fun read(storedMark: Long?, wall: Long): Reading = when {
        storedMark == null || wall >= storedMark -> Reading(wall, wall, false)
        storedMark - wall > MAX_LEAD_MILLIS -> Reading(wall, wall, true)
        else -> Reading(storedMark, storedMark, false)
    }
}
