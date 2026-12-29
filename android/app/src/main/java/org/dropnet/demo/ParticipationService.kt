// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest
import android.app.*
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

class ParticipationService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val host = Participation.of(this)
        if (intent?.action == STOP) {
            // Participation stops the service once the worker has saved the choice.
            host.participate(false, false)
            return START_NOT_STICKY
        }
        try {
            val notification = notification(this)
            when {
                Build.VERSION.SDK_INT >= 31 -> startForeground(7, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
                Build.VERSION.SDK_INT >= 29 -> startForeground(7, notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)
                else -> startForeground(7, notification)
            }
        } catch (_: RuntimeException) {
            host.denied()
            stopSelf(startId)
            return START_NOT_STICKY
        }
        if (!host.eligible()) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        host.serviceChanged(true, intent?.extras)
        return START_STICKY
    }

    override fun onDestroy() {
        Participation.of(this).serviceChanged(false)
        super.onDestroy()
    }

    companion object {
        const val STOP = "org.dropnet.demo.STOP_PARTICIPATION"

        internal fun canNotify(context: Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return stopVisible(manager.areNotificationsEnabled(),
                manager.getNotificationChannel("participation")?.importance == NotificationManager.IMPORTANCE_NONE)
        }

        internal fun notification(context: Context, timeout: Long = 0): Notification {
            val stop = PendingIntent.getService(context, 1, Intent(context, ParticipationService::class.java).setAction(STOP),
                PendingIntent.FLAG_IMMUTABLE)
            return builder(context, "participation", R.string.service_channel, NotificationManager.IMPORTANCE_LOW)
                .setContentTitle(context.getString(R.string.service_running))
                .apply {
                    if (Build.VERSION.SDK_INT == 30) setContentText(context.getString(R.string.service_location))
                }
                .setOngoing(true).setOnlyAlertOnce(true).setTimeoutAfter(timeout)
                .addAction(Notification.Action.Builder(null, context.getString(R.string.service_stop), stop).build()).build()
        }

        private fun builder(context: Context, channel: String, title: Int, importance: Int): Notification.Builder {
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(channel, context.getString(title), importance))
            val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
            return Notification.Builder(context, channel).setSmallIcon(R.drawable.ic_notification).setContentIntent(open)
        }

        fun message(context: Context) {
            if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) return
            val manager = context.getSystemService(NotificationManager::class.java)
            if (!manager.areNotificationsEnabled()) return
            runCatching {
                val notification = builder(context, "messages", R.string.service_messages, NotificationManager.IMPORTANCE_DEFAULT)
                    .setContentTitle(context.getString(R.string.service_new_message)).setAutoCancel(true).build()
                manager.notify(8, notification)
            }
        }
    }
}
