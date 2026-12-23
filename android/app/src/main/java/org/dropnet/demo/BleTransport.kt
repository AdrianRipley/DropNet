// SPDX-License-Identifier: GPL-3.0-or-later
@file:Suppress("DEPRECATION", "MissingPermission")
package org.dropnet.demo

import android.bluetooth.*
import android.bluetooth.le.*
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ApplicationInfo
import android.location.LocationManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.os.SystemClock
import android.provider.Settings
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
                   /** A sealed message for this node was saved; main thread. */
                   private val delivered: () -> Unit,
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
        private const val READY = 7 // v3 links only: all summaries sent, offers may start
        /** One outgoing link at most; the others are neighbours that connected here. */
        private const val MAX_LINKS = 3
        /** A neighbour that has just connected is about to start: do not connect elsewhere meanwhile. */
        private const val INCOMING_GRACE_MILLIS = 2000L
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
    /**
     * v3 (sealed) is advertised only with a loaded identity, never offered on v1/v2 links. Without its keys a node
     * could not tell the copies addressed to it, would carry them as a relay and never deliver them.
     */
    private val versions = if (store.identity != null) WireVersion.WITH_SEALED else WireVersion.SUPPORTED
    private val pauses = ReconnectPause()
    /** Random label per neighbour address, only for fair shares: the address itself is never stored. */
    private val labels = object : LinkedHashMap<String, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String>) = size > 256
    }
    /**
     * Devices connected to this phone that asked nothing of DropNet yet, with their MTU. Android reports here
     * every connection, also those of other apps (watches, headsets): they are never closed from here.
     */
    private val waiting = object : LinkedHashMap<String, Int>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Int>) = size > 32
    }
    private var lastIncoming = -INCOMING_GRACE_MILLIS
    /** Plaintext addressed to this node is a test feature: only test builds show their permanent ID to v1/v2 peers. */
    private val plainInbox = (context.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
    private var server: BluetoothGattServer? = null
    private var tx: BluetoothGattCharacteristic? = null
    /** Participation wanted by the user; it survives Bluetooth being switched off. */
    var running = false
        private set
    /** GATT server and scan are up. */
    private var radio = false
    val radioOff: Boolean get() = running && !radio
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
        var snapshot = emptyList<NodeStore.Offer>()
        var offers: OfferQueue<NodeStore.Offer>? = null
        var pending: NodeStore.Offer? = null
        var digestSeen = false
        var peerReady = false
        /** A new copy went either way; otherwise the next encounter can wait longer. */
        var moved = false
        var finishedOffers = false
        var sentId: UUID = store.nodeId
        val label = labels.getOrPut(device.address) { java.lang.Long.toHexString(random.nextLong()) }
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
            // A new random ID on every link, so that HELLO cannot be used to follow a phone around.
            sentId = if (includeSealed || !plainInbox) UUID.randomUUID() else store.nodeId
            withStore({ store.offers(includeSealed) }) {
                snapshot = it
                sendApp(byteArrayOf(HELLO.toByte()) + uuidBytes(sentId))
                handler.postDelayed({ if (!closed && peerId == null) close("HELLO non ricevuto") }, 8000)
            }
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
                require(id != store.nodeId && id != sentId)
                peerId = id
                update("Vicino trovato; scambio attivo")
                val v3 = wire.isV3
                withStore({ store.inventory(includeSealed = v3) }) { inventory ->
                    if (wire.isV2) {
                        sendApp(byteArrayOf(DIGEST.toByte()) + CompactCodecV2.encodeDigest(inventory, random.nextLong()))
                    } else sendSummaries(inventory)
                    // v3 peers say READY; without it, or without a summary, offers must not wait indefinitely.
                    handler.postDelayed({ if (!closed) beginOffers() }, if (v3) 8000 else 2000)
                }
                return
            }
            require(peerId != null)
            when (kind) {
                DIGEST -> {
                    require(wire.isV2 && !digestSeen)
                    digestSeen = true
                    val v3 = wire.isV3
                    withStore({ store.inventory(includeSealed = v3) }) { inventory ->
                        val same = wire.digestMatches(body, inventory)
                        if (!same) sendSummaries(inventory)
                        if (v3) sendApp(byteArrayOf(READY.toByte()))
                        if (same && offers == null) {
                            inSync = true
                            update("Inventari identici: riepilogo saltato")
                            beginOffers()
                        }
                    }
                }
                READY -> {
                    require(wire.isV3 && body.isEmpty() && !peerReady)
                    peerReady = true
                    beginOffers()
                }
                DONE -> {
                    require(wire.isV2 && body.isEmpty())
                    end.markPeerDone()
                    maybeFinish()
                }
                SUMMARY -> {
                    // Released v2 peers send at most two; the offers wait for the others on v3.
                    if (summaries.size < wire.maxSummaries) summaries.add(wire.decodeSummary(body))
                }
                DATA -> {
                    if (!budget.onData()) { close("Limite incontro: troppi messaggi"); return }
                    if (SealedFrame.isSealed(body)) receiveSealed(wire.decodeSealed(body)) else receivePlain(wire.decodeData(body))
                }
                ACK -> {
                    require(body.size == 17)
                    val id = readUuid(body.copyOfRange(0, 16))
                    val status = body[16].toInt() and 255
                    require(status in 0..3)
                    val offer = pending ?: return
                    if (id != idOf(offer.item)) return
                    // "Delivered" is said only on v1/v2 links, and only about plaintext addressed to that peer.
                    require(status != 2 || (!wire.isV3 && (offer.item as? Message)?.destination == peerId))
                    val currentTransfer = transfer ?: return
                    if (status == 0) currentTransfer.reject()
                    else currentTransfer.acknowledge(SystemClock.elapsedRealtime())
                    offers?.answered(status != 0)
                    if (status == 1 || status == 2) {
                        moved = true
                        if (offer.own) Participation.submit({ store.ownHandedOver(offer.key) }) {}
                    }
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

        fun receivePlain(message: Message) {
            require(message.hops > 0)
            admit(message.id.toString(), message.id, message.destination == store.nodeId, sealed = false) { store.accept(message, via = label) }
        }

        /** Opaque relay under the same quotas; copies for our routing ID go through Sealed.open in the store. */
        fun receiveSealed(frame: SealedFrame) {
            require(frame.hops > 0)
            val mine = store.identity?.public?.routingId?.contentEquals(frame.dst) == true
            admit(frame.relayKey(), frame.id, mine, sealed = true) { store.acceptSealed(frame, via = label) }
        }

        /**
         * Known copies are answered first and use no budget, so repeats cannot keep new messages out.
         * The budgets belong to the database worker, even if the link closes mid-commit.
         */
        private fun admit(key: String, id: UUID, mine: Boolean, sealed: Boolean, accept: () -> NodeStore.Acceptance) {
            withStore({
                val clock = SystemClock.elapsedRealtime()
                when {
                    store.knows(key) -> NodeStore.Acceptance.DUPLICATE
                    mine && sealed && !openGate.tryOpen(budget, clock, label) -> NodeStore.Acceptance.LIMITED
                    !mine && (!budget.canStore || !relayRate.canStore(clock, label)) -> NodeStore.Acceptance.LIMITED
                    else -> {
                        val result = try { accept() } catch (_: android.database.SQLException) { NodeStore.Acceptance.REJECTED }
                        if (result == NodeStore.Acceptance.RELAY) { relayRate.onStored(clock, label); budget.onStored() }
                        // Told even if the link closes before the answer: the message is already saved.
                        if (sealed && result == NodeStore.Acceptance.DELIVERED) handler.post { delivered() }
                        if (mine && sealed && result == NodeStore.Acceptance.REJECTED && store.knows(key)) NodeStore.Acceptance.UNREADABLE
                        else result
                    }
                }
            }) { result ->
                if (result == NodeStore.Acceptance.RELAY || result == NodeStore.Acceptance.DELIVERED) moved = true
                // Unless HELLO named the recipient, it answers like a relay, whether or not the copy opened.
                val status = if (result == NodeStore.Acceptance.DELIVERED && sentId != store.nodeId) NodeStore.Acceptance.RELAY else result
                sendApp(byteArrayOf(ACK.toByte()) + uuidBytes(id) + byteArrayOf(status.wire.toByte()))
                update(when (result) {
                    NodeStore.Acceptance.DELIVERED -> if (sealed) "Messaggio cifrato ricevuto da un contatto verificato" else "Messaggio non cifrato ricevuto"
                    NodeStore.Acceptance.RELAY -> if (sealed) "Messaggio cifrato di altri preso in carico: qui non è leggibile" else "Messaggio di altri preso in carico"
                    NodeStore.Acceptance.DUPLICATE -> "Copia già conosciuta"
                    NodeStore.Acceptance.LIMITED -> "Limite di copie raggiunto: il vicino la conserva e riproverà"
                    NodeStore.Acceptance.UNREADABLE -> "Messaggio cifrato per te scartato: mittente non verificato o copia alterata"
                    NodeStore.Acceptance.REJECTED -> "Copia rifiutata: memoria piena o scadenza passata"
                })
            }
        }

        fun beginOffers() {
            if (offers != null || closed || peerId == null) return
            // inSync: the peer's inventory digest equals ours, so it already holds every queued copy.
            val order = if (inSync) emptyList() else orderOffers(snapshot, peerId.takeUnless { wire.isV3 }, summaries, random)
            offers = OfferQueue(order, { it.own })
            nextMessage()
        }

        private var preparing = false

        fun nextMessage() {
            val queue = offers ?: return
            if (closed || pending != null || preparing) return
            val offer = queue.next()
            if (offer == null) { finishOffers(queue); return }
            // The snapshot is as old as the encounter: ask the store again before each copy leaves.
            preparing = true
            Participation.submit({ store.stillOffered(offer) }, active = { !closed }) { result ->
                preparing = false
                if (!result.getOrDefault(false) || !send(offer)) nextMessage()
            }
        }

        /** False when this copy can no longer leave: expired or at its hop limit. */
        private fun send(offer: NodeStore.Offer): Boolean {
            val now = System.currentTimeMillis()
            // Sealed copies are only in the snapshot of v3 links; encodeSealed re-checks it.
            val encoded = runCatching {
                val item = offer.item
                if (item is SealedFrame) wire.encodeSealed(HopCover.outgoing(item, offer.own, offer.start, now, random))
                else wire.encodeData((item as Message).forwarded(now))
            }.getOrNull() ?: return false
            pending = offer
            val data = byteArrayOf(DATA.toByte()) + encoded
            seq++
            val pendingTransfer = BoundedTransfer(data, if (wire.isV2) seq and 0xFFFF else seq,
                wire.valueBytes, 2, 15000, 45000, wire.fragmentVersion)
            transfer = pendingTransfer
            setPriority(true)
            enqueue(pendingTransfer.start(SystemClock.elapsedRealtime()))
            pollTransfer(pendingTransfer)
            return true
        }

        private fun finishOffers(queue: OfferQueue<NodeStore.Offer>) {
            setPriority(false)
            if (!finishedOffers) {
                finishedOffers = true
                val left = queue.undelivered + queue.remaining
                update(if (left == 0) "Incontro completato: il vicino ha tutte le copie" else "Copie rimaste per un prossimo incontro: $left")
            }
            if (wire.isV2 && end.markLocalDone()) sendApp(byteArrayOf(DONE.toByte()))
            maybeFinish()
        }

        fun sendSummaries(inventory: List<String>) {
            wire.planSummaries(inventory, random.nextLong()).forEach {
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
                if (idle && retry.isNotEmpty()) { offers?.retried(); enqueue(retry) }
                if (expected.finished) {
                    offers?.answered(false)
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
            if (radio) pauses.record(device.address, SystemClock.elapsedRealtime(), store.revision, when {
                moved -> ReconnectPause.Outcome.MOVED
                finishedOffers -> ReconnectPause.Outcome.IDLE
                else -> ReconnectPause.Outcome.FAILED
            }, random.nextInt(3000).toLong())
            scheduleScan()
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
                val now = SystemClock.elapsedRealtime()
                if (!radio || pauses.blocked(result.device.address, now, store.revision)) return@post
                schedule.peerSeen(now)
                if (links.isNotEmpty() || now - lastIncoming < INCOMING_GRACE_MILLIS) return@post
                val link = Link(result.device, true)
                links[link.key] = link
                scheduleScan()
                link.gatt = runCatching {
                    result.device.connectGatt(context, false, clientCallback, BluetoothDevice.TRANSPORT_LE)
                }.getOrNull()
                if (link.gatt == null) { link.close("Connessione non avviata"); return@post }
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
            val address = device.address
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                // Two phones may connect to each other at once: then both links run over the same connection.
                if (!radio || "$address/server" in links) return@post
                if ("$address/client" !in links) lastIncoming = SystemClock.elapsedRealtime()
                waiting[address] = 23
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                waiting.remove(address)
                links["$address/server"]?.close("Vicino disconnesso; dati conservati")
            }
        } }
        override fun onServiceAdded(status: Int, service: BluetoothGattService) { handler.post {
            if (!radio) return@post
            if (status != BluetoothGatt.GATT_SUCCESS) { update("Servizio GATT non disponibile"); return@post }
            val advertiser = adapter?.bluetoothLeAdvertiser
            if (advertiser == null) { update("Advertising non supportato: questo nodo può solo cercare vicini"); return@post }
            advertiser.startAdvertising(
                AdvertiseSettings.Builder().setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
                    .setConnectable(true).setTimeout(0).build(),
                AdvertiseData.Builder().addServiceUuid(ParcelUuid(SERVICE)).setIncludeDeviceName(false).build(), advertiseCallback)
        } }
        override fun onDescriptorWriteRequest(device: BluetoothDevice, requestId: Int, descriptor: BluetoothGattDescriptor,
            preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) { handler.post {
            val link = if (descriptor.uuid == CCC && !preparedWrite && offset == 0 &&
                value.contentEquals(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)) serverLink(device) else null
            if (responseNeeded) server?.sendResponse(device, requestId, if (link != null) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_REQUEST_NOT_SUPPORTED, 0, null)
            link?.activate()
        } }
        override fun onCharacteristicWriteRequest(device: BluetoothDevice, requestId: Int, characteristic: BluetoothGattCharacteristic,
            preparedWrite: Boolean, responseNeeded: Boolean, offset: Int, value: ByteArray) { handler.post {
            // A write that no link will process must fail, or the neighbour would believe it arrived.
            val link = serverLink(device)
            val valid = if (characteristic.uuid == CAPS) {
                // SELECT is accepted once, before subscription; later attempts are rejected.
                link != null && !link.ready && !link.wire.locked && !preparedWrite && offset == 0 &&
                    runCatching { link.wire.selectVersion(GattCaps.decodeSelect(value, versions)) }.isSuccess
            } else {
                // v1 links: 13..20 bytes; negotiated v2 links: 6..min(MTU-3, 512).
                val ok = link != null && characteristic.uuid == RX && !preparedWrite && offset == 0 &&
                    link.wire.acceptsWrite(value.size)
                if (ok) link?.receive(value.copyOf())
                ok
            }
            if (responseNeeded) server?.sendResponse(device, requestId, if (valid) BluetoothGatt.GATT_SUCCESS else BluetoothGatt.GATT_INVALID_ATTRIBUTE_LENGTH, 0, null)
        } }
        override fun onMtuChanged(device: BluetoothDevice, mtu: Int) { handler.post {
            links[device.address + "/server"]?.wire?.mtuChanged(mtu)
            if (device.address in waiting) waiting[device.address] = mtu
        } }
        override fun onCharacteristicReadRequest(device: BluetoothDevice, requestId: Int, offset: Int,
            characteristic: BluetoothGattCharacteristic) { handler.post {
            val caps = GattCaps.encodeCaps(versions)
            if (characteristic.uuid == CAPS && offset in 0..caps.size && serverLink(device) != null)
                server?.sendResponse(device, requestId, BluetoothGatt.GATT_SUCCESS, offset, caps.copyOfRange(offset, caps.size))
            else server?.sendResponse(device, requestId, BluetoothGatt.GATT_READ_NOT_PERMITTED, 0, null)
        } }
        override fun onNotificationSent(device: BluetoothDevice, status: Int) { handler.post { links[device.address + "/server"]?.sent(status) } }
    }

    /** The incoming link starts with the first DropNet request, not with the bare connection. */
    private fun serverLink(device: BluetoothDevice): Link? {
        links[device.address + "/server"]?.let { return it }
        val mtu = waiting[device.address] ?: return null
        if (!radio || links.size >= MAX_LINKS) return null
        waiting.remove(device.address)
        val link = Link(device, false)
        link.wire.mtuChanged(mtu)
        links[link.key] = link
        scheduleScan()
        handler.postDelayed({ if (!link.ready && !link.closed) link.close("Timeout sottoscrizione") }, 15000)
        return link
    }

    /** System broadcast, delivered on the main thread. */
    private val bluetoothState = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, BluetoothAdapter.ERROR)) {
                // The GATT service needs a moment after the adapter reports ready.
                BluetoothAdapter.STATE_ON -> handler.postDelayed({ if (radioOff && adapter?.isEnabled == true) startRadio() }, 1000)
                BluetoothAdapter.STATE_TURNING_OFF, BluetoothAdapter.STATE_OFF -> if (running && radio) {
                    stopRadio("Bluetooth spento")
                    update("Bluetooth spento: l'inoltro riprende da solo quando lo riaccendi")
                }
            }
        }
    }

    fun start() {
        if (running) return
        if (adapter == null) { update("Questo dispositivo non ha il Bluetooth"); return }
        running = true
        context.registerReceiver(bluetoothState, IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED))
        if (adapter?.isEnabled == true) startRadio()
        else update("Bluetooth spento: l'inoltro parte da solo quando lo accendi")
    }

    private fun startRadio() {
        radio = true
        try {
            server = manager.openGattServer(context, serverCallback)
            if (server == null) {
                // The system service can lag behind the adapter, e.g. after a restart.
                stopRadio("Bluetooth non ancora pronto")
                update("Bluetooth non ancora pronto; nuovo tentativo tra poco")
                handler.postDelayed({ if (radioOff && adapter?.isEnabled == true) startRadio() }, 10000)
                return
            }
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
            update("Partecipazione attiva; ricerca di vicini a intervalli")
            if (!locationReady()) update("Attiva la posizione: fino ad Android 11 il sistema la richiede per trovare vicini Bluetooth. DropNet non la legge.")
        } catch (failure: RuntimeException) { stop(); update("Bluetooth non disponibile: ${failure.javaClass.simpleName}") }
    }

    /** Up to Android 11 scans return nothing, without an error, while Location is off. */
    private fun locationReady(): Boolean = when {
        Build.VERSION.SDK_INT >= 31 -> true
        Build.VERSION.SDK_INT >= 28 -> context.getSystemService(LocationManager::class.java)?.isLocationEnabled != false
        else -> Settings.Secure.getInt(context.contentResolver, Settings.Secure.LOCATION_MODE, 1) != 0
    }

    private fun stopRadio(reason: String) {
        radio = false
        scanGeneration++
        links.values.toList().forEach { it.close(reason) }
        waiting.clear()
        if (schedule.scanning) runCatching { adapter?.bluetoothLeScanner?.stopScan(scanCallback) }
        schedule.reset()
        runCatching { adapter?.bluetoothLeAdvertiser?.stopAdvertising(advertiseCallback) }
        runCatching { server?.close() }
        server = null; tx = null
    }

    fun stop() {
        val wasRunning = running
        running = false
        if (wasRunning) runCatching { context.unregisterReceiver(bluetoothState) }
        stopRadio("Partecipazione sospesa")
        pauses.clear()
        if (wasRunning) update("In pausa; messaggi conservati localmente")
    }

    /** Runs one duty-cycle step now and arms the next one; older pending steps become no-ops. */
    private fun scheduleScan() {
        if (!radio) return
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
