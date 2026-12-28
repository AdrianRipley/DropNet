// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/** One instance per link. The counters span frames and are independent in each direction. */
class GattFrames {
    private var outgoing = 0
    private var incoming = 0
    private val buffer = ByteArray(1024)
    private var used = 0

    fun split(frame: ByteArray, mtu: Int): List<ByteArray> {
        require(frame.size in 1..1024)
        val payload = limit(mtu) - 1
        return (frame.indices step payload).map { start ->
            val end = minOf(frame.size, start + payload)
            ByteArray(end - start + 1).also {
                it[0] = (outgoing or if (end == frame.size) 128 else 0).toByte()
                outgoing = (outgoing + 1) and 127
                frame.copyInto(it, 1, start, end)
            }
        }
    }

    /** Null for an incomplete frame. Any error is terminal for this link. */
    fun accept(value: ByteArray): ByteArray? {
        require(value.size in 2..512)
        require((value[0].toInt() and 127) == incoming)
        require(used + value.size - 1 <= buffer.size)
        incoming = (incoming + 1) and 127
        value.copyInto(buffer, used, 1)
        used += value.size - 1
        if (value[0] >= 0) {
            require(used < buffer.size)
            return null
        }
        return buffer.copyOf(used).also { used = 0 }
    }

    private fun limit(mtu: Int): Int {
        require(mtu >= 23)
        return minOf(mtu - 3, 512)
    }
}

/** One frame in flight, including its last value until the platform confirms it. */
class GattSender(private val codec: GattFrames) {
    private var values = emptyList<ByteArray>().iterator()
    var pending: ByteArray? = null
        private set

    fun drain(session: Session, mtu: Int, send: (ByteArray) -> Unit, close: () -> Unit) {
        if (pending != null) return
        // A normal end must flush the last frame. An abort also discards its unsent fragments.
        val reason = session.closed
        if (reason != null && reason != "done") return close()
        if (!values.hasNext()) {
            val frame = session.poll()
            if (frame == null) {
                if (session.closed != null) close()
                return
            }
            values = codec.split(frame, mtu).iterator()
        }
        val value = values.next()
        pending = value
        send(value)
    }

    fun confirm(): ByteArray = checkNotNull(pending).also { pending = null }
}

/** Retain this state for the lifetime of the physical connection, even after unsubscribe. */
class GattSubscription<T : Any> {
    private var current: T? = null
    val link: T? get() = if (closing) null else current
    private var used = false
    private var connected = true
    var closing = false
        private set

    fun subscribe(open: () -> T?): T? {
        if (used || !connected) return link
        val accepted = open() ?: return null
        used = true
        current = accepted
        return accepted
    }

    fun unsubscribe(): T? {
        closing = false
        return current.also { current = null }
    }

    fun disconnected(): T? {
        connected = false
        return unsubscribe()
    }

    fun finish(ended: T, notify: (ByteArray) -> Unit, later: (Long, () -> Unit) -> Unit, cancel: () -> Unit) {
        if (link !== ended) return
        closing = true
        notify(byteArrayOf(0x80.toByte()))
        later(5000) {
            if (closing && connected) {
                unsubscribe()
                cancel()
            }
        }
    }
}
