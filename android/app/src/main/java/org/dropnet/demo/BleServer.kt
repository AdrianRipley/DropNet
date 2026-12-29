// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("MissingPermission", "DEPRECATION")
package org.dropnet.demo

import android.bluetooth.*
import android.bluetooth.le.*
import android.content.Context
import android.os.Handler
import android.os.ParcelUuid
import android.os.SystemClock
import org.dropnet.core.GattSubscription

/** A fresh callback object on every restart keeps late callbacks away from new links. */
internal class BleServer(
    private val worker: Handler,
    private val adapter: BluetoothAdapter,
    private val accept: (BluetoothDevice, Int) -> BleLink?,
    private val changed: () -> Unit,
    private val ready: () -> Unit,
    private val advertised: (Boolean) -> Unit,
    private val failed: () -> Unit,
) : BluetoothGattServerCallback() {
    private var server: BluetoothGattServer? = null
    private var stopping = false
    private val subscriptions = mutableMapOf<BluetoothDevice, GattSubscription<BleLink>>()
    private val waiting = BleWaiting<BluetoothDevice>()
    private val tx = BluetoothGattCharacteristic(TX, BluetoothGattCharacteristic.PROPERTY_NOTIFY, 0)
    private var setupDue = Long.MAX_VALUE
    private val advertising = BleAdvertising()
    private var callback: AdvertiseCallback? = null
    val nextCheck get() = minOf(advertising.due, waiting.nextCheck, setupDue)

    fun tick(now: Long) {
        if (stopping) return
        waiting.expire(now)
        if (now >= setupDue) {
            setupDue = Long.MAX_VALUE
            return failed()
        }
        if (now < advertising.due) return
        if (advertising.awaitingResult) {
            stopAdvertising()
            advertising.result(now, false)
            advertised(false)
        } else advertise()
    }

    fun start(context: Context, manager: BluetoothManager) {
        server = manager.openGattServer(context, this)
        val service = BluetoothGattService(SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY)
        service.addCharacteristic(BluetoothGattCharacteristic(RX,
            BluetoothGattCharacteristic.PROPERTY_WRITE or BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE,
            BluetoothGattCharacteristic.PERMISSION_WRITE))
        tx.addDescriptor(BluetoothGattDescriptor(CCC, BluetoothGattDescriptor.PERMISSION_WRITE or BluetoothGattDescriptor.PERMISSION_READ))
        service.addCharacteristic(tx)
        if (server?.addService(service) == true) setupDue = SystemClock.elapsedRealtime() + 10_000 else failed()
    }

    fun stop() {
        stopping = true
        stopAdvertising()
        retireIfIdle()
    }

    private fun retireIfIdle() {
        if (!stopping || subscriptions.values.any { it.closing }) return
        runCatching { server?.close() }
        server = null
    }

    fun finish(link: BleLink) {
        val device = link.device
        subscriptions[device]?.finish(link,
            notify = { runCatching { send(device, it) } },
            later = { ms, task -> worker.postDelayed({ task(); retireIfIdle() }, ms) },
            cancel = {
                // Android drops only our own GATT hold. Acquire it only at the
                // fallback, for a TX subscriber that ignored the close marker.
                runCatching {
                    val gatt = server ?: return@runCatching
                    if (link.canCancelConnection() && gatt.connect(device, false)) gatt.cancelConnection(device)
                }
                link.lost()
            })
    }

    fun send(device: BluetoothDevice, value: ByteArray): Boolean {
        tx.value = value
        return server?.notifyCharacteristicChanged(device, tx, false) == true
    }

    private fun post(block: BluetoothGattServer.() -> Unit) {
        worker.post {
            try { server?.block() } catch (_: RuntimeException) { if (!stopping) failed() }
        }
    }

    private fun stopAdvertising() {
        val old = callback ?: return
        callback = null
        runCatching { adapter.bluetoothLeAdvertiser?.stopAdvertising(old) }
    }

    private fun advertise() {
        stopAdvertising()
        val attempt = object : AdvertiseCallback() {
            override fun onStartSuccess(settingsInEffect: AdvertiseSettings) { worker.post { result(this, true) } }
            override fun onStartFailure(errorCode: Int) {
                worker.post { result(this, false, errorCode == ADVERTISE_FAILED_FEATURE_UNSUPPORTED) }
            }
        }
        callback = attempt
        advertising.starting(SystemClock.elapsedRealtime())
        // During renewal the old advert is already gone.
        advertised(false)
        try {
            val advertiser = adapter.bluetoothLeAdvertiser ?: return result(attempt, false)
            advertiser.startAdvertising(
                // The highest power, nominally 1 dBm: the level a phone takes when none is named is 8 dB weaker.
                AdvertiseSettings.Builder().setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_BALANCED)
                    .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_HIGH).setConnectable(true).build(),
                AdvertiseData.Builder().addServiceUuid(ParcelUuid(SERVICE)).setIncludeDeviceName(false).build(), attempt)
        } catch (_: RuntimeException) { result(attempt, false) }
    }

    private fun result(attempt: AdvertiseCallback, success: Boolean, unsupported: Boolean = false) {
        if (callback !== attempt || stopping) return
        advertising.result(SystemClock.elapsedRealtime(), success, unsupported)
        advertised(success)
    }

    override fun onServiceAdded(status: Int, service: BluetoothGattService) = post {
        if (stopping) return@post
        setupDue = Long.MAX_VALUE
        if (status != BluetoothGatt.GATT_SUCCESS) return@post failed()
        ready()
        advertise()
        changed()
    }

    override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) = post {
        if (newState == BluetoothProfile.STATE_CONNECTED && !stopping && device !in subscriptions) {
            waiting.connected(device, SystemClock.elapsedRealtime())
            changed()
        } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
            waiting.remove(device)
            subscriptions.remove(device)?.disconnected()?.lost()
            retireIfIdle()
        }
    }

    override fun onMtuChanged(device: BluetoothDevice, mtu: Int) = post {
        subscriptions[device]?.link?.mtuChanged(mtu)
        waiting.mtuChanged(device, mtu)
    }

    private fun enableTx(device: BluetoothDevice): BleLink? {
        if (stopping) return null
        val state = subscriptions[device] ?: GattSubscription()
        return state.subscribe {
            val mtu = waiting.mtu(device, SystemClock.elapsedRealtime()) ?: return@subscribe null
            accept(device, mtu)?.also {
                waiting.remove(device)
                subscriptions[device] = state
            }
        }
    }

    override fun onDescriptorReadRequest(device: BluetoothDevice, requestId: Int, offset: Int, descriptor: BluetoothGattDescriptor) = post {
        val state = subscriptions[device]
        val value = if (state?.link != null || state?.closing == true)
            BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE else BluetoothGattDescriptor.DISABLE_NOTIFICATION_VALUE
        if (descriptor.uuid == CCC && offset in 0..value.size)
            sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, value.copyOfRange(offset, value.size))
        else sendResponse(device, requestId, BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED, 0, null)
        Unit
    }

    override fun onDescriptorWriteRequest(device: BluetoothDevice, requestId: Int, descriptor: BluetoothGattDescriptor,
        preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) = post {
        val valid = descriptor.uuid == CCC && !preparedWrite && offset == 0
        val disable = valid && value.contentEquals(BluetoothGattDescriptor.DISABLE_NOTIFICATION_VALUE)
        val link = if (valid && value.contentEquals(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)) {
            enableTx(device)
        } else null
        val status = if (link != null || disable) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED
        if (responseNeeded && !sendResponse(device, requestId, status, 0, null)) link?.stop()
        else if (disable) subscriptions[device]?.unsubscribe()?.lost() else link?.activate()
    }

    override fun onCharacteristicWriteRequest(device: BluetoothDevice, requestId: Int, characteristic: BluetoothGattCharacteristic,
        preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) = post {
        fun respond(ok: Boolean) {
            val status = if (ok) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED
            if (responseNeeded) check(sendResponse(device, requestId, status, 0, null))
        }
        val link = if (characteristic.uuid == RX && !preparedWrite && offset == 0) subscriptions[device]?.link else null
        if (link == null) respond(false)
        else link.receive(value, ::respond)
    }

    override fun onExecuteWrite(device: BluetoothDevice, requestId: Int, execute: Boolean) = post {
        sendResponse(device, requestId, BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED, 0, null)
        Unit
    }

    override fun onNotificationSent(device: BluetoothDevice, status: Int) = post { subscriptions[device]?.link?.sent(status) }
}
