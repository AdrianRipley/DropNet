// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.ReconnectPause
import org.dropnet.core.Session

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

/** Only a TX subscription occupies one of the two inbound slots. */
internal class BleSlots<T> {
    private val incoming = mutableSetOf<T>()
    private var graceUntil = 0L
    var outgoing = false
        private set

    fun subscribe(peer: T, now: Long): Boolean {
        if (incoming.size >= 2 || !incoming.add(peer)) return false
        // Give the next scan window a chance even if a neighbour keeps subscribing.
        if (now >= graceUntil + 10_000 || graceUntil == 0L) graceUntil = now + 2000
        return true
    }

    fun call(peer: T, now: Long): Boolean {
        if (outgoing || peer in incoming || now < graceUntil) return false
        outgoing = true
        return true
    }

    fun ended(peer: T, central: Boolean) {
        if (central) outgoing = false else incoming.remove(peer)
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
internal class BleWindows(saved: String = "") {
    enum class Mode { FAST, CONTINUOUS }
    private val starts = ArrayDeque(saved.split(',').mapNotNull { it.toLongOrNull() }.takeLast(4))

    // The platform quota is per app, even across a process restart.
    fun checkpoint() = starts.joinToString(",")
    var mode: Mode? = null
        private set
    private var until = 0L
    private var next = 0L
    private var interactiveBefore: Boolean? = null

    fun reset() {
        mode = null
        next = 0
    }

    fun offer() {
        if (mode == null) next = 0
    }

    fun failed(now: Long) {
        mode = null
        next = now + 10_000
    }

    /** Monotonic time. The caller switches scanners only on a mode change or renewal. */
    fun tick(now: Long, interactive: Boolean, outgoing: Boolean): Long {
        starts.removeAll { it > now || now - it >= 30_000 }
        val wanted = if (interactive) Mode.FAST else Mode.CONTINUOUS
        if (interactiveBefore != interactive) {
            interactiveBefore = interactive
            reset()
        }
        if (interactive && outgoing) {
            reset()
            return Long.MAX_VALUE
        }
        if (mode == wanted && now < until) return until
        if (mode == Mode.FAST) mode = null
        val available = if (starts.size < 4) now else starts.first() + 30_000
        val earliest = maxOf(available, next)
        if (now < earliest) return earliest
        starts.addLast(now)
        mode = wanted
        until = now + if (interactive) 1200 else 420_000
        next = if (interactive) now + 10_000 else until
        return until
    }
}

internal class BleAdvertising {
    var due = Long.MAX_VALUE
        private set
    private var retry = 10_000L
    var awaitingResult = false
        private set

    fun result(now: Long, success: Boolean) {
        awaitingResult = false
        due = now + if (success) 3_600_000L else retry
        retry = if (success) 10_000L else minOf(300_000L, retry * 2)
    }

    fun starting(now: Long) {
        awaitingResult = true
        due = now + 10_000
    }
}

internal fun nextWake(elapsed: Long, wall: Long, maintenance: Long, radio: Long): Long =
    minOf(radio, elapsed + (maintenance - wall).coerceIn(100, 3_600_000))
