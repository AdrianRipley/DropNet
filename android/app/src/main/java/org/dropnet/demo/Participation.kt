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
    /** Why the E2E identity is unavailable, or null. */
    var identityError: String? = null
        private set

    var identityLost = false
        private set
    var screenVisible = false

    private fun prefs(context: Context) = context.getSharedPreferences("node", Context.MODE_PRIVATE)
    fun autostart(context: Context) = prefs(context).getBoolean("autostart", false)
    fun setAutostart(context: Context, enabled: Boolean) = prefs(context).edit().putBoolean("autostart", enabled).apply()
    fun backgroundWanted(context: Context) = prefs(context).getBoolean("backgroundWanted", false)
    fun setBackgroundWanted(context: Context, enabled: Boolean) = prefs(context).edit().putBoolean("backgroundWanted", enabled).apply()

    fun replaceLostIdentity(context: Context): Boolean {
        if (!identityLost) return false
        try {
            IdentityStore.loadOrCreate(context, replaceLost = true)
        } catch (e: Exception) {
            identityError = e.message
            return false
        }
        node?.let { (store, transport) ->
            transport.stop()
            database.execute { store.close() }
        }
        node = null
        identityLost = false
        identityError = null
        return true
    }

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
        // A Keystore failure disables sealed messaging (relay of sealed copies continues); it never
        // silently creates a replacement identity over an unreadable one.
        val keys = runCatching { IdentityStore.loadOrCreate(app) }
        identityLost = keys.exceptionOrNull() is IdentityStore.Lost
        identityError = keys.exceptionOrNull()?.let { it.message ?: "Identità illeggibile" }
        val store = NodeStore(app, "dropnet.sqlite", identity, identity = keys.getOrNull())
        val transport = BleTransport(app, store, { if (!screenVisible) ParticipationService.notifyDelivered(app) }) { message ->
            main.post { listeners.toList().forEach { it(message) } }
        }
        (store to transport).also { node = it }
    }
}
