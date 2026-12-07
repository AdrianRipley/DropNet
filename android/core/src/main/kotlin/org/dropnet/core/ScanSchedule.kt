// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/** Engineering defaults for duty-cycled BLE scanning. Not measured on phones. */
data class ScanScheduleConfig(
    val windowMillis: Long = 8_000,
    val idlePauseMillis: Long = 22_000,
    val boostPauseMillis: Long = 4_000,
    val boostMillis: Long = 60_000,
    /** Android throttles apps after 5 scan starts in 30 s; stay below it. */
    val maxStarts: Int = 4,
    val startWindowMillis: Long = 30_000,
) {
    init {
        require(windowMillis > 0 && idlePauseMillis >= 0 && boostPauseMillis >= 0 && boostMillis >= 0)
        require(maxStarts in 1..4 && startWindowMillis >= 30_000)
    }
}

enum class ScanMode { LOW_POWER, BALANCED }

sealed class ScanAction {
    object None : ScanAction()
    object Stop : ScanAction()
    data class Start(val mode: ScanMode) : ScanAction()
}

/** [action] to perform now; call [ScanSchedule.tick] again at [nextCheckAt]. */
data class ScanDecision(val action: ScanAction, val nextCheckAt: Long)

/**
 * Pure duty-cycle state machine: scan window then pause, LOW_POWER when idle and
 * BALANCED for a while after a peer is seen. Never issues more than
 * [ScanScheduleConfig.maxStarts] starts per [ScanScheduleConfig.startWindowMillis]
 * (Android's limit is 5 per 30 s). The caller must execute every Start/Stop and
 * report a failed start via [startFailed]; failed starts still count toward the quota.
 */
class ScanSchedule(private val config: ScanScheduleConfig = ScanScheduleConfig()) {
    private val starts = ArrayDeque<Long>()
    var scanning = false
        private set
    var mode = ScanMode.LOW_POWER
        private set
    private var scanStartedAt = 0L
    private var pausedAt = NEVER
    private var boostUntil = NEVER

    fun peerSeen(now: Long) { boostUntil = now + config.boostMillis }

    fun startFailed(now: Long) { scanning = false; pausedAt = now }

    /** The caller stopped scanning outside the schedule (e.g. participation paused). Quota history is kept. */
    fun reset() { scanning = false; pausedAt = NEVER; boostUntil = NEVER }

    fun startsInWindow(now: Long): Int { prune(now); return starts.size }

    fun tick(now: Long, linkActive: Boolean): ScanDecision {
        prune(now)
        val boosted = now < boostUntil
        val pause = if (boosted) config.boostPauseMillis else config.idlePauseMillis
        if (linkActive) {
            // One peer at a time: scanning during a contact only costs energy.
            if (scanning) { scanning = false; pausedAt = now; return ScanDecision(ScanAction.Stop, now + pause) }
            return ScanDecision(ScanAction.None, now + maxOf(pause, 1_000))
        }
        if (scanning) {
            val end = scanStartedAt + config.windowMillis
            if (now >= end) { scanning = false; pausedAt = now; return ScanDecision(ScanAction.Stop, now + maxOf(pause, 1)) }
            return ScanDecision(ScanAction.None, end)
        }
        val pauseEnd = pausedAt + pause
        val quotaFree = if (starts.size < config.maxStarts) now else starts.first() + config.startWindowMillis
        val earliest = maxOf(pauseEnd, quotaFree)
        if (now < earliest) return ScanDecision(ScanAction.None, earliest)
        scanning = true
        scanStartedAt = now
        starts.addLast(now)
        mode = if (boosted) ScanMode.BALANCED else ScanMode.LOW_POWER
        return ScanDecision(ScanAction.Start(mode), now + config.windowMillis)
    }

    private fun prune(now: Long) {
        while (starts.isNotEmpty() && starts.first() + config.startWindowMillis <= now) starts.removeFirst()
    }

    private companion object { const val NEVER = Long.MIN_VALUE / 4 }
}
