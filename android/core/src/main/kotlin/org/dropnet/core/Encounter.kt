// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.Arrays

internal const val MAX_LISTED = 100_000
internal const val MAX_RECEIPTS = 256
internal const val MAX_ROOM = 256
internal const val WINDOW = 4
internal const val REFUSALS = 4

/** One id the node knows: [tag] is RECEIPT if it holds the receipt, ENVELOPE otherwise. */
internal class Entry(val id: Id, val tag: Int, val expires: Long)

/** What an encounter asks the node about what is carried. */
internal interface Carrier {
    /** Every id the node knows; the live ones count. */
    fun inventory(): List<Entry>

    /** The envelope if it is still alive, carried and not closed. */
    fun envelope(id: Id): Envelope?
    fun receipt(id: Id): Receipt?

    /** At most [count] of these ids, in the order in which to offer them. */
    fun choose(ids: List<Id>, count: Int): List<Id>

    /** REFUSED, STORED (durably) or KNOWN. */
    fun admit(envelope: Envelope): Int

    /** Try to open it; called after the answer has been queued. */
    fun consider(envelope: Envelope)

    /** Take over the valid receipts of one frame; one that is not live or above a limit is ignored. */
    fun learn(receipts: List<Receipt>)

    /** A neighbour stored an envelope offered by this node. */
    fun taken(id: Id)
}

/** Times are milliseconds. A LIST frame that leaves [listing] after the start is the last one; at most [listed] tokens. */
internal class Pace(val listed: Int = 10_240, val hello: Long = 8_000, val silence: Long = 20_000, val total: Long = 90_000,
                    val linger: Long = 5_000, val listing: Long = 30_000)

/** [inventory] is by increasing id. */
internal fun inventoryDigest(nonce: ByteArray, inventory: List<Entry>): ByteArray {
    val hash = MessageDigest.getInstance("SHA-256")
    hash.update(INVENTORY_LABEL)
    hash.update(nonce)
    for (entry in inventory) {
        hash.update(entry.tag.toByte())
        hash.update(entry.id.bytes)
    }
    return hash.digest().copyOf(8)
}

internal fun linkSalt(initiatorNonce: ByteArray, responderNonce: ByteArray): ByteArray =
    sha256(LINK_LABEL, initiatorNonce, responderNonce).copyOf(16)

private val INVENTORY_LABEL = ascii("DropNet/inv/4")
private val LINK_LABEL = ascii("DropNet/link/4")

/**
 * One encounter with one neighbour as a pure state machine (protocol/SPEC.md, sections 6 to 8), written after
 * node/dropnet_node/encounter.py. It knows nothing about radios, threads or storage: a link feeds it frames and sends
 * what [poll] gives, asking for the next frame only when the previous one has left: a LIST frame is made at that moment,
 * so a slow link gets a shorter list.
 */
