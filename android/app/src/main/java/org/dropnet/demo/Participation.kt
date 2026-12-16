// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.os.Handler
import android.os.Looper
import java.util.UUID
import java.util.concurrent.Executors

/**
 * Process-wide node: one SQLite store and one BLE transport shared by MainActivity
 * and the opt-in [ParticipationService], so two components never open two GATT
 * servers or two connections to the same database. Main thread only.
 */
object Participation {
    private val main = Handler(Looper.getMainLooper())
    private val database = Executors.newSingleThreadExecutor()

    /** All process-wide SQLite calls are FIFO. Results return to the BLE/UI looper. */
    fun <T> submit(work: () -> T, active: () -> Boolean = { true }, done: (Result<T>) -> Unit) {
        database.execute {
            val result = runCatching(work)
            main.post { if (active()) done(result) }
        }
    }

    private val listeners = mutableSetOf<(String) -> Unit>()
    private var node: Pair<NodeStore, BleTransport>? = null
    /** True while the user-started foreground service keeps participation alive. */
    var serviceActive = false

    fun store(context: Context): NodeStore = open(context).first
    fun transport(context: Context): BleTransport = open(context).second

    fun addListener(listener: (String) -> Unit) { listeners.add(listener) }
    fun removeListener(listener: (String) -> Unit) { listeners.remove(listener) }

    private fun open(context: Context): Pair<NodeStore, BleTransport> = node ?: run {
        val app = context.applicationContext
        val preferences = app.getSharedPreferences("node", Context.MODE_PRIVATE)
        val identity = preferences.getString("id", null)?.let(UUID::fromString) ?: UUID.randomUUID().also {
            preferences.edit().putString("id", it.toString()).commit()
        }
        val store = NodeStore(app, "dropnet.sqlite", identity)
        val transport = BleTransport(app, store) { message ->
            main.post { listeners.toList().forEach { it(message) } }
        }
        (store to transport).also { node = it }
    }
}
