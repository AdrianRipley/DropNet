// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.ReconnectPause
import org.dropnet.core.Session
import java.util.UUID

/** Only this process knows the mapping. A short job must honour the previous caller's pause. */
internal class BlePeers {
    private val labels = object : LinkedHashMap<String, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String>) = size > 256
    }
    val pauses = BlePauses()
    fun label(address: String) = labels.getOrPut(address) { UUID.randomUUID().toString() }
    fun canCall(address: String, now: Long) = labels[address]?.let { !pauses.blocked(it, now) } ?: true
}

internal enum class ScanAction { IGNORE, DELIVER, START_SERVICE, SHORT_JOB }

internal fun scanAction(sdk: Int, optedIn: Boolean, active: Boolean, allowed: Boolean,
                        userStopped: Boolean): ScanAction = when {
    !optedIn || !allowed -> ScanAction.IGNORE
    active -> ScanAction.DELIVER
    userStopped -> ScanAction.IGNORE
    sdk < 31 -> ScanAction.START_SERVICE
    else -> ScanAction.SHORT_JOB
}

internal const val FRESH_MS = 15_000L
internal fun freshScan(ageMillis: Long, connectable: Boolean) = connectable && ageMillis in 0L..FRESH_MS

/** One non-persistent handoff. A stream of matches must not continually replace a scheduled job. */
internal class ScanHandoff<T> {
    private var candidate: T? = null
    private var next = 0L

    fun offer(value: T, now: Long): Boolean {
        if (now < next) return false
        candidate = value
        next = now + 30_000
        return true
    }

    fun take() = candidate.also { candidate = null }
    fun expire(value: T) { if (candidate === value) candidate = null }
    fun reset() { candidate = null; next = 0 }
}

/** Start, stop and finish run on the main thread. The worker reads active. */
internal class ScanRuns {
    @Volatile private var running: Call? = null
    fun start(finish: () -> Unit) = Call(finish).also { running = it }
    fun stop() = running.also { running = null }

    inner class Call(private val finish: () -> Unit) {
        val active get() = running === this
        fun done() {
            if (!active) return
            stop()
            finish()
        }
    }
}

// Android 16's BatchScanThrottler can wait 20–80 s with the screen off, longer than a sighting lasts.
internal class ScanDelivery(filters: Boolean, batching: Boolean, sdk: Int) {
    var delay = if (sdk < 36 && filters && batching) 5000L else 0L
        private set
    var callbackOnly = false
        private set
    var failed = false
        private set

    /** A late batch can change the delivery plan once. It is not a failed scan. */
    fun results(fresh: Boolean, stale: Boolean, listener: Boolean): Boolean {
        if (fresh) failed = false
        if (fresh || !stale || !listener || delay == 0L) return false
        delay = 0
        return true
    }

    /** A new scan has run without an error. With nobody nearby there may never be a sighting. */
    fun settled() { failed = false }

    fun rejected(throttled: Boolean, listener: Boolean = true) {
        failed = true
        if (throttled || !listener) return
        if (delay > 0) delay = 0 else callbackOnly = true
    }
}

internal fun radioStatus(location: Boolean, scanFailed: Boolean, advertising: Boolean) = when {
    !location -> if (advertising) Host.Radio.LOCATION_OFF_VISIBLE else Host.Radio.LOCATION_OFF
    scanFailed -> if (advertising) Host.Radio.ON_ADVERTISE_ONLY else Host.Radio.SCAN_FAILED
    advertising -> Host.Radio.ON
    else -> Host.Radio.ON_SCAN_ONLY
}

internal class BlePauses {
    private val history = ReconnectPause()
    private var revision = 0L

    fun offered() { revision++ }
    fun blocked(label: String, now: Long) = history.blocked(label, now, revision)

    inner class Encounter(private val label: String, private val central: Boolean) {
        private val initial = revision

        fun ended(now: Long, outcome: Session.Outcome, visible: Boolean, jitter: Long) {
            if (central) history.record(label, now, initial, outcome, jitter, hidden = !visible)
        }
    }
}

/** Android 8 and 9 queue direct connection requests. Keep one caller on low-RAM devices too. */
internal class BleSlots<T>(sdk: Int = 26, lowRam: Boolean = false) {
    private val callers = mutableSetOf<T>()
    private val callLimit = if (sdk >= 29 && !lowRam) 2 else 1
    private val inboundLimit = if (lowRam) 1 else 2
    private val incoming = mutableSetOf<T>()
    private var graceUntil = 0L
    val full get() = callers.size + incoming.size >= 3 || callers.size >= callLimit

    fun subscribe(peer: T, now: Long): Boolean {
        if (incoming.size >= inboundLimit || callers.size + incoming.size >= 3 ||
            peer in callers || !incoming.add(peer)) return false
        // Give the next scan window a chance even if a neighbour keeps subscribing.
        if (now >= graceUntil + 10_000 || graceUntil == 0L) graceUntil = now + 2000
        return true
    }

    fun call(peer: T, now: Long): Boolean {
        return !full && peer !in incoming && now >= graceUntil && callers.add(peer)
    }

