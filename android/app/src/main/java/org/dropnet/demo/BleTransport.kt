// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("MissingPermission", "DEPRECATION")
package org.dropnet.demo

import android.bluetooth.*
import android.bluetooth.le.*
import android.content.*
import android.location.LocationManager
import android.os.*
import android.provider.Settings
import org.dropnet.core.*
import java.util.UUID
import kotlin.random.Random

internal class BleTransport(
    private val context: Context,
    private val worker: Handler,
    private val node: NodeApi,
    private val schedule: BleWindows,
    private val alarm: (Long) -> Unit,
    private val catchUp: () -> Unit,
    private val state: (Host.Radio) -> Unit,
    private val event: (String) -> Unit,
) {
    private val manager = context.getSystemService(BluetoothManager::class.java)
    private val adapter get() = manager?.adapter
    private val labels = object : LinkedHashMap<String, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String>) = size > 256
    }
    private val pauses = BlePauses()
    private val links = mutableSetOf<BleLink>()
    private var offerDue = false
    private var nextOffer = 0L
    private val slots = BleSlots<BluetoothDevice>()
    private val power = context.getSystemService(PowerManager::class.java)
    private var scanError = false
    private var scanDue = Long.MAX_VALUE
    private var retryAt = Long.MAX_VALUE
    private var running = false
    private var active = false
    private var visible = false
    private var server: BleServer? = null
    private var scan: ScanCallback? = null
    private val scanStep = Runnable {
        catchUp()
        scheduleScan()
    }
    private val offer = Runnable {
        offerDue = false
        nextOffer = now() + 10_000
        schedule.offer()
        scheduleScan()
    }

    private fun now() = SystemClock.elapsedRealtime()

    fun offered() {
        pauses.offered()
        if (!running || offerDue) return
        offerDue = true
        worker.postDelayed(offer, maxOf(0, nextOffer - now()))
    }

    private fun link(device: BluetoothDevice, central: Boolean): BleLink {
        catchUp()
        val label = labels.getOrPut(device.address) { UUID.randomUUID().toString() }
        val encounter = pauses.Encounter(label, central)
        val wake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DropNet:link")
        wake.setReferenceCounted(false)
        wake.acquire(100_000L)
        val link = BleLink(device, central, worker, node, label,
            notifyPeer = { server?.send(device, it) == true },
            requestClose = { server?.finish(it) ?: it.lost() }) { ended, outcome, line ->
            if (wake.isHeld) wake.release()
            slots.ended(device, central)
            links.remove(ended)
            event(line)
            if (active) {
                encounter.ended(now(), outcome, visible, Random.nextLong(3000))
                scheduleScan()
            }
        }
        links.add(link)
        scheduleScan()
        return link
    }

    private fun startServer() {
        if (!active) return
        retryAt = Long.MAX_VALUE
        val radio = adapter ?: return
        server = BleServer(worker, radio, accept = { device, mtu ->
            if (!slots.subscribe(device, now())) null else link(device, false).apply { mtuChanged(mtu) }
        }, changed = ::scheduleScan, advertised = {
            if (visible != it) {
                visible = it
                reportState()
            }
            scheduleScan()
        }, failed = ::retryServer)
        try { server!!.start(context, checkNotNull(manager)) } catch (_: RuntimeException) { retryServer() }
    }

    private fun retryServer() {
        links.filterNot { it.central }.forEach { it.stop() }
        server?.stop()
        server = null
        visible = false
        reportState()
        retryAt = now() + 10_000
        scheduleScan()
    }

    private fun reportState() {
        val location = when {
            Build.VERSION.SDK_INT >= 31 -> true
            Build.VERSION.SDK_INT >= 28 -> context.getSystemService(LocationManager::class.java)?.isLocationEnabled != false
            else -> Settings.Secure.getInt(context.contentResolver, Settings.Secure.LOCATION_MODE, 1) != 0
        }
        state(when {
            !location -> Host.Radio.LOCATION_OFF
            visible -> Host.Radio.ON
            else -> Host.Radio.ON_SCAN_ONLY
        })
    }

    private fun startScan(mode: BleWindows.Mode) {
        val callback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                worker.post {
                    if (scan !== this) return@post
                    scanError = false
                    val device = result.device
                    val label = labels[device.address]
                    if (label != null && pauses.blocked(label, now())) return@post
                    if (slots.call(device, now())) link(device, true).connect(context)
                }
            }

            override fun onScanFailed(errorCode: Int) {
                worker.post { if (scan === this) scanFailed() }
            }
        }
        scan = callback
        val filters = listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE)).build())
        val power = if (mode == BleWindows.Mode.FAST) ScanSettings.SCAN_MODE_LOW_LATENCY else ScanSettings.SCAN_MODE_LOW_POWER
        try {
            checkNotNull(adapter?.bluetoothLeScanner).startScan(filters, ScanSettings.Builder().setScanMode(power).build(), callback)
            if (mode == BleWindows.Mode.CONTINUOUS && !scanError) event("ble scan continuous")
        } catch (_: RuntimeException) { scanFailed() }
    }

    private fun scanFailed() {
        scan = null
        if (!scanError) event("ble scan failed")
        scanError = true
        schedule.failed(now())
        scheduleScan()
    }

    private fun stopScan() {
        scan?.let { runCatching { adapter?.bluetoothLeScanner?.stopScan(it) } }
        scan = null
    }

    fun scheduleScan() {
        if (!active) return
        val time = now()
        if (time >= retryAt) startServer()
        server?.tick(time)
        val before = schedule.mode
        val interactive = power.isInteractive
        val renew = before != null && time >= scanDue
        scanDue = schedule.tick(time, interactive, slots.outgoing)
        worker.removeCallbacks(scanStep)
        val due = minOf(scanDue, retryAt, server?.nextCheck ?: Long.MAX_VALUE)
        if (due != Long.MAX_VALUE) worker.postDelayed(scanStep, maxOf(1, due - now()))
        alarm(if (interactive) Long.MAX_VALUE else due)
        if (before != schedule.mode || renew) {
            stopScan()
            schedule.mode?.let { startScan(it) }
        }
    }

    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (!running) return
            if (intent.action == Intent.ACTION_SCREEN_ON || intent.action == Intent.ACTION_SCREEN_OFF) {
                catchUp()
                scheduleScan()
            } else if (intent.action == LocationManager.MODE_CHANGED_ACTION) {
                if (active) reportState()
            } else when (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1)) {
                BluetoothAdapter.STATE_ON -> worker.postDelayed({ startRadio() }, 1000)
                BluetoothAdapter.STATE_TURNING_OFF, BluetoothAdapter.STATE_OFF -> {
                    stopRadio()
                    state(Host.Radio.BLUETOOTH_OFF)
                }
            }
        }
    }

    fun start() {
        if (running) return
        running = true
        val filter = IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED)
        filter.addAction(Intent.ACTION_SCREEN_ON)
        filter.addAction(Intent.ACTION_SCREEN_OFF)
        if (Build.VERSION.SDK_INT <= 30) filter.addAction(LocationManager.MODE_CHANGED_ACTION)
        context.registerReceiver(receiver, filter, null, worker)
        startRadio()
    }

    private fun startRadio() {
        if (!running || active) return
        try {
            val radio = adapter ?: return state(Host.Radio.UNSUPPORTED)
            if (!radio.isEnabled) return state(Host.Radio.BLUETOOTH_OFF)
            active = true
            reportState()
            startServer()
            scheduleScan()
        } catch (_: SecurityException) {
            stopRadio()
            state(Host.Radio.NO_PERMISSION)
        }
    }

    private fun stopRadio() {
        active = false
        visible = false
        worker.removeCallbacks(scanStep)
        retryAt = Long.MAX_VALUE
        alarm(Long.MAX_VALUE)
        links.toList().forEach { it.stop() }
        stopScan()
        schedule.reset()
        server?.stop()
        server = null
    }

    fun stop() {
        if (running) context.unregisterReceiver(receiver)
        running = false
        worker.removeCallbacks(offer)
        offerDue = false
        stopRadio()
    }
}
