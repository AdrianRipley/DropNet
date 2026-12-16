// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("DEPRECATION", "MissingPermission")
package org.dropnet.demo

import android.bluetooth.*
import android.bluetooth.le.*
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.os.SystemClock
import org.dropnet.core.*
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.ArrayDeque
import java.util.UUID

/**
 * GATT experiment. Runs while MainActivity is visible, or under the opt-in
 * [ParticipationService]. Scanning is hardware-filtered on [SERVICE] and duty-cycled
 * by [ScanSchedule]. Link success is not an end-to-end receipt.
 */
class BleTransport(private val context: Context, private val store: NodeStore,
                   private val update: (String) -> Unit) {
    companion object {
        val SERVICE: UUID = UUID.fromString("73ead001-d151-4c5e-a2d8-a4bfe374a300")
        private val RX = UUID.fromString("73ead002-d151-4c5e-a2d8-a4bfe374a300")
        private val TX = UUID.fromString("73ead003-d151-4c5e-a2d8-a4bfe374a300")
        private val CCC = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
        /** v2 capability/selection characteristic; absent on v0.4.0-demo servers. */
        private val CAPS = UUID.fromString("73ead004-d151-4c5e-a2d8-a4bfe374a300")
        private const val HELLO = 1
        private const val SUMMARY = 2
        private const val DATA = 3
        private const val ACK = 4
        private const val DIGEST = 5 // v2 links only
        private const val DONE = 6 // v2 links only
    }
    private val handler = Handler(Looper.getMainLooper())
    private val manager = context.getSystemService(BluetoothManager::class.java)
    private val adapter get() = manager.adapter
    private val random = SecureRandom()
    private val links = mutableMapOf<String, Link>()
    /** Shared by all links, so a reconnect with a new address does not reset it. */
    private val relayRate = RelayRateLimit()
    /** Node-wide pre-decryption budget for sealed copies addressed to this node (per-link part in Link.budget). */
    private val openGate = SealedOpenGate()
    /** v3 (sealed) is advertised only when an identity is available; never offered on v1/v2 links. */
    private val versions = if (store.identity != null) WireVersion.WITH_SEALED else WireVersion.SUPPORTED
    private val cooldown = PeerCooldown()
    private var server: BluetoothGattServer? = null
    private var tx: BluetoothGattCharacteristic? = null
    var running = false
        private set
    private val schedule = ScanSchedule()
    private var scanGeneration = 0
    private val scanFilters = listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE)).build())

    private inner class Link(val device: BluetoothDevice, val outgoing: Boolean) {
        val key = device.address + if (outgoing) "/client" else "/server"
        var gatt: BluetoothGatt? = null
        var rx: BluetoothGattCharacteristic? = null
        var ready = false
        var peerId: UUID? = null
        var seq = 0
        var busy = false
        var operation = 0
        val queue = ArrayDeque<ByteArray>()
        val deferredFragments = ArrayDeque<ByteArray>()
        val assembler = Reassembler()
        val summaries = mutableListOf<(String) -> Boolean>()
        val budget = EncounterBudget()
        var wire = LinkWire(versions)
        val setup = ClientSetup(versions)
        val end = EncounterEnd()
        var inSync = false
        var highPriority = false
        var snapshot = emptyList<Message>()
        var sealedSnapshot = emptyList<SealedFrame>()
        val candidates = ArrayDeque<Any>() // Message (v1/v2 DATA) or SealedFrame (v3 links only)
        var offered = false
        var pending: Any? = null
        var transfer: BoundedTransfer? = null
        var wireBytes = 0L
        var receivedBytes = 0L
        var closed = false

        private var waitingForStore = false

        // Pause inbound processing across a transaction, keeping callback and link state
        // on the main looper. A disconnected link never resumes or emits a late ACK.
        private fun <T> withStore(work: () -> T, resume: (T) -> Unit) {
            check(!waitingForStore)
            waitingForStore = true
            Participation.submit(work, active = { !closed }) { result ->
                waitingForStore = false
                val value = result.getOrElse {
                    close("Archivio locale non disponibile; nessuna presa in carico confermata")
                    return@submit
                }
                try {
                    resume(value)
                    while (!closed && !waitingForStore && deferredFragments.isNotEmpty())
                        consume(deferredFragments.removeFirst())
                    maybeFinish()
                } catch (_: IllegalArgumentException) { close("Frame non valido") }
            }
        }

        fun activate() {
            if (ready || closed) return
            ready = true
            wire.lock() // No SELECT after subscription; v1 unless one was confirmed before.
            val includeSealed = wire.isV3
            withStore({ store.queued() to if (includeSealed) store.queuedSealed() else emptyList() }) {
                snapshot = it.first
                sealedSnapshot = it.second
                sendApp(byteArrayOf(HELLO.toByte()) + uuidBytes(store.nodeId))
            }
            handler.postDelayed({ if (!closed && peerId == null) close("HELLO non ricevuto") }, 8000)
            handler.postDelayed({ if (!closed) close("Limite incontro: 90 secondi") }, 90000)
        }

        fun enqueue(fragments: List<ByteArray>) {
            if (closed) return
            if (queue.size + fragments.size > 512 || wireBytes + queue.sumOf { it.size } + fragments.sumOf { it.size } > 65536) {
                close("Quota di trasmissione raggiunta")
                return
            }
            fragments.forEach { queue.add(it) }
            pump()
        }

        fun sendApp(bytes: ByteArray) {
            enqueue(wire.fragment(bytes, ++seq))
        }

        fun pump() {
            if (closed || busy || !ready || queue.isEmpty()) return
            val value = queue.first
            busy = true
            val currentOperation = ++operation
            val started = runCatching { if (outgoing) {
                rx?.let { characteristic ->
                    characteristic.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                    characteristic.value = value
                    gatt?.writeCharacteristic(characteristic) == true
                } ?: false
            } else {
                tx?.let { characteristic ->
                    characteristic.value = value
                    server?.notifyCharacteristicChanged(device, characteristic, false) == true
                } ?: false
            } }.getOrDefault(false)
            if (!started) close("Invio GATT non avviato")
            else handler.postDelayed({ if (busy && !closed && operation == currentOperation) close("Timeout operazione GATT") }, 10000)
        }

        fun sent(status: Int) {
            if (closed || !busy) return
            if (status != BluetoothGatt.GATT_SUCCESS) { close("Errore GATT $status"); return }
            wireBytes += queue.removeFirst().size
            busy = false
            pump()
            maybeFinish()
        }

        fun receive(fragment: ByteArray) {
            if (closed) return
            receivedBytes += fragment.size
            if (receivedBytes > 65536) { close("Quota di ricezione raggiunta"); return }
            if (!ready || waitingForStore) {
                val limit = if (ready) FragmentCodec.MAX_FRAGMENTS * 2 else 64
                if (deferredFragments.size >= limit) close("Troppi frammenti in attesa")
                else deferredFragments.add(fragment.copyOf())
                return
            }
            consume(fragment)
        }

        fun consume(fragment: ByteArray) {
            try {
                assembler.accept(key, fragment, SystemClock.elapsedRealtime())?.let { handle(it.bytes) }
            } catch (_: IllegalArgumentException) { close("Frame non valido") }
            catch (_: android.database.SQLException) { close("Archivio locale non disponibile; nessuna presa in carico confermata") }
        }

        fun handle(frame: ByteArray) {
            require(frame.isNotEmpty())
            val kind = frame[0].toInt() and 255
            val body = frame.copyOfRange(1, frame.size)
            if (kind == HELLO) {
                require(body.size == 16 && peerId == null)
                val id = readUuid(body)
                require(id != store.nodeId)
                peerId = id
                update("Nodo vicino: ${id.toString().take(8)}; scambio attivo")
                withStore({ store.inventory() }) { inventory ->
                    if (wire.isV2) {
                        sendApp(byteArrayOf(DIGEST.toByte()) + CompactCodecV2.encodeDigest(inventory, random.nextLong()))
                    } else sendSummaries(inventory)
                    // No summary is valid too: fallback must not wait indefinitely.
                    handler.postDelayed({ if (!closed) beginOffers() }, 2000)
                }
                return
            }
            require(peerId != null)
            when (kind) {
                DIGEST -> {
                    require(!inSync)
                    withStore({ store.inventory() }) { inventory ->
                        if (wire.digestMatches(body, inventory)) {
                            if (offered) return@withStore
                            inSync = true
                            update("Inventari identici: riepilogo saltato")
                            beginOffers()
                        } else sendSummaries(inventory)
                    }
                }
                DONE -> {
                    require(wire.isV2 && body.isEmpty())
                    end.markPeerDone()
                    maybeFinish()
                }
                SUMMARY -> {
                    if (summaries.size < 2) summaries.add(wire.decodeSummary(body))
                    // Allow the other bounded control copy to arrive before DATA.
                }
                DATA -> {
                    if (!budget.onData()) { close("Limite incontro: troppi messaggi"); return }
                    if (SealedFrame.isSealed(body)) { receiveSealed(wire.decodeSealed(body)); return }
                    val message = wire.decodeData(body)
                    require(message.hops > 0)
                    // Per-link and node-wide relay quotas; copies for this node are always admitted.
                    val canStore = budget.canStore
                    withStore({
                        // Node-wide quota belongs to the worker, even if the link closes mid-commit.
                        val clock = SystemClock.elapsedRealtime()
                        if (message.destination != store.nodeId && (!canStore || !relayRate.canStore(clock)))
                            NodeStore.Acceptance.REJECTED
                        else {
                            val result = try { store.accept(message) }
                                catch (_: android.database.SQLException) { NodeStore.Acceptance.REJECTED }
                            if (result == NodeStore.Acceptance.RELAY) relayRate.onStored(clock)
                            result
                        }
                    }) { result ->
                        if (result == NodeStore.Acceptance.RELAY) budget.onStored()
                        sendApp(byteArrayOf(ACK.toByte()) + uuidBytes(message.id) + byteArrayOf(result.wire.toByte()))
                        update(when (result) {
                            NodeStore.Acceptance.DELIVERED -> "Messaggio ricevuto da questo destinatario"
                            NodeStore.Acceptance.RELAY -> "Messaggio salvato per inoltro"
                            NodeStore.Acceptance.DUPLICATE -> "Copia già presente: nessuna nuova consegna"
                            else -> "Messaggio rifiutato: memoria o scadenza"
                        })
                    }
                }
                ACK -> {
                    require(body.size == 17)
                    val id = readUuid(body.copyOfRange(0, 16))
                    val status = body[16].toInt() and 255
                    require(status in 0..3)
                    val message = pending ?: return
                    if (id != idOf(message)) return
                    // Sealed recipients answer 1, never 2 (no recipient oracle for the previous hop).
                    require(status != 2 || (message is Message && peerId == message.destination))
                    val currentTransfer = transfer ?: return
                    if (status == 0) currentTransfer.reject()
                    else currentTransfer.acknowledge(SystemClock.elapsedRealtime())
                    if (status != 0 && !currentTransfer.succeeded) {
                        update("Conferma tardiva fuori dal limite; copia conservata")
                        pending = null; transfer = null
                        nextMessage()
                        return
                    }
                    update(when (status) {
                        1 -> "Preso in carico dal relay; consegna finale sconosciuta"
                        2 -> "Ricezione confermata dal destinatario direttamente collegato"
                        3 -> "Il vicino conserva già questa copia"
                        else -> "Il vicino ha rifiutato la copia; conservata qui"
                    })
                    pending = null; transfer = null
                    nextMessage()
                }
                else -> throw IllegalArgumentException("Unknown packet")
            }
        }

        /** Opaque relay under the same quotas; copies for our routing ID go through Sealed.open in the store. */
        fun receiveSealed(frame: SealedFrame) {
            require(frame.hops > 0)
            val mine = store.identity?.public?.routingId?.contentEquals(frame.dst) == true
            val allowed = if (mine) openGate.tryOpen(budget, SystemClock.elapsedRealtime()) else budget.canStore
            withStore({
                val clock = SystemClock.elapsedRealtime()
                if (!allowed || (!mine && !relayRate.canStore(clock))) NodeStore.Acceptance.REJECTED
                else {
                    val result = try { store.acceptSealed(frame) }
                        catch (_: android.database.SQLException) { NodeStore.Acceptance.REJECTED }
                    if (result == NodeStore.Acceptance.RELAY) relayRate.onStored(clock)
                    result
                }
            }) { result ->
                if (result == NodeStore.Acceptance.RELAY) budget.onStored()
                // DELIVERED is reported as 1 so the previous hop does not learn who the recipient is.
                val status = if (result == NodeStore.Acceptance.DELIVERED) NodeStore.Acceptance.RELAY else result
                sendApp(byteArrayOf(ACK.toByte()) + uuidBytes(frame.id) + byteArrayOf(status.wire.toByte()))
                update(when (result) {
                    NodeStore.Acceptance.DELIVERED -> "Messaggio cifrato ricevuto da un contatto verificato"
                    NodeStore.Acceptance.RELAY -> "Messaggio cifrato salvato per inoltro (contenuto illeggibile ai relay)"
                    NodeStore.Acceptance.DUPLICATE -> "Copia cifrata già presente"
                    else -> if (mine) "Messaggio cifrato scartato: mittente non verificato o non valido" else "Copia cifrata rifiutata: memoria o scadenza"
                })
            }
        }

        fun beginOffers() {
            if (offered || closed || peerId == null) return
            offered = true
            if (!inSync) {
                candidates.addAll(planOffers(snapshot, checkNotNull(peerId), summaries))
                // HELLO carries the legacy UUID, not the sealed routing identity.
                for (frame in sealedSnapshot) {
                    val key = frame.relayKey()
                    if (summaries.none { it(key) }) candidates.add(frame)
                }
            }
            // inSync: the peer's inventory digest equals ours, so it already holds every queued copy.
            if (summaries.isEmpty() && !inSync) update("Riepilogo assente: inoltro normale, senza bloccare i dati")
            nextMessage()
        }

        fun nextMessage() {
            if (closed || pending != null) return
            while (candidates.isNotEmpty()) {
                val message = candidates.removeFirst()
                val now = System.currentTimeMillis()
                // Sealed copies are only in the candidates of v3 links; encodeSealed re-checks it.
                val encoded = runCatching {
                    if (message is SealedFrame) wire.encodeSealed(message.forwarded(now))
                    else wire.encodeData((message as Message).forwarded(now))
                }.getOrNull() ?: continue
                pending = message
                val data = byteArrayOf(DATA.toByte()) + encoded
                seq++
                val pendingTransfer = BoundedTransfer(data, if (wire.isV2) seq and 0xFFFF else seq,
                    wire.valueBytes, 2, 15000, 45000, wire.fragmentVersion)
                transfer = pendingTransfer
                setPriority(true)
                enqueue(pendingTransfer.start(SystemClock.elapsedRealtime()))
                pollTransfer(pendingTransfer)
                return
            }
            setPriority(false)
            update("Incontro completato: copie locali conservate fino alla scadenza")
            if (wire.isV2 && end.markLocalDone()) sendApp(byteArrayOf(DONE.toByte()))
            maybeFinish()
        }

        fun sendSummaries(inventory: List<String>) {
            wire.planSummaries(inventory, random.nextLong(), 128).forEach {
                sendApp(byteArrayOf(SUMMARY.toByte()) + it)
            }
        }

        /** v2 only: both sides sent DONE and nothing is in flight, so release the radio now. */
        fun maybeFinish() {
            if (!closed && !waitingForStore && deferredFragments.isEmpty() && end.shouldClose(!busy && queue.isEmpty(), pending != null, assembler.activeTransfers == 0))
                close("Scambio concluso; connessione chiusa")
        }

        /** Client-side only; Android exposes no connection-priority API to a GATT server. */
        fun setPriority(high: Boolean) {
            if (!outgoing || highPriority == high) return
            highPriority = high
            runCatching { gatt?.requestConnectionPriority(if (high) BluetoothGatt.CONNECTION_PRIORITY_HIGH
                else BluetoothGatt.CONNECTION_PRIORITY_BALANCED) }
        }

        fun pollTransfer(expected: BoundedTransfer) {
            handler.postDelayed({
                if (closed || transfer !== expected) return@postDelayed
                val idle = !busy && queue.isEmpty()
                val retry = expected.poll(SystemClock.elapsedRealtime(), allowRetry = idle)
                if (expected.finished && !idle) {
                    // Stop queued fragments as well as the ACK wait at the lifetime limit.
                    close("Limite trasferimento raggiunto; copia conservata")
                    return@postDelayed
                }
                if (idle) enqueue(retry)
                if (expected.finished) {
                    update("Nessuna conferma: copia conservata per un prossimo incontro")
                    transfer = null; pending = null
                    nextMessage()
                } else pollTransfer(expected)
            }, 500)
        }

        fun close(reason: String) {
            if (closed) return
            closed = true
            transfer?.reject(); assembler.clearPeer(key); queue.clear(); deferredFragments.clear()
            links.remove(key)
            scheduleScan()
            if (running) {
                val duration = 10000L + random.nextInt(3000)
                cooldown.record(device.address, SystemClock.elapsedRealtime(), duration)
                handler.postDelayed({ cooldown.expire(SystemClock.elapsedRealtime()) }, duration)
            }
            if (outgoing) {
                runCatching { gatt?.disconnect() }
                runCatching { gatt?.close() }
            } else runCatching { server?.cancelConnection(device) }
            update(reason)
        }
    }

    private val advertiseCallback = object : AdvertiseCallback() {
        override fun onStartSuccess(settingsInEffect: AdvertiseSettings) { handler.post { update("Visibile ai nodi DropNet; scansione attiva") } }
        override fun onStartFailure(errorCode: Int) { handler.post { update("Advertising non disponibile ($errorCode); sola scansione") } }
    }
    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            handler.post {
                if (running) schedule.peerSeen(SystemClock.elapsedRealtime())
                if (!running || links.isNotEmpty() || cooldown.contains(result.device.address, SystemClock.elapsedRealtime())) return@post
                val link = Link(result.device, true)
                links[link.key] = link
                scheduleScan()
                link.gatt = result.device.connectGatt(context, false, clientCallback, BluetoothDevice.TRANSPORT_LE)
                handler.postDelayed({ if (!link.ready && !link.closed) link.close("Timeout connessione") }, 15000)
            }
        }
        override fun onScanFailed(errorCode: Int) { handler.post {
            schedule.startFailed(SystemClock.elapsedRealtime())
            update("Scansione non disponibile ($errorCode); nuovo tentativo dopo la pausa")
            scheduleScan()
        } }
    }

    private fun client(gatt: BluetoothGatt) = links[gatt.device.address + "/client"]?.takeIf { it.gatt === gatt }
    private val clientCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) { handler.post {
            val link = client(gatt) ?: return@post
            if (status != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED) link.close("Connessione terminata; dati conservati")
            else if (newState == BluetoothProfile.STATE_CONNECTED) step(link, link.setup.connected())
        } }
        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) { handler.post {
            val link = client(gatt) ?: return@post
            step(link, link.setup.mtuDone(if (status == BluetoothGatt.GATT_SUCCESS) mtu else null))
        } }
        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            val value = characteristic.value?.copyOf()
            handler.post { capsRead(gatt, characteristic, status, value) }
        }
        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
            val copy = value.copyOf(); handler.post { capsRead(gatt, characteristic, status, copy) }
        }
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) { handler.post {
            val link = client(gatt) ?: return@post
            val service = gatt.getService(SERVICE)
            link.rx = service?.getCharacteristic(RX)
            val notify = service?.getCharacteristic(TX)
            if (status != BluetoothGatt.GATT_SUCCESS || link.rx == null || notify?.getDescriptor(CCC) == null) {
                link.close("Servizio DropNet incompatibile"); return@post
            }
            step(link, link.setup.discovered(true, service.getCharacteristic(CAPS) != null))
        } }
        override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) { handler.post {
            client(gatt)?.let { link ->
                link.setup.subscribed(status == BluetoothGatt.GATT_SUCCESS)
                if (status == BluetoothGatt.GATT_SUCCESS) { link.wire = link.setup.wire; link.activate() }
                else link.close("Sottoscrizione fallita")
            }
        } }
        override fun onCharacteristicWrite(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) { handler.post {
            val link = client(gatt) ?: return@post
            if (characteristic.uuid == CAPS) step(link, link.setup.selectWritten(status == BluetoothGatt.GATT_SUCCESS))
            else link.sent(status)
        } }
        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            val value = characteristic.value?.copyOf() ?: return
            handler.post { if (characteristic.uuid == TX) client(gatt)?.receive(value) }
        }
        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray) {
            val copy = value.copyOf(); handler.post { if (characteristic.uuid == TX) client(gatt)?.receive(copy) }
        }
    }

    private fun capsRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int, value: ByteArray?) {
        val link = client(gatt) ?: return
        if (characteristic.uuid == CAPS) step(link, link.setup.capsRead(status == BluetoothGatt.GATT_SUCCESS, value))
    }

    /** Performs the GATT operation chosen by the pure [ClientSetup] state machine. */
    private fun step(link: Link, next: ClientSetup.Step) {
        if (link.closed) return
        val gatt = link.gatt ?: return
        val caps = { gatt.getService(SERVICE)?.getCharacteristic(CAPS) }
        when (next) {
            ClientSetup.Step.RequestMtu -> {
                if (runCatching { gatt.requestMtu(517) }.getOrDefault(false)) {
                    // Some stacks never call back; continue with the default MTU.
                    handler.postDelayed({ step(link, link.setup.mtuDone(null)) }, 3000)
                } else step(link, link.setup.mtuDone(null))
            }
            ClientSetup.Step.Discover -> if (!gatt.discoverServices()) link.close("Ricerca servizio fallita")
            ClientSetup.Step.ReadCaps -> if (caps()?.let { gatt.readCharacteristic(it) } != true) step(link, link.setup.capsRead(false, null))
            is ClientSetup.Step.WriteSelect -> {
                val ok = caps()?.let { c ->
                    c.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                    c.value = next.value
                    gatt.writeCharacteristic(c)
                } == true
                if (!ok) step(link, link.setup.selectWritten(false))
            }
            ClientSetup.Step.Subscribe -> {
                val notify = gatt.getService(SERVICE)?.getCharacteristic(TX)
                val descriptor = notify?.getDescriptor(CCC)
                if (notify == null || descriptor == null || !gatt.setCharacteristicNotification(notify, true)) {
                    link.close("Notifiche non attivabili"); return
                }
                descriptor.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                if (!gatt.writeDescriptor(descriptor)) link.close("Sottoscrizione non avviata")
            }
            is ClientSetup.Step.Fail -> link.close("Negoziazione fallita: ${next.reason}")
            ClientSetup.Step.None -> Unit
        }
    }

    private val serverCallback = object : BluetoothGattServerCallback() {
        override fun onConnectionStateChange(device: BluetoothDevice, status: Int, newState: Int) { handler.post {
            val key = device.address + "/server"
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                if (!running || links.isNotEmpty()) server?.cancelConnection(device)
                else {
                    val link = Link(device, false); links[key] = link
                    scheduleScan()
                    handler.postDelayed({ if (!link.ready && !link.closed) link.close("Timeout sottoscrizione") }, 15000)
                }
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) links[key]?.close("Vicino disconnesso; dati conservati")
        } }
        override fun onServiceAdded(status: Int, service: BluetoothGattService) { handler.post {
            if (!running) return@post
            if (status != BluetoothGatt.GATT_SUCCESS) { update("Servizio GATT non disponibile"); return@post }
            val advertiser = adapter.bluetoothLeAdvertiser
            if (advertiser == null) { update("Advertising non supportato: questo nodo può solo cercare vicini"); return@post }
            advertiser.startAdvertising(
                AdvertiseSettings.Builder().setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
                    .setConnectable(true).setTimeout(0).build(),
                AdvertiseData.Builder().addServiceUuid(ParcelUuid(SERVICE)).setIncludeDeviceName(false).build(), advertiseCallback)
        } }
        override fun onDescriptorWriteRequest(device: BluetoothDevice, requestId: Int, descriptor: BluetoothGattDescriptor,
            preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) { handler.post {
            val valid = descriptor.uuid == CCC && !preparedWrite && offset == 0 && value.contentEquals(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
            if (responseNeeded) server?.sendResponse(device, requestId, if (valid) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED, 0, null)
            if (valid) links[device.address + "/server"]?.activate()
        } }
        override fun onCharacteristicWriteRequest(device: BluetoothDevice, requestId: Int, characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) { handler.post {
            val link = links[device.address + "/server"]
            val valid = if (characteristic.uuid == CAPS) {
                // SELECT is accepted once, before subscription; later attempts are rejected.
                link != null && !link.ready && !link.wire.locked && !preparedWrite && offset == 0 &&
                    runCatching { link.wire.selectVersion(GattCaps.decodeSelect(value, versions)) }.isSuccess
            } else {
                // v1 links: 13..20 bytes; negotiated v2 links: 6..min(MTU-3, 512).
                val ok = characteristic.uuid == RX && !preparedWrite && offset == 0 &&
                    (link?.wire ?: LinkWire()).acceptsWrite(value.size)
                if (ok) link?.receive(value.copyOf())
                ok
            }
            if (responseNeeded) server?.sendResponse(device, requestId, if (valid) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_INVALID_ATTRIBUTE_LENGTH, 0, null)
        } }
        override fun onMtuChanged(device: BluetoothDevice, mtu: Int) { handler.post {
            links[device.address + "/server"]?.wire?.mtuChanged(mtu)
        } }
        override fun onCharacteristicReadRequest(device: BluetoothDevice, requestId: Int, offset: Int,
            characteristic: BluetoothGattCharacteristic) { handler.post {
            val caps = GattCaps.encodeCaps(versions)
            if (characteristic.uuid == CAPS && offset in 0..caps.size)
                server?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, caps.copyOfRange(offset, caps.size))
            else server?.sendResponse(device, requestId, BluetoothGatt.GATT_READ_NOT_PERMITTED, 0, null)
        } }
        override fun onNotificationSent(device: BluetoothDevice, status: Int) { handler.post { links[device.address + "/server"]?.sent(status) } }
    }

    fun start() {
        if (running) return
        if (adapter == null || !adapter.isEnabled) { update("Attiva Bluetooth nelle impostazioni del dispositivo"); return }
        running = true
        try {
            server = manager.openGattServer(context, serverCallback)
            val service = BluetoothGattService(SERVICE, BluetoothGattService.SERVICE_TYPE_PRIMARY)
            service.addCharacteristic(BluetoothGattCharacteristic(RX, BluetoothGattCharacteristic.PROPERTY_WRITE, BluetoothGattCharacteristic.PERMISSION_WRITE))
            tx = BluetoothGattCharacteristic(TX, BluetoothGattCharacteristic.PROPERTY_NOTIFY, BluetoothGattCharacteristic.PERMISSION_READ).apply {
                addDescriptor(BluetoothGattDescriptor(CCC, BluetoothGattDescriptor.PERMISSION_WRITE or BluetoothGattDescriptor.PERMISSION_READ))
            }
            service.addCharacteristic(tx)
            service.addCharacteristic(BluetoothGattCharacteristic(CAPS,
                BluetoothGattCharacteristic.PROPERTY_READ or BluetoothGattCharacteristic.PROPERTY_WRITE,
                BluetoothGattCharacteristic.PERMISSION_READ or BluetoothGattCharacteristic.PERMISSION_WRITE))
            if (server?.addService(service) != true) update("GATT server non disponibile; tentativo di sola scansione")
            schedule.reset()
            scheduleScan()
            update("Partecipazione attiva; scansione filtrata a cicli")
        } catch (failure: RuntimeException) { stop(); update("Bluetooth non disponibile: ${failure.javaClass.simpleName}") }
    }

    fun stop() {
        val wasRunning = running
        running = false
        cooldown.clear()
        scanGeneration++
        links.values.toList().forEach { it.close("Partecipazione sospesa") }
        if (schedule.scanning) runCatching { adapter?.bluetoothLeScanner?.stopScan(scanCallback) }
        schedule.reset()
        runCatching { adapter?.bluetoothLeAdvertiser?.stopAdvertising(advertiseCallback) }
        runCatching { server?.close() }
        server = null; tx = null
        if (wasRunning) update("In pausa; messaggi conservati localmente")
    }

    /** Runs one duty-cycle step now and arms the next one; older pending steps become no-ops. */
    private fun scheduleScan() {
        if (!running) return
        val generation = ++scanGeneration
        val now = SystemClock.elapsedRealtime()
        val decision = schedule.tick(now, links.isNotEmpty())
        val scanner = adapter?.bluetoothLeScanner
        when (val action = decision.action) {
            is ScanAction.Start -> {
                val mode = if (action.mode == ScanMode.BALANCED) ScanSettings.SCAN_MODE_BALANCED else ScanSettings.SCAN_MODE_LOW_POWER
                val started = scanner != null && runCatching {
                    scanner.startScan(scanFilters, ScanSettings.Builder().setScanMode(mode).build(), scanCallback)
                }.isSuccess
                if (!started) schedule.startFailed(now)
            }
            ScanAction.Stop -> runCatching { scanner?.stopScan(scanCallback) }
            ScanAction.None -> Unit
        }
        handler.postDelayed({ if (generation == scanGeneration) scheduleScan() },
            (decision.nextCheckAt - now).coerceAtLeast(1))
    }

    private fun idOf(item: Any): UUID = if (item is SealedFrame) item.id else (item as Message).id
    private fun uuidBytes(id: UUID) = ByteBuffer.allocate(16).putLong(id.mostSignificantBits).putLong(id.leastSignificantBits).array()
    private fun readUuid(bytes: ByteArray): UUID { val buffer = ByteBuffer.wrap(bytes); return UUID(buffer.long, buffer.long) }
}
