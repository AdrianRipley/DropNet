// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ParcelUuid
import android.os.SystemClock
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Foreground service for background BLE operation.
 * Runs periodic scans and maintains advertising with battery-optimized duty cycling.
 */
class BackgroundTransportService : Service() {

    companion object {
        private const val TAG = "BackgroundTransport"
        const val CHANNEL_ID = "dropnet_background"
        const val NOTIFICATION_ID = 1
        const val WORK_NAME = "dropnet_background_work"
        const val SERVICE_UUID = "73ead001-d151-4c5e-a2d8-a4bfe374a300"

        // Battery-optimized scan intervals
        private const val SCAN_DUTY_CYCLE_MS = 2000      // 2s scanning
        private const val SCAN_INTERVAL_MS = 10000       // Every 10s
        private const val ADVERTISE_DUTY_CYCLE_MS = 1000 // 1s advertising
        private const val ADVERTISE_INTERVAL_MS = 15000  // Every 15s

        // Scan mode: low latency for foreground, balanced for background
        private const val SCAN_MODE_FOREGROUND = ScanSettings.SCAN_MODE_LOW_LATENCY
        private const val SCAN_MODE_BACKGROUND = ScanSettings.SCAN_MODE_BALANCED
    }

    private val handler = Handler(Looper.getMainLooper())
    private var manager: BluetoothManager? = null
    private var adapter: BluetoothAdapter? = null
    private var scanner: BluetoothLeScanner? = null
    private var advertiser: BluetoothLeAdvertiser? = null
    private var notificationManager: NotificationManager? = null
    private var isScanning = false
    private var isAdvertising = false
    private var isForeground = false
    private var lastScanStart = 0L
    private var lastAdvertiseStart = 0L
    private val random = java.security.SecureRandom()

    override fun onCreate() {
        super.onCreate()
        manager = getSystemService(BluetoothManager::class.java)
        adapter = manager?.adapter
        scanner = adapter?.bluetoothLeScanner
        advertiser = adapter?.bluetoothLeAdvertiser
        notificationManager = getSystemService(NotificationManager::class.java)
        createNotificationChannel()
    }

