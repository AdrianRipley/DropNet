// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest.permission
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        if (!Participation.autostart(context) || !Participation.backgroundWanted(context)) return
        val required = if (Build.VERSION.SDK_INT >= 31)
            listOf(permission.BLUETOOTH_SCAN, permission.BLUETOOTH_CONNECT, permission.BLUETOOTH_ADVERTISE)
        else listOf(permission.ACCESS_FINE_LOCATION)
        if (required.all { context.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED })
            ParticipationService.start(context)
    }
}
