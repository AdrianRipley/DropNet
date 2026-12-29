// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("MissingPermission", "DEPRECATION")
package org.dropnet.demo

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.*
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.le.*
import android.content.*
import android.os.Build
import android.os.Bundle
import android.os.SystemClock

internal val ScanResult.seenMillis get() = timestampNanos / 1_000_000
internal fun ScanResult.usable() = freshScan(SystemClock.elapsedRealtime() - seenMillis, isConnectable)

// System-held transient extras, never persisted. Omit advertisements and signal levels.
internal fun candidateExtras(matches: List<Candidate<BluetoothDevice>>) = Bundle().apply {
    putParcelableArrayList("devices", ArrayList(matches.map { it.device }))
    putLongArray("seen", LongArray(matches.size) { matches[it].seen })
}

internal fun Bundle?.candidates(): List<Candidate<BluetoothDevice>> {
    val devices = this?.getParcelableArrayList<BluetoothDevice>("devices") ?: return emptyList()
    val seen = getLongArray("seen") ?: return emptyList()
    if (devices.size != seen.size) return emptyList()
    return devices.mapIndexed { i, device -> Candidate(device, seen[i]) }
}

/** A private, explicit target. The scanner must fill in the result list or error code. */
class ScanReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != MATCH) return
        val received = SystemClock.elapsedRealtime()
        val result = goAsync()
        Participation.of(context).scanned(intent, received) { result.finish() }
    }

    companion object {
        private const val MATCH = "org.dropnet.demo.SCAN"
        internal fun token(context: Context, flags: Int): PendingIntent? {
            val mutable = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            return PendingIntent.getBroadcast(context, 0, Intent(context, ScanReceiver::class.java).setAction(MATCH),
                flags or mutable)
        }

        internal fun start(context: Context, scanner: BluetoothLeScanner, filters: List<ScanFilter>, delay: Long): Int {
            // A previous process may still own the same registration.
            val previous = token(context, PendingIntent.FLAG_NO_CREATE)
            if (previous != null) scanner.stopScan(previous)
            val intent = previous ?: checkNotNull(token(context, 0))
            val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_POWER)
                .setReportDelay(delay).build()
            return scanner.startScan(filters, settings, intent)
        }

        internal fun stop(context: Context) {
            val intent = token(context, PendingIntent.FLAG_NO_CREATE) ?: return
            runCatching { context.getSystemService(BluetoothManager::class.java)?.adapter?.bluetoothLeScanner?.stopScan(intent) }
            intent.cancel()
        }

        internal fun userStopped(context: Context): Boolean {
            if (Build.VERSION.SDK_INT < 33) return false
            val manager = context.getSystemService(ActivityManager::class.java)
            return manager.getHistoricalProcessExitReasons(null, 0, 1).firstOrNull()?.reason ==
                ApplicationExitInfo.REASON_USER_REQUESTED
        }
    }
}

/** On Android 12+ a scan match alone does not grant permission to start a foreground service.
 * Run at most one call. JobScheduler holds the wake lock and may stop this job at any time. */
class ScanJob : JobService() {
    private val runs = ScanRuns()

    override fun onStartJob(params: JobParameters): Boolean {
        val host = Participation.of(this)
        if (!host.eligible()) return false
        val manager = getSystemService(NotificationManager::class.java)
        val notification = ParticipationService.notification(this, 120_000)
        if (!ParticipationService.canNotify(this)) return false
        manager.notify(JOB, notification)
        host.callOnce(params.transientExtras, runs.start {
            manager.cancel(JOB)
            jobFinished(params, false)
        })
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        runs.stop()?.let { Participation.current()?.cancelCall(it) }
        getSystemService(NotificationManager::class.java).cancel(JOB)
        return false
    }

    companion object {
        internal const val JOB = 9

        internal fun cancel(context: Context) {
            if (Build.VERSION.SDK_INT >= 31) context.getSystemService(JobScheduler::class.java).cancel(JOB)
        }

        internal fun schedule(context: Context, extras: Bundle = Bundle()): Boolean {
            if (Build.VERSION.SDK_INT < 31) return false
            if (!ParticipationService.canNotify(context)) return false
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (jobs.getPendingJob(JOB) != null) return true
            val job = JobInfo.Builder(JOB, ComponentName(context, ScanJob::class.java)).setTransientExtras(extras).setExpedited(true).build()
            return jobs.schedule(job) == JobScheduler.RESULT_SUCCESS
        }
    }
}
