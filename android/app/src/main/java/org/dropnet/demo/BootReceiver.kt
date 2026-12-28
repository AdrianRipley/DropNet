// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == WAKE) {
            val host = Participation.current() ?: return
            val result = goAsync()
            host.alarm { result.finish() }
            return
        }
        // Most installations need no worker thread or service on boot.
        val prefs = context.getSharedPreferences("node", Context.MODE_PRIVATE)
        if (!restart(intent.action, prefs.getBoolean("backgroundWanted", false), prefs.getBoolean("autostart", false))) return
        val host = Participation.of(context)
        if (host.missingPermissions().isEmpty()) host.participate(true, true)
    }

    companion object {
        const val WAKE = "org.dropnet.demo.WAKE"
        internal fun restart(action: String?, background: Boolean, autostart: Boolean) =
            background && (action == Intent.ACTION_MY_PACKAGE_REPLACED || action == Intent.ACTION_BOOT_COMPLETED && autostart)
    }
}
