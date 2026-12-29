// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.os.Handler
import org.dropnet.core.Imported
import org.dropnet.core.NodeApi
import java.io.InputStream

/**
 * What the screens may ask of the running app. Every call and every answer is on the main thread; the node itself
 * works on its own thread and is reached through [ask] and [import].
 */
interface Host {
    /** Runs [work] on the node's thread, then [done] here. A screen that has been closed ignores the answer. */
    fun <T> ask(work: (NodeApi) -> T, done: (Result<T>) -> Unit)

    /** Open and read on the node thread, serving pending link callbacks between steps. */
    fun import(open: () -> InputStream, done: (Result<Imported>) -> Unit)

    /** [listener] is called when messages, contacts, numbers, the radio or a setting may have changed: ask again. */
    fun observe(listener: () -> Unit)
    fun unobserve(listener: () -> Unit)

    val radio: Radio

    /** The user's wish to take part, also when the radio cannot work right now. */
    val participating: Boolean
    val stopNotSaved: Boolean get() = false
    val stopHidden: Boolean get() = false

    /** Whether taking part goes on with the screen closed (foreground service with a notification). */
    val background: Boolean
    fun participate(on: Boolean, background: Boolean)

    /** Take part again after the phone restarts; only meaningful with [background]. */
    var autostart: Boolean

    /** Names of the runtime permissions the radio still needs on this Android version. */
    fun missingPermissions(): List<String>

    /** Not null when the keys of this installation cannot be used: messages of others still travel through here. */
    val identityProblem: IdentityProblem?

    /** Reopen without replacing any keys. */
    fun retryIdentity(done: (Boolean) -> Unit) { done(false) }

    /** Only for [IdentityProblem.LOST], after the user has confirmed. */
    fun replaceIdentity(done: (Boolean) -> Unit)

    /** Deletes messages, contacts, envelopes and keys, then starts as a new installation. */
    fun eraseEverything(done: (Boolean) -> Unit)

    /** App build, major OS version, role, radio states, counters and relative times for preview. */
    fun report(done: (String) -> Unit)

    enum class Radio {
        OFF, STARTING, ON,
        /** The phone can look for others but cannot be found by them. */
        ON_SCAN_ONLY,
        /** Incoming connections are still possible after a scan failure. */
        ON_ADVERTISE_ONLY, SCAN_FAILED,
        BLUETOOTH_OFF,
        /** Up to Android 11 the system finds Bluetooth devices only while location is on. */
        LOCATION_OFF, LOCATION_OFF_VISIBLE,
        NO_PERMISSION, UNSUPPORTED,
    }

    /** LOST: the keys are gone for good. UNREADABLE: they may be readable again, nothing must be replaced. */
    enum class IdentityProblem { LOST, UNREADABLE }

    companion object {
        /** The screen tests put a host with an invented node here before opening a screen. */
        var replacement: Host? = null

        fun of(context: Context): Host = replacement ?: Participation.of(context)
    }
}

internal fun importFile(worker: Handler, main: Handler, node: () -> NodeApi,
                       open: () -> InputStream, done: (Result<Imported>) -> Unit) {
    worker.post(object : Runnable {
        private var input: InputStream? = null
        private lateinit var owner: NodeApi
        private lateinit var steps: Iterator<Imported>
        private var totals = Imported(0, 0, 0, false)

        override fun run() {
            val result = runCatching {
                if (input == null) {
                    owner = node()
                    val stream = open()
                    input = stream
                    steps = owner.importSteps(stream)
                }
                check(node() === owner) // An erase or identity replacement cancels this import.
                if (steps.hasNext()) {
                    totals = steps.next()
                    worker.post(this)
                    return
                }
                totals
            }
            val closed = runCatching { input?.close() }
            main.post { done(result.mapCatching { closed.getOrThrow(); it }) }
        }
    })
}
