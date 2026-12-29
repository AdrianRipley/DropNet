// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("MissingPermission", "DEPRECATION")
package org.dropnet.demo

import android.app.ActivityManager
import android.bluetooth.*
import android.bluetooth.le.*
import android.content.*
import android.location.LocationManager
import android.os.*
import android.provider.Settings
import org.dropnet.core.*
import kotlin.random.Random

internal class BleTransport(
    private val context: Context,
    private val worker: Handler,
    private val node: NodeApi,
    private val schedule: BleWindows,
    private val peers: BlePeers,
    private val metrics: BleMetrics,
    private val alarm: (Long) -> Unit,
    private val catchUp: () -> Unit,
    private val state: (Host.Radio) -> Unit,
    private val event: (String) -> Unit,
) {
    private val manager = context.getSystemService(BluetoothManager::class.java)
    private val adapter get() = manager?.adapter
    private val links = mutableSetOf<BleLink>()
    private var offerDue = false
    private var nextOffer = 0L
    private val slots = BleSlots<BluetoothDevice>(Build.VERSION.SDK_INT, context.getSystemService(ActivityManager::class.java).isLowRamDevice)
    private val power = context.getSystemService(PowerManager::class.java)
    private var location = true
    private var scanDue = Long.MAX_VALUE
    private val serverRetry = BleBackoff()
    private var retryAt = Long.MAX_VALUE
    private var running = false
    private var active = false
    private var visible = false
    private var server: BleServer? = null
    private var scan: ScanCallback? = null
    private val filters = listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE)).build())
    private var background = false
    private var foreground = false
    private var delivery = ScanDelivery(false, false, Build.VERSION.SDK_INT)
    private var twoMegabit = false
    // Errors arrive soon after a start. Shorter than a fast window.
    private val settled = Runnable {
        val listen = background && !delivery.callbackOnly
        if (active && location && delivery.failed && (schedule.pending || !listen)) {
            delivery.settled()
            reportState()
        }
    }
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
        if (!running || offerDue) return
        offerDue = true
        worker.postDelayed(offer, maxOf(0, nextOffer - now()))
    }

    private fun caller(device: BluetoothDevice) = links.firstOrNull { it.central && it.device == device }?.call

    private fun link(device: BluetoothDevice, central: Boolean): BleLink {
        val label = peers.label(device.address)
        val encounter = peers.pauses.Encounter(label, central)
        val wake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DropNet:link")
        wake.setReferenceCounted(false)
        wake.acquire(BleMetrics.WAKE_MS)
        val acquired = now()
        val link = BleLink(device, central, worker, node, label, metrics, catchUp,
            notifyPeer = { server?.send(device, it) == true },
            requestClose = { server?.finish(it) ?: it.lost() }, caller = { caller(device) }) { ended, outcome, line ->
            if (wake.isHeld) wake.release()
            metrics.ended(central, outcome, now() - acquired)
            slots.ended(device, central)
            links.remove(ended)
            event(line)
            if (active) {
                encounter.ended(now(), outcome, visible, Random.nextLong(3000), ended.stalledSetup)
                scheduleScan()
            }
        }
        links.add(link)
        // Do not block a descriptor response or connectGatt on scan registration.
        worker.post { scheduleScan() }
        return link
    }

    private fun startServer() {
        if (!active) return
        retryAt = Long.MAX_VALUE
        val radio = adapter ?: return
        // A missing advertiser is common on scan-only controllers. Do not retry every ten seconds.
        if (radio.bluetoothLeAdvertiser == null) return
        server = BleServer(worker, radio, accept = { device, mtu ->
            val crossing = caller(device)?.answered == false
            if (!slots.subscribe(device, now(), crossing)) null else link(device, false).apply { mtuChanged(mtu) }
        }, changed = ::scheduleScan, ready = serverRetry::reset, advertised = {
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
        retryAt = serverRetry.failed(now())
        scheduleScan()
    }

    private fun locationEnabled() = when {
        Build.VERSION.SDK_INT >= 31 -> true
        Build.VERSION.SDK_INT >= 28 -> context.getSystemService(LocationManager::class.java)?.isLocationEnabled != false
        else -> Settings.Secure.getInt(context.contentResolver, Settings.Secure.LOCATION_MODE, 1) != 0
    }

    private fun reportState() = state(radioStatus(location, delivery.failed, visible))

    fun matches(results: List<ScanResult>, received: Long? = null, listener: Boolean = false) {
        // A previous process's listener can still deliver while the new one waits for quota.
        if (!active || !location) return
        val handled = now()
        var fresh = false
        var stale = false
        for (result in results) {
            val seen = result.seenMillis
            // A cold handoff was already counted by the receiver.
            if (received != null) metrics.sighting(seen, received, handled)
            if (freshScan(handled - seen, result.isConnectable)) fresh = true
            else if (result.isConnectable && handled - seen > FRESH_MS) stale = true
        }
        val failed = delivery.failed
        val renew = delivery.results(fresh, stale, listener)
        if (failed != delivery.failed) reportState()
        if (renew) {
            event("ble scan late")
            stopScanning()
            scheduleScan()
        }
        if (!fresh) return
        for (result in results) {
            if (slots.full) return
            if (result.usable()) call(result.device)
        }
    }

    fun recovered(matches: List<Candidate<BluetoothDevice>>) {
        if (!active || !location) return
        for (match in matches) {
            if (slots.full) return
            if (match.fresh(now())) call(match.device)
        }
    }

    private fun call(device: BluetoothDevice) {
        if (peers.canCall(device.address, now()) && slots.call(device, now())) link(device, true).connect(context, twoMegabit)
    }

    private fun startScan(mode: BleWindows.Mode) {
        val callback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) = onBatchScanResults(listOf(result))

            override fun onBatchScanResults(results: List<ScanResult>) {
                val received = now()
                worker.post { if (scan === this) matches(results, received) }
            }

            override fun onScanFailed(errorCode: Int) {
                worker.post { if (scan === this) scanFailed(errorCode, false) }
            }
        }
        scan = callback
        val power = if (mode == BleWindows.Mode.FAST) ScanSettings.SCAN_MODE_LOW_LATENCY else ScanSettings.SCAN_MODE_LOW_POWER
        try {
            checkNotNull(adapter?.bluetoothLeScanner).startScan(filters, ScanSettings.Builder().setScanMode(power).build(), callback)
            started()
            if (mode == BleWindows.Mode.CONTINUOUS) event("ble scan continuous")
        } catch (_: RuntimeException) { scanFailed(0, false) }
    }

    private fun started() {
        worker.removeCallbacks(settled)
        if (delivery.failed) worker.postDelayed(settled, 1000)
    }

    fun scanFailed(code: Int, listener: Boolean) {
        if (listener && !schedule.pending) return
        worker.removeCallbacks(settled)
        val throttled = Build.VERSION.SDK_INT >= 33 && code == ScanCallback.SCAN_FAILED_SCANNING_TOO_FREQUENTLY
        if (listener) ScanReceiver.stop(context)
        stopScan()
        event("ble scan failed")
        // Losing a supplementary fast window does not take down a registered listener.
        if (listener || !schedule.pending) {
            delivery.rejected(throttled, listener)
            reportState()
        }
        schedule.failed(now(), throttled, listener)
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
        val listening = schedule.pending
        val interactive = power.isInteractive
        val renew = before != null && time >= scanDue
        val listen = background && !delivery.callbackOnly
        scanDue = schedule.tick(time, interactive && (foreground || !listen), slots.full, listen, location)
        worker.removeCallbacks(scanStep)
        val due = minOf(scanDue, retryAt, server?.nextCheck ?: Long.MAX_VALUE)
        if (due != Long.MAX_VALUE) worker.postDelayed(scanStep, maxOf(1, due - now()))
        alarm(if (interactive) Long.MAX_VALUE else due)
        if (listening != schedule.pending) {
            if (!schedule.pending) ScanReceiver.stop(context) else {
                val code = try {
                    ScanReceiver.start(context, checkNotNull(adapter?.bluetoothLeScanner), filters, delivery.delay)
                } catch (_: RuntimeException) { -1 }
                if (code != 0) return scanFailed(code, true)
                started()
                event("ble scan continuous")
            }
        }
        if (before != schedule.mode || renew || listening != schedule.pending) {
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
                if (active) {
                    location = locationEnabled()
                    scheduleScan()
                    reportState()
                }
            } else when (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1)) {
                BluetoothAdapter.STATE_ON -> worker.postDelayed({ startRadio() }, 1000)
                BluetoothAdapter.STATE_TURNING_OFF, BluetoothAdapter.STATE_OFF -> {
                    stopRadio()
                    state(Host.Radio.BLUETOOTH_OFF)
                }
            }
        }
    }

    fun start(background: Boolean, foreground: Boolean) {
        this.background = background
        this.foreground = foreground
        if (running) return scheduleScan()
        val filter = IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED)
        filter.addAction(Intent.ACTION_SCREEN_ON)
        filter.addAction(Intent.ACTION_SCREEN_OFF)
        if (Build.VERSION.SDK_INT <= 30) filter.addAction(LocationManager.MODE_CHANGED_ACTION)
        context.registerReceiver(receiver, filter, null, worker)
        running = true
        startRadio()
    }

    private fun startRadio() {
        if (!running || active) return
        try {
            val radio = adapter ?: return state(Host.Radio.UNSUPPORTED)
            if (!radio.isEnabled) return state(Host.Radio.BLUETOOTH_OFF)
            twoMegabit = runCatching { radio.isLe2MPhySupported }.getOrDefault(false)
            delivery = runCatching {
                ScanDelivery(radio.isOffloadedFilteringSupported, radio.isOffloadedScanBatchingSupported, Build.VERSION.SDK_INT)
            }.getOrElse { ScanDelivery(false, false, Build.VERSION.SDK_INT) }
            location = locationEnabled()
            active = true
            reportState()
            startServer()
            scheduleScan()
        } catch (_: SecurityException) {
            stopRadio()
            state(Host.Radio.NO_PERMISSION)
        }
    }

    private fun stopScanning() {
        stopScan()
        if (schedule.pending) ScanReceiver.stop(context)
        schedule.reset()
    }

    private fun stopRadio() {
        active = false
        visible = false
        worker.removeCallbacks(scanStep)
        worker.removeCallbacks(settled)
        retryAt = Long.MAX_VALUE
        serverRetry.reset()
        alarm(Long.MAX_VALUE)
        links.toList().forEach { it.stop() }
        stopScanning()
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