    @SuppressLint("MissingPermission")
    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "DropNet Background Transport",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Periodic BLE scanning and advertising for DropNet mesh"
                setShowBadge(false)
                lockscreenVisibility = Notification.VISIBILITY_PRIVATE
            }
            notificationManager?.createNotificationChannel(channel)
        }
    }

    private fun createNotification(): Notification {
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            this, 0, intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("DropNet attivo in background")
            .setContentText("Scansione e advertising BLE periodici")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentIntent(pendingIntent)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setOnlyAlertOnce(true)
            .build()
    }

    @SuppressLint("MissingPermission", "ForegroundServiceType")
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (adapter == null || !adapter!!.isEnabled) {
            Log.w(TAG, "Bluetooth not available or disabled")
            stopSelf()
            return START_NOT_STICKY
        }

        // Start as foreground service with proper type for Android 14+
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val serviceTypes = ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
            startForeground(NOTIFICATION_ID, createNotification(), serviceTypes)
        } else {
            startForeground(NOTIFICATION_ID, createNotification())
        }
        isForeground = true

        // Schedule periodic work for battery-optimized scanning
        schedulePeriodicWork()

        // Start initial scan and advertise cycles
        startDutyCycling()

        return START_STICKY
    }

    private fun schedulePeriodicWork() {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.NOT_REQUIRED)
            .setRequiresBatteryNotLow(true)
            .setRequiresCharging(false)
            .build()

        val workRequest = PeriodicWorkRequest.Builder(
            BackgroundScanWorker::class.java,
            15, TimeUnit.MINUTES  // Minimum periodic interval for WorkManager
        ).apply {
            setConstraints(constraints)
            setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 5, TimeUnit.MINUTES)
        }.build()

        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            WORK_NAME,
            ExistingPeriodicWorkPolicy.KEEP,
            workRequest
        )
    }

    @SuppressLint("MissingPermission")
    private fun startDutyCycling() {
        handler.post(scanRunnable)
        handler.postDelayed(advertiseRunnable, 500) // Stagger start
    }

    private val scanRunnable = object : Runnable {
        @SuppressLint("MissingPermission")
        override fun run() {
            if (!isForeground || scanner == null) return

            val now = SystemClock.elapsedRealtime()
            if (now - lastScanStart < SCAN_INTERVAL_MS) {
                handler.postDelayed(this, SCAN_INTERVAL_MS - (now - lastScanStart))
                return
            }

            lastScanStart = now
            isScanning = true

            val settings = ScanSettings.Builder()
                .setScanMode(SCAN_MODE_BACKGROUND)
                .setReportDelay(0)
                .setLegacy(false)
                .setPhy(ScanSettings.PHY_LE_ALL_SUPPORTED)
                .build()

            val filter = ScanFilter.Builder()
                .setServiceUuid(ParcelUuid(UUID.fromString(SERVICE_UUID)))
                .build()

            scanner!!.startScan(listOf(filter), settings, backgroundScanCallback)

            // Stop scan after duty cycle
            handler.postDelayed({
                if (isScanning) {
                    scanner!!.stopScan(backgroundScanCallback)
                    isScanning = false
                }
            }, SCAN_DUTY_CYCLE_MS)

            // Schedule next scan cycle
            handler.postDelayed(this, SCAN_INTERVAL_MS)
        }
    }

    private val advertiseRunnable = object : Runnable {
        @SuppressLint("MissingPermission")
        override fun run() {
            if (!isForeground || advertiser == null) return

            val now = SystemClock.elapsedRealtime()
            if (now - lastAdvertiseStart < ADVERTISE_INTERVAL_MS) {
                handler.postDelayed(this, ADVERTISE_INTERVAL_MS - (now - lastAdvertiseStart))
                return
            }

            lastAdvertiseStart = now
            isAdvertising = true

            val settings = AdvertiseSettings.Builder()
                .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
                .setConnectable(true)
                .setTimeout(0)
                .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_LOW)
                .build()

            val data = AdvertiseData.Builder()
                .addServiceUuid(ParcelUuid(UUID.fromString(SERVICE_UUID)))
                .setIncludeDeviceName(false)
                .build()

            advertiser!!.startAdvertising(settings, data, backgroundAdvertiseCallback)

            // Stop advertise after duty cycle
            handler.postDelayed({
                if (isAdvertising) {
                    advertiser!!.stopAdvertising(backgroundAdvertiseCallback)
                    isAdvertising = false
                }
            }, ADVERTISE_DUTY_CYCLE_MS)

            // Schedule next advertise cycle
            handler.postDelayed(this, ADVERTISE_INTERVAL_MS)
        }
    }

    private val backgroundScanCallback = object : ScanCallback() {
        @SuppressLint("MissingPermission")
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            // Log discovered peer for debugging
            Log.d(TAG, "Background scan found: ${result.device.address} RSSI: ${result.rssi}")
            // In a full implementation, this would trigger connection attempts
            // via BleTransport or store for later connection
        }

        override fun onScanFailed(errorCode: Int) {
            Log.w(TAG, "Background scan failed: $errorCode")
            isScanning = false
        }

        override fun onBatchScanResults(results: java.util.List<ScanResult>) {
            for (result in results) {
                Log.d(TAG, "Batch scan: ${result.device.address} RSSI: ${result.rssi}")
            }
        }
    }

    private val backgroundAdvertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
            Log.d(TAG, "Background advertising started")
        }

        override fun onStartFailure(errorCode: Int) {
            Log.w(TAG, "Background advertising failed: $errorCode")
            isAdvertising = false
        }
    }

    override fun onDestroy() {
        isForeground = false
        handler.removeCallbacks(scanRunnable)
        handler.removeCallbacks(advertiseRunnable)

        if (isScanning) scanner?.stopScan(backgroundScanCallback)
        if (isAdvertising) advertiser?.stopAdvertising(backgroundAdvertiseCallback)

        WorkManager.getInstance(this).cancelUniqueWork(WORK_NAME)
        stopForeground(true)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}

/**
 * Worker for periodic background scans via WorkManager.
 * Runs independently of the service lifecycle.
 */
class BackgroundScanWorker(
    context: Context,
    params: WorkerParameters
) : Worker(context, params) {

    companion object {
        private const val TAG = "BackgroundScanWorker"
    }

    @SuppressLint("MissingPermission")
    override fun doWork(): Result {
        val manager = applicationContext.getSystemService(BluetoothManager::class.java)
        val adapter = manager.adapter
        val scanner = adapter?.bluetoothLeScanner

        if (adapter == null || !adapter.isEnabled || scanner == null) {
            Log.w(TAG, "Bluetooth not available for background scan")
            return Result.retry()
        }

        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_BALANCED)
            .setReportDelay(5000) // Batch results for efficiency
            .setLegacy(false)
            .setPhy(ScanSettings.PHY_LE_ALL_SUPPORTED)
            .build()

        val filter = ScanFilter.Builder()
            .setServiceUuid(ParcelUuid(UUID.fromString(BackgroundTransportService.SERVICE_UUID)))
            .build()

        // Use a one-shot scan callback
        val callback = object : ScanCallback() {
            @SuppressLint("MissingPermission")
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                Log.d(TAG, "WorkManager scan: ${result.device.address} RSSI: ${result.rssi}")
            }

            override fun onScanFailed(errorCode: Int) {
                Log.w(TAG, "WorkManager scan failed: $errorCode")
            }

            override fun onBatchScanResults(results: java.util.List<ScanResult>) {
                for (result in results) {
                    Log.d(TAG, "WorkManager batch: ${result.device.address} RSSI: ${result.rssi}")
                }
            }
        }

        scanner.startScan(listOf(filter), settings, callback)

        // Scan for a brief period
        Thread.sleep(2000)
        scanner.stopScan(callback)

        return Result.success()
    }
}