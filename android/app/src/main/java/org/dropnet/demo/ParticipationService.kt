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

/** Foreground BLE participation persists until the user stops it. */
class ParticipationService : Service() {
    companion object {
        const val ACTION_STOP = "org.dropnet.demo.STOP_PARTICIPATION"
        private const val CHANNEL = "participation"
        private const val ID = 7

        fun notifyDelivered(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java)
            val channel = "messages"
            manager.createNotificationChannel(NotificationChannel(channel, "Messaggi", NotificationManager.IMPORTANCE_DEFAULT))
            if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                != android.content.pm.PackageManager.PERMISSION_GRANTED) return
            if (!manager.areNotificationsEnabled()) return
            val open = PendingIntent.getActivity(context, 2, Intent(context, MainActivity::class.java),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            manager.notify(8, Notification.Builder(context, channel)
                .setSmallIcon(android.R.drawable.stat_notify_chat)
                .setContentTitle("Nuovo messaggio cifrato").setContentIntent(open).setAutoCancel(true).build())
        }

        fun start(context: Context) {
            val intent = Intent(context, ParticipationService::class.java)
            Participation.setBackgroundWanted(context, true)
            try {
                context.startForegroundService(intent)
            } catch (_: IllegalStateException) {
                // Android can restrict starts from the background.
            } catch (_: SecurityException) {
                // Permissions may have changed since the request.
            }
        }
        fun stop(context: Context) {
            Participation.setBackgroundWanted(context, false)
            context.stopService(Intent(context, ParticipationService::class.java))
        }
    }

    private val listener: (String) -> Unit = { message -> post(message) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) Participation.setBackgroundWanted(this, false)
        if (!Participation.backgroundWanted(this)) { shutdown(); return START_NOT_STICKY }
        val notification = build("Partecipazione in background attiva")
        try {
            if (Build.VERSION.SDK_INT in 29..30) startForeground(ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)
            else if (Build.VERSION.SDK_INT >= 31) startForeground(ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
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
        try {
            transport.start()
        } catch (_: SecurityException) {
            shutdown()
            return START_NOT_STICKY
        }
        if (!transport.running) { shutdown(); return START_NOT_STICKY }
        return START_STICKY
    }

    private fun shutdown() {
        if (Participation.serviceActive) {
            Participation.serviceActive = false
            Participation.removeListener(listener)
            Participation.transport(this).stop()
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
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
