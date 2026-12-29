// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.bluetooth.BluetoothAdapter
import android.content.ActivityNotFoundException
import android.content.Intent
import android.provider.Settings
import org.dropnet.core.Overview

/** The network in one line; if something is missing, [action] names the button and [fix] does it. */
class Status(val text: String, val icon: Int, val problem: Boolean = false, val action: Int = 0, val fix: () -> Unit = {}) {
    companion object {
        fun of(ui: ScreenActivity, overview: Overview): Status {
            val host = ui.host
            fun problem(text: Int, action: Int = 0, fix: () -> Unit = {}) =
                Status(ui.getString(text), R.drawable.ic_warning, true, action, fix)
            if (host.stopNotSaved) return problem(R.string.error_node, R.string.service_stop) { host.participate(false, false) }
            if (host.identityProblem != null) return problem(R.string.status_identity, R.string.explain) { ui.open(Place.IDENTITY) }
            if (!host.participating) return problem(R.string.status_stopped, R.string.start) { host.participate(true, host.background) }
            val status = when (host.radio) {
                Host.Radio.OFF, Host.Radio.STARTING -> Status(ui.getString(R.string.status_starting), R.drawable.ic_network)
                Host.Radio.ON -> Status(met(ui, overview), R.drawable.ic_network)
                Host.Radio.ON_SCAN_ONLY -> Status(ui.getString(R.string.status_scan_only), R.drawable.ic_info)
                Host.Radio.ON_ADVERTISE_ONLY -> problem(R.string.status_advertise_only)
                Host.Radio.SCAN_FAILED -> problem(R.string.status_scan_failed)
                Host.Radio.BLUETOOTH_OFF -> problem(R.string.status_bluetooth, R.string.turn_on) {
                    // The question needs a permission that may be missing; the settings do not.
                    val settings = Intent(Settings.ACTION_BLUETOOTH_SETTINGS)
                    try { ui.startActivity(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE)) }
                    catch (_: SecurityException) { ui.start(settings) }
                    catch (_: ActivityNotFoundException) { ui.start(settings) }
                }
                Host.Radio.LOCATION_OFF, Host.Radio.LOCATION_OFF_VISIBLE -> problem(R.string.status_location, R.string.turn_on) {
                    ui.start(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
                }
                Host.Radio.NO_PERMISSION -> problem(R.string.status_permission, R.string.allow) { ui.askPermissions(host.missingPermissions()) }
                Host.Radio.UNSUPPORTED -> problem(R.string.status_unsupported)
            }
            if (!host.stopHidden) return status
            val warning = status.text + "\n" + ui.getString(R.string.permission_notifications)
            return if (status.action != 0) Status(warning, status.icon, true, status.action, status.fix)
            else Status(warning, R.drawable.ic_warning, true, R.string.service_stop) { host.participate(false, false) }
        }

        private fun met(ui: ScreenActivity, overview: Overview): String =
            if (overview.encounters == 0) ui.getString(R.string.status_on_alone)
            else ui.resources.getQuantityString(R.plurals.status_on, overview.encounters, overview.encounters)

        /** Null while the clock agrees with those of the neighbours. */
        fun clock(ui: ScreenActivity, overview: Overview): Status? = if (!overview.clockSuspect) null else
            Status(ui.getString(R.string.status_clock), R.drawable.ic_clock, true, R.string.check) { ui.start(Intent(Settings.ACTION_DATE_SETTINGS)) }
    }
}
