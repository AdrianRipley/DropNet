// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("DEPRECATION")
package org.dropnet.demo

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

/**
 * Opt-in foreground service (type connectedDevice) that keeps BLE participation
 * running with the screen off. Started only by an explicit user action in
 * MainActivity; the persistent notification has a Stop action. Not sticky: if the
 * system kills it, participation stays off until the user restarts it.
 */
class ParticipationService : Service() {
    companion object {
        const val ACTION_STOP = "org.dropnet.demo.STOP_PARTICIPATION"
        private const val CHANNEL = "participation"
        private const val ID = 7

        fun start(context: Context) {
            val intent = Intent(context, ParticipationService::class.java)
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
        }
        fun stop(context: Context) {
            context.startService(Intent(context, ParticipationService::class.java).setAction(ACTION_STOP))
        }
    }

    private val listener: (String) -> Unit = { message -> post(message) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { shutdown(); return START_NOT_STICKY }
        val notification = build("Partecipazione in background attiva")
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
            else startForeground(ID, notification)
        } catch (_: RuntimeException) {
            // E.g. missing Bluetooth permission or background-start restriction: do not run silently.
            stopSelf(); return START_NOT_STICKY
        }
        if (!Participation.serviceActive) {
            Participation.serviceActive = true
            Participation.addListener(listener)
        }
        val transport = Participation.transport(this)
        transport.start()
        if (!transport.running) shutdown()
        return START_NOT_STICKY
    }

    private fun shutdown() {
        if (Participation.serviceActive) {
            Participation.serviceActive = false
            Participation.removeListener(listener)
            Participation.transport(this).stop()
        }
        if (Build.VERSION.SDK_INT >= 24) stopForeground(STOP_FOREGROUND_REMOVE) else stopForeground(true)
        stopSelf()
    }

    override fun onDestroy() {
        if (Participation.serviceActive) {
            Participation.serviceActive = false
            Participation.removeListener(listener)
            Participation.transport(this).stop()
        }
        super.onDestroy()
    }

    private fun post(text: String) {
        if (Participation.serviceActive) getSystemService(NotificationManager::class.java).notify(ID, build(text))
    }

    private fun build(text: String): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "Partecipazione DropNet", NotificationManager.IMPORTANCE_LOW))
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val stop = PendingIntent.getService(this, 1,
            Intent(this, ParticipationService::class.java).setAction(ACTION_STOP), flags)
        val open = PendingIntent.getActivity(this, 2, Intent(this, MainActivity::class.java), flags)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle("DropNet: inoltro Bluetooth attivo")
            .setContentText(text)
            .setOngoing(true).setOnlyAlertOnce(true)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Ferma", stop).build())
            .build()
    }
}