internal class Encounter(private val node: Carrier, val initiator: Boolean, hour: Long, private val room: Int, nonce: ByteArray,
                         private val pace: Pace = Pace()) {
    private class Known(val token: Long, val tag: Int, val id: Id)

    val outbox = ArrayDeque<ByteArray>()

    /** True while [poll] has a frame to give. */
    val ready: Boolean get() = outbox.isNotEmpty() || waiting == LISTING && closed == null

    /** Reason once the link must be closed; "done" after a complete encounter. */
    var closed: String? = null
        private set
    var peer: Frame.Hello? = null
        private set

    /** DATA frames so far, to give back the rest of the room. */
    var received = 0
        private set

    /** Both sides said DONE; the responder waits for the initiator to close the link. */
    val complete: Boolean get() = completed != null

    private val inventory = node.inventory().filter { isLive(it.expires, hour) }.sortedBy { it.id }
    private val hello = Frame.Hello(nonce, hour, 32 - Integer.numberOfLeadingZeros(inventory.size), room, inventoryDigest(nonce, inventory))
    private var waiting: Class<*>? = Frame.Hello::class.java
    private var started: Long? = null
    private var active = 0L
    private var completed: Long? = null
    private var salt = ByteArray(0)
    private val hash = MessageDigest.getInstance("SHA-256")
    private var entries = emptyList<Known>()
    private var b = 0
    private var differs = BooleanArray(0)
    private var listed = LongArray(0)
    private var toList = LongArray(0)
    private var listedOut = 0
    private val listedParts = ArrayList<LongArray>()
    private var listedCount = 0
    private val bitmapIn = ByteArrayOutputStream()
    private var receiptsIn = 0
    private var refusals = 0
    // At most WINDOW encoded DATA frames, keyed by their actual buffer in outbox.
    private val queued = HashMap<ByteArray, Id>()
    private val unanswered = HashSet<Id>()
    private val receipts = ArrayDeque<Id>()
    private val offers = ArrayDeque<Id>()
    private var doneSent = false
    private var doneReceived = false

    // Events

    fun start(now: Long) {
        started = now
        active = now
        if (initiator) send(hello)
    }

    fun receive(raw: ByteArray, now: Long) {
        if (closed != null) return
        active = now
        try {
            val frame = Frame.decode(raw)
            require(waiting?.equals(frame.javaClass) ?: (frame is Frame.Data || frame is Frame.Ack || frame is Frame.Receipts ||
                frame is Frame.Done)) { "unexpected frame" }
            when (frame) {
                is Frame.Hello -> onHello(frame)
                is Frame.Sketch -> onSketch(frame)
                is Frame.Diff -> onDiff(frame)
                is Frame.Listed -> onList(frame)
                is Frame.Missing -> onMissing(frame)
                is Frame.Data -> onData(frame)
                is Frame.Ack -> onAck(frame)
                is Frame.Receipts -> onReceipts(frame)
                is Frame.Done -> onDone()
            }
            pump(now)
        } catch (e: IllegalArgumentException) {
            abandon("error: ${e.message}")
        }
    }

    /** The next frame to send, or null. When [closed] is set, close the link after sending what is left. */
    fun poll(now: Long): ByteArray? {
        if (!ready) return null
        if (outbox.isEmpty()) list(now)
        active = now
        val frame = outbox.removeFirst()
        queued.remove(frame)?.let { unanswered += it }
        return frame
    }

    /** The envelope that [poll] has just given does not leave after all: it is not a refusal, and another may go. */
    fun withdraw(id: Id, now: Long) {
        if (unanswered.remove(id)) pump(now)
    }

    fun tick(now: Long) {
        val start = started
        if (closed != null || start == null) return
        val done = completed
        if (done != null) {
            if (now - done >= pace.linger) closed = "done"
        } else if (now - start >= pace.total) abandon("time over")
        else if (peer == null && now - start >= pace.hello || now - active >= pace.silence) abandon("silence")
    }

    fun abandon(reason: String) {
        closed = reason
        queued.clear()
        outbox.clear()
    }

    // Comparing inventories

    private fun token(tag: Int, id: Id): Long {
        hash.update(salt)
        hash.update(tag.toByte())
        return hash.digest(id.bytes).number(0, 4)
    }

    private fun place(token: Long) = (token ushr 32 - b).toInt()

    private fun sketch(): LongArray {
        val values = LongArray(1 shl b)
        for (entry in entries) values[place(entry.token)] = values[place(entry.token)] xor entry.token
        return values
    }

    private fun onHello(frame: Frame.Hello) {
        peer = frame
        if (!initiator) send(hello)
        if (inventoryDigest(frame.nonce, inventory).contentEquals(frame.digest)) {
            waiting = null
            return
        }
        salt = if (initiator) linkSalt(hello.nonce, frame.nonce) else linkSalt(frame.nonce, hello.nonce)
        val after = maxOf(hello.hour, frame.hour)
        val until = minOf(hello.hour, frame.hour) + MAX_AHEAD_HOURS
        entries = inventory.filter { after < it.expires && it.expires <= until }.map { Known(token(it.tag, it.id), it.tag, it.id) }
            .sortedWith(compareBy<Known>({ it.token }, { it.tag }, { it.id }))
        // The side with the smaller size lists; the initiator if they are equal.
        if (if (hello.size == frame.size) initiator else hello.size < frame.size) {
            b = (0..7).first { it == 7 || entries.size <= 16 shl it }
            send(Frame.Sketch(sketch()))
            waiting = Frame.Diff::class.java
        } else waiting = Frame.Sketch::class.java
    }

    private fun onSketch(frame: Frame.Sketch) {
        b = 31 - Integer.numberOfLeadingZeros(frame.values.size)
        val own = sketch()
        differs = BooleanArray(own.size) { own[it] != frame.values[it] }
        send(Frame.Diff(bitmap(differs)))
        waiting = Frame.Listed::class.java
    }

    private fun onDiff(frame: Frame.Diff) {
        differs = bits(frame.bits, 1 shl b)
        toList = entries.filter { differs[place(it.token)] }.map { it.token }.distinct().toLongArray()
        waiting = LISTING
    }

    /** The next frame of the list, made only when it can leave. */
    private fun list(now: Long) {
        val late = now - (started ?: now) >= pace.listing
        val stop = minOf(listedOut + TOKENS_PER_LIST, toList.size, pace.listed)
        val end = if (stop == toList.size) END else if (late || stop == pace.listed) CUT else GO_ON
        send(Frame.Listed(end, toList.copyOfRange(listedOut, stop)))
        listedOut = stop
        if (end == GO_ON) return
        listed = toList.copyOf(stop)
        waiting = Frame.Missing::class.java
    }

    private fun onList(frame: Frame.Listed) {
        val last = listedParts.lastOrNull()?.last()
        require((last == null || frame.tokens.isNotEmpty() && frame.tokens[0] > last) &&
            listedCount + frame.tokens.size <= MAX_LISTED) { "LIST" }
        if (frame.tokens.isNotEmpty()) listedParts += frame.tokens
        listedCount += frame.tokens.size
        if (frame.end == GO_ON) return
        listed = LongArray(listedCount)
        var at = 0
        for (part in listedParts) { part.copyInto(listed, at); at += part.size }
        val limit = if (frame.end == CUT) listed.last() else 0xFFFFFFFFL
        val known = ArrayList<Long>(entries.size)
        val wanted = ArrayList<Id>()
        for (entry in entries) {
            known += entry.token
            if (entry.tag == RECEIPT) known += token(ENVELOPE, entry.id)
            if (has(listed, entry.token) || entry.token > limit || !differs[place(entry.token)]) continue
            if (entry.tag == RECEIPT) receipts += entry.id
            // If the lister holds the receipt it sends it, because it has just been marked missing.
            else if (!has(listed, token(RECEIPT, entry.id))) wanted += entry.id
        }
        val sorted = known.toLongArray().also { it.sort() }
        val missing = bitmap(BooleanArray(listed.size) { !has(sorted, listed[it]) })
        at = 0
        do {
            val next = minOf(at + BITMAP_BYTES, missing.size)
            send(Frame.Missing(if (next == missing.size) END else GO_ON, missing.copyOfRange(at, next)))
            at = next
        } while (at < missing.size)
        transfer(wanted)
    }

    private fun onMissing(frame: Frame.Missing) {
        bitmapIn.write(frame.bits)
        val needed = (listed.size + 7) / 8
        require(!(listed.isNotEmpty() && frame.bits.isEmpty()) && bitmapIn.size() <= needed) { "MISSING" }
        require(frame.end != GO_ON || bitmapIn.size() < needed) { "MISSING" }
        if (frame.end == GO_ON) return
        val flags = bits(bitmapIn.toByteArray(), listed.size)
        val wanted = entries.filter { entry -> Arrays.binarySearch(listed, entry.token).let { it >= 0 && flags[it] } }
        wanted.filter { it.tag == RECEIPT }.mapTo(receipts) { it.id }
        transfer(wanted.filter { it.tag == ENVELOPE }.map { it.id })
    }

    private fun has(sorted: LongArray, token: Long) = Arrays.binarySearch(sorted, token) >= 0

    // Transfer

    private fun transfer(wanted: List<Id>) {
        offers += node.choose(wanted, minOf(peer!!.room, MAX_ROOM))
        waiting = null
    }

    private fun onData(frame: Frame.Data) {
        received++
        require(!doneReceived && received <= room) { "DATA" }
        send(Frame.Ack(frame.envelope.id, node.admit(frame.envelope)))
        node.consider(frame.envelope)
    }

    private fun onAck(frame: Frame.Ack) {
        require(unanswered.remove(frame.id)) { "ACK" }
        refusals = if (frame.status == REFUSED) refusals + 1 else 0
        // The current window is already offered (the "no space" vector). Never refill it after four refusals.
        if (refusals >= REFUSALS) offers.clear()
        if (frame.status == STORED) node.taken(frame.id)
    }

    private fun onReceipts(frame: Frame.Receipts) {
        receiptsIn += frame.receipts.size
        require(!doneReceived && receiptsIn <= MAX_RECEIPTS) { "RECEIPTS" }
        node.learn(frame.receipts)
    }

    private fun onDone() {
        require(!doneReceived) { "DONE" }
        doneReceived = true
    }

    private fun pump(now: Long) {
        if (waiting != null) return
        if (receipts.isNotEmpty()) {
            // Read one by one, and only as many as may leave.
            val held = receipts.asSequence().mapNotNull(node::receipt).take(MAX_RECEIPTS).toList()
            receipts.clear()
            held.chunked(RECEIPTS_PER_FRAME).forEach { send(Frame.Receipts(it)) }
        }
        while (offers.isNotEmpty() && queued.size + unanswered.size < WINDOW) {
            // Checked again before sending: it may have expired or been closed meanwhile.
            val envelope = node.envelope(offers.removeFirst()) ?: continue
            val frame = Frame.Data(envelope).encode()
            queued[frame] = envelope.id
            outbox.addLast(frame)
        }
        if (!doneSent && offers.isEmpty() && queued.isEmpty() && unanswered.isEmpty()) {
            send(Frame.Done)
            doneSent = true
        }
        if (doneSent && doneReceived && completed == null) {
            completed = now
            if (initiator) closed = "done"
        }
    }

    private fun send(frame: Frame) {
        outbox.addLast(frame.encode())
    }

    private companion object {
        /** The lister has frames of the list still to make: no frame of the neighbour is expected. */
        val LISTING: Class<*> = Encounter::class.java
    }
}