    fun ended(peer: T, central: Boolean) {
        if (central) callers.remove(peer) else incoming.remove(peer)
    }
}

/** Connections reported by Android may belong to other applications. */
internal class BleWaiting<T> {
    private class Pending(val expires: Long, var mtu: Int = 23)
    private val pending = object : LinkedHashMap<T, Pending>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<T, Pending>) = size > 32
    }
    val nextCheck get() = pending.values.firstOrNull()?.expires ?: Long.MAX_VALUE

    fun connected(peer: T, now: Long) { pending.getOrPut(peer) { Pending(now + 15_000) } }
    fun mtuChanged(peer: T, mtu: Int) { pending[peer]?.mtu = mtu }
    fun mtu(peer: T, now: Long) = pending[peer]?.takeIf { now < it.expires }?.mtu
    fun remove(peer: T) { pending.remove(peer) }
    fun expire(now: Long) { pending.entries.removeAll { it.value.expires <= now } }
}

/**
 * AOSP packages/modules/Bluetooth, main: le_scan/ScanManager.java defaults to 100/100 ms
 * LOW_LATENCY, 140/1400 LOW_POWER and 512/10240 screen-off LOW_POWER. BluetoothLeAdvertiser
 * maps BALANCED to 400 * 0.625 = 250 ms. A 1200 ms window thus spans roughly 4 adverts
 * every 10 s, and 512 ms about 2 every 10.24 s. Targets: usually within 10 s awake,
 * 20 s screen off, subject to interference, OS scheduling and controller overrides.
 * AdapterService defaults to 5 starts/30 s and a 10 min timeout. Leave headroom for both.
 */
internal class BleWindows(saved: String = "", interruptedAt: Long? = null) {
    enum class Mode { FAST, CONTINUOUS }
    private val starts = ArrayDeque(if (interruptedAt != null) List(4) { interruptedAt }
        else saved.split(',').mapNotNull { it.toLongOrNull() }.takeLast(4))

    // The platform quota is per app, even across a process restart.
    fun checkpoint() = starts.joinToString(",")
    var mode: Mode? = null
        private set
    var pending = false
        private set
    private var retry = 0L
    private var until = 0L
    private var next = 0L
    private var interactiveBefore: Boolean? = null

    fun reset() {
        pending = false
        mode = null
        next = 0
    }

    fun offer() {
        if (mode == null) next = 0
    }

    fun failed(now: Long, throttled: Boolean = false, listener: Boolean = false) {
        if (listener) pending = false
        mode = null
        next = 0
        if (throttled) {
            // A full window also survives a checkpoint before Android allows scanning again.
            starts.clear()
            repeat(4) { starts.addLast(now) }
        } else retry = maxOf(retry, now + 10_000)
    }

    /** Monotonic time. The caller switches scanners only on a mode change or renewal. */
    fun tick(now: Long, interactive: Boolean, outgoing: Boolean, listen: Boolean = false,
             location: Boolean = true): Long {
        // Android 11 can cache a denial at registration. Resume with a new scan within the same quota.
        if (!location) {
            reset()
            return Long.MAX_VALUE
        }
        starts.removeAll { it > now || now - it >= 30_000 }
        fun earliest() = maxOf(retry, if (starts.size < 4) now else starts.first() + 30_000)
        if (listen != pending) {
            mode = null
            next = 0
            if (listen) {
                if (now < earliest()) return earliest()
                starts.addLast(now)
            }
            pending = listen
        }
        if (interactiveBefore != interactive) {
            interactiveBefore = interactive
            mode = null
            next = 0
        }
        if ((interactive && outgoing) || (!interactive && pending)) {
            mode = null
            next = 0
            return Long.MAX_VALUE
        }
        val wanted = if (interactive) Mode.FAST else Mode.CONTINUOUS
        if (mode == wanted && now < until) return until
        if (mode == Mode.FAST) mode = null
        val start = maxOf(earliest(), next)
        if (now < start) return start
        starts.addLast(now)
        mode = wanted
        until = now + if (interactive) 1200 else 420_000
        next = if (interactive) now + 10_000 else until
        return until
    }
}

internal class BleBackoff {
    private var delay = 10_000L
    fun failed(now: Long) = (now + delay).also { delay = minOf(300_000L, delay * 2) }
    fun reset() { delay = 10_000L }
}

internal class BleAdvertising {
    var due = Long.MAX_VALUE
        private set
    private val retry = BleBackoff()
    var awaitingResult = false
        private set

    fun result(now: Long, success: Boolean, unsupported: Boolean = false) {
        awaitingResult = false
        if (success) retry.reset()
        due = if (unsupported) Long.MAX_VALUE else if (success) now + 3_600_000L else retry.failed(now)
    }

    fun starting(now: Long) {
        awaitingResult = true
        due = now + 10_000
    }
}

internal fun nextWake(elapsed: Long, wall: Long, maintenance: Long, radio: Long): Long =
    minOf(radio, elapsed + (maintenance - wall).coerceIn(100, 3_600_000))
