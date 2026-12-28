// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * One encounter of the node: the engine, the limits it uses and what it leaves behind. Envelopes that arrive are opened
 * only when nothing waits to be sent, so the answer to the neighbour never waits for the opening.
 */
internal class Link(private val node: Node, private val initiator: Boolean, private val via: String, kind: LinkKind) : Session, Carrier {
    private val hour = node.clock.hour()
    private val room = Limits.room(node.tries.left(node.clock.ticks(), via))
    private val encounter = Encounter(this, initiator, hour, room, ByteArray(8).also(node.random::nextBytes), paceOf(kind))
    private val arrived = ArrayDeque<Pair<Envelope, Boolean>>()
    private var status = KNOWN
    private var tried = 0
    private var added = false
    private var moved = false
    private var outcome: Session.Outcome? = null

    // The tries are promised to this link before HELLO; those not used go back in end().
    init { node.tries.reserve(via, room) }

    // Session

    override fun start() = guarded { encounter.start(node.clock.ticks()) }

    override fun received(frame: ByteArray) {
        guarded { encounter.receive(frame, node.clock.ticks()) }
        if (added) {
            added = false
            node.changed(Change.OFFER)
        }
    }

    override fun tick() = guarded { encounter.tick(node.clock.ticks()) }

    /**
     * What waited to leave is looked at again: a frame that answers the neighbour may have waited on a slow link while
     * another link, the user or the clock closed an envelope or a receipt queued behind it.
     */
    override fun poll(): ByteArray? {
        if (outcome != null) return null
        while (true) {
            val ticks = node.clock.ticks()
            val frame = encounter.poll(ticks) ?: break
            if (frame[0].toInt() == DATA) {
                val id = Envelope(frame.copyOfRange(1, frame.size)).id
                if (node.hold.envelope(id) == null) {
                    encounter.withdraw(id, ticks)
                    continue
                }
            } else if (frame[0].toInt() == RECEIPTS) {
                val live = (Frame.decode(frame) as Frame.Receipts).receipts.filter { node.hold.receipt(it.id) != null }
                if (live.isEmpty()) continue
                moved = true
                return Frame.Receipts(live).encode()
            }
            return frame
        }
        open(OPENED_AT_ONCE)
        return null
    }

    override val closed: String? get() = encounter.closed

    override fun end(): Session.Outcome = outcome ?: run {
        val result = if (moved) Session.Outcome.MOVED else if (encounter.complete) Session.Outcome.IDLE else Session.Outcome.FAILED
        outcome = result
        node.tries.giveBack(via, room - tried)
        open(arrived.size)
        node.ended(via, initiator, encounter.complete, encounter.peer?.let { Math.abs(it.hour - hour) >= 2 } ?: false)
        result
    }

    /** Whatever goes wrong closes this link and leaves the node as it was. */
    private fun guarded(block: () -> Unit) {
        if (outcome != null) return
        try { block() } catch (_: Exception) { encounter.abandon("error") }
    }

    private fun open(count: Int) = repeat(minOf(count, arrived.size)) {
        val (envelope, stored) = arrived.removeFirst()
        if (stored) node.inbox.awaitingAck.remove(envelope.id)
        node.inbox.consider(envelope, stored)
    }

    // Carrier

    override fun inventory() = node.hold.inventory()
    override fun envelope(id: Id) = node.hold.envelope(id)
    override fun receipt(id: Id) = node.hold.receipt(id)

    /** Only envelopes that are here take part in the draw: an id that is only remembered would waste a place. */
    override fun choose(ids: List<Id>, count: Int): List<Id> {
        if (ids.isEmpty() || count == 0) return emptyList()
        val held = node.hold.held()
        return Limits.offers(ids.filter { it in held }, count, node.random)
    }

    /** An envelope already known does not count as tried. */
    override fun admit(envelope: Envelope): Int {
        status = node.hold.admit(envelope, via)
        if (status != KNOWN) {
            tried++
            node.tries.use(node.clock.ticks(), via)
        }
        if (status == STORED) note()
        return status
    }

    override fun consider(envelope: Envelope) {
        if (status == STORED) node.inbox.awaitingAck.add(envelope.id)
        if (status != KNOWN) arrived.addLast(envelope to (status == STORED))
    }

    override fun learn(receipts: List<Receipt>) {
        val stored = node.hold.learnAll(receipts)
        if (stored == 0) return
        node.stats.add("receipts_learned", stored)
        note()
    }

    override fun taken(id: Id) {
        moved = true
        node.taken(id)
    }

    private fun note() {
        added = true
        moved = true
    }

    private companion object {
        /** Envelopes opened in one call of poll, so that a neighbour that sends many at once does not hold the thread. */
        const val OPENED_AT_ONCE = 8
        const val DATA = 6
        const val RECEIPTS = 8
    }
}

/** Only where frames cost nothing may the list be as long as the protocol allows, and the encounter last five minutes. */
internal fun paceOf(kind: LinkKind) = if (kind == LinkKind.NETWORK) Pace(listed = MAX_LISTED, total = 300_000) else Pace()
