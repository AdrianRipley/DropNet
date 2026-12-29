// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("MissingPermission", "DEPRECATION")
package org.dropnet.demo

import android.bluetooth.*
import android.content.Context
import android.os.Handler
import android.os.SystemClock
import org.dropnet.demo.BleSetup.Stage
import org.dropnet.demo.BleSetup.Reason
import org.dropnet.core.*
import java.util.UUID

internal val SERVICE = UUID.fromString("f7486779-3a15-4e24-a4ff-52b0ba141fac")
internal val RX = UUID.fromString("f748677a-3a15-4e24-a4ff-52b0ba141fac")
internal val TX = UUID.fromString("f748677b-3a15-4e24-a4ff-52b0ba141fac")
internal val CCC = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

/** Serialized on the node thread, including all callbacks from the platform. */
internal class BleLink(
    val device: BluetoothDevice,
    val central: Boolean,
    private val worker: Handler,
    private val node: NodeApi,
    private val label: String,
    private val metrics: BleMetrics,
    private val catchUp: () -> Unit,
    private val notifyPeer: (ByteArray) -> Boolean,
    private val requestClose: (BleLink) -> Unit,
    private val caller: () -> BleCall? = { null },
    private val finished: (BleLink, Session.Outcome, String) -> Unit,
) {
    private val started = SystemClock.elapsedRealtime()
    private val setup = if (central) BleSetup(started) else null
    val call = if (central) BleCall { fail(Reason.YIELDED) } else null
    val stalledSetup get() = setup?.stalled == true
    private var prefer2M = false
    private var gatt: BluetoothGatt? = null
    private var rx: BluetoothGattCharacteristic? = null
    private var tx: BluetoothGattCharacteristic? = null
    private var mtu = 23
    private var session: Session? = null
    private val codec = GattFrames()
    private val sender = GattSender(codec)
    private var aborted = false
    private var closing = false
    private var closed = false
    private var sent = 0
    private var received = 0
    private var bytes = 0
    private val setupTimeout = Runnable { fail(Reason.SETUP_TIMEOUT) }
    private val timeout = Runnable { fail(if (ready()) Reason.WRITE_TIMEOUT else Reason.STAGE_TIMEOUT) }
    private val subscribeStep = Runnable { safely { subscribe() } }
    private val ticker = Runnable { tick() }

    init {
        metrics.attempt(central)
        worker.postDelayed(setupTimeout, 15_000)
    }

    fun connect(context: Context, twoMegabit: Boolean) {
        prefer2M = twoMegabit
        gatt = runCatching { device.connectGatt(context, false, client, BluetoothDevice.TRANSPORT_LE) }.getOrNull()
        if (gatt == null) fail(Reason.REJECTED)
    }

    fun mtuChanged(value: Int) { mtu = value.coerceIn(23, 517) }

    private fun ready() = session != null && !closed

    fun activate() = safely {
        if (ready()) return@safely
        worker.removeCallbacks(setupTimeout)
        worker.removeCallbacks(timeout)
        setup?.advance(Stage.FIRST_FRAME, SystemClock.elapsedRealtime())
        // Incoming CCC writes have already been answered. Keep storage off the GATT setup path.
        catchUp()
        session = node.open(central, label, LinkKind.BLUETOOTH) ?: return@safely close()
        priority(true)
        if (prefer2M) runCatching {
            val phys = BluetoothDevice.PHY_LE_2M_MASK or BluetoothDevice.PHY_LE_1M_MASK
            gatt?.setPreferredPhy(phys, phys, BluetoothDevice.PHY_OPTION_NO_PREFERRED)
        }
        worker.postDelayed(ticker, 1000)
        session!!.start()
        drain()
    }

    private fun tick(): Unit = safely {
        if (closing) return@safely
        if (session?.closed == null) session?.tick()
        drain()
        if (!closed) worker.postDelayed(ticker, 1000)
    }

    fun receive(value: ByteArray, respond: (Boolean) -> Unit = {}) = safely {
        if (closing) return@safely respond(false)
        val frame = try {
            require(ready())
            codec.accept(value)
        } catch (_: IllegalArgumentException) {
            respond(false)
            // A close notification can race the response to the last write.
            closing = true
            if (sender.pending == null) close()
            return@safely
        }
        if (frame != null && received == 0) {
            if (central) call?.answered()
            else if (caller()?.accept(frame) == false) {
                respond(false)
                return@safely close()
            }
        }
        respond(true)
        bytes += value.size
        if (frame != null && session?.closed == null) {
            setup?.received(SystemClock.elapsedRealtime())
            received++
            // A delayed timer on the worker must not let a late HELLO reset the deadline.
            session!!.tick()
            if (session!!.closed == null) metrics.receive(session!!, frame, node::counters)
            drain()
        }
    }

    private fun drain() {
        sender.drain(session ?: return, mtu, ::send, ::close)
    }

    private fun send(value: ByteArray) {
        val accepted = if (central) {
            if (bytes == 0) call?.sending(value)
            val characteristic = checkNotNull(rx)
            val commands = characteristic.properties and BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE != 0
            characteristic.writeType = if (needsResponse(value[0], commands)) BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                else BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
            characteristic.value = value
            gatt?.writeCharacteristic(characteristic) == true
        } else notifyPeer(value)
        if (!accepted) fail(Reason.REJECTED) else worker.postDelayed(timeout, 10_000)
    }

    fun sent(status: Int) = safely {
        if (status != BluetoothGatt.GATT_SUCCESS) return@safely fail(Reason.CALLBACK)
        worker.removeCallbacks(timeout)
        val value = metrics.confirm(sender)
        bytes += value.size
        if (value[0] < 0) sent++
        if (closing) return@safely close()
        session?.tick()
        drain()
    }

    private fun priority(high: Boolean) {
        runCatching { gatt?.requestConnectionPriority(if (high) BluetoothGatt.CONNECTION_PRIORITY_HIGH
            else BluetoothGatt.CONNECTION_PRIORITY_BALANCED) }
    }

    private fun fail(why: Reason) {
        aborted = true
        setup?.failed(why, SystemClock.elapsedRealtime())
        close()
    }

    private fun close() {
        if (closed) return
        if (central) return lost()
        closing = true
        worker.removeCallbacks(setupTimeout)
        worker.removeCallbacks(timeout)
        worker.removeCallbacks(ticker)
        requestClose(this)
    }

    // The losing subscription can outlive its remote client on a shared connection.
    fun canCancelConnection() = caller() == null

    private fun disconnect() {
        worker.removeCallbacks(timeout)
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
    }

    // Explicit stop is an abort. A normal exchange waits for the final write in GattSender.
    fun stop() {
        aborted = true
        setup?.failed(Reason.STOPPED)
        if (!central) close()
        lost()
    }

    fun lost() {
        if (closed) return
        closed = true
        val now = SystemClock.elapsedRealtime()
        worker.removeCallbacks(setupTimeout)
        worker.removeCallbacks(subscribeStep)
        worker.removeCallbacks(ticker)
        if (session != null) priority(false)
        disconnect()
        val outcome = metrics.finish(session, sender, aborted)
        finished(this, outcome, linkReport(setup, mtu, sent, received, bytes, started, now, outcome))
    }

    private inline fun safely(block: () -> Unit) {
        if (!closed) try { block() } catch (_: Exception) { fail(Reason.ERROR) }
    }

    private fun post(block: () -> Unit) { worker.post { safely(block) } }

    private fun completed(stage: Stage, status: Int, success: () -> Unit) {
        val arrived = SystemClock.elapsedRealtime()
        setup?.arrived(stage, status, arrived)
        post {
            if (setup?.stage != stage) return@post
            val now = SystemClock.elapsedRealtime()
            setup.dispatched(stage, now)
            metrics.queued(now - arrived)
            if (status != BluetoothGatt.GATT_SUCCESS) fail(Reason.CALLBACK) else success()
        }
    }

    private fun discover() {
        if (setup?.stage != Stage.CONNECT) return
        setup.advance(Stage.SEARCH, SystemClock.elapsedRealtime())
        if (gatt?.discoverServices() != true) return fail(Reason.REJECTED)
        worker.postDelayed(timeout, DISCOVERY_MS)
    }

    private fun subscribe() {
        if (setup?.stage != Stage.SIZE) return
        setup.advance(Stage.SUBSCRIBE, SystemClock.elapsedRealtime())
        worker.removeCallbacks(subscribeStep)
        val notifications = checkNotNull(tx)
        val descriptor = checkNotNull(notifications.getDescriptor(CCC))
        if (gatt?.setCharacteristicNotification(notifications, true) != true) return fail(Reason.REJECTED)
        descriptor.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
        if (gatt?.writeDescriptor(descriptor) != true) return fail(Reason.REJECTED)
        worker.postDelayed(timeout, 10_000)
    }

    private val client = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) = post {
            if (status != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED) fail(Reason.DISCONNECTED)
            else if (newState == BluetoothProfile.STATE_CONNECTED) discover()
        }

        // May come before the services, when the peer has asked for the size itself.
        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) = post {
            if (status == BluetoothGatt.GATT_SUCCESS) mtuChanged(mtu)
            if (tx != null) subscribe()
        }

        // Ask for the size after discovery. A peer doing reverse discovery can also request an MTU.
        // With some peers this callback may still never come: the setup timer then ends the call.
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) = completed(Stage.SEARCH, status) {
            val service = checkNotNull(gatt.getService(SERVICE))
            rx = checkNotNull(service.getCharacteristic(RX))
            tx = checkNotNull(service.getCharacteristic(TX))
            worker.removeCallbacks(timeout)
            setup?.advance(Stage.SIZE, SystemClock.elapsedRealtime())
            if (mtu > 23 || !gatt.requestMtu(517)) subscribe()
            else worker.postDelayed(subscribeStep, 3000)
        }

        override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) =
            completed(Stage.SUBSCRIBE, status) {
                check(descriptor.uuid == CCC)
                activate()
            }

        override fun onCharacteristicWrite(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            worker.post { sent(status) }
        }

        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            onCharacteristicChanged(gatt, characteristic, characteristic.value ?: return)
        }

        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray) {
            val copy = value.copyOf()
            post { if (characteristic.uuid == TX) receive(copy) }
        }
    }
}
