// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.OutputStream
import java.util.Random

/**
 * What the node carries: envelopes, receipts and ids remembered, with the limits of protocol/SPEC.md, section 11.
 * Nothing here knows whether an envelope was for this user. A stored item that is not what its row says is removed
 * when it is read, and the node goes on without it.
 */
internal class Hold(private val db: Db, private val clock: Clock, private val stats: Stats) {
    private val window = StoredWindow()
    private val learned = Window(Limits.RECEIPTS_PER_WINDOW)
    private var snapshot: List<Entry>? = null

    /** Every id known, by increasing id. One query, kept until something changes. */
    fun inventory(): List<Entry> = snapshot ?: run {
        val (sound, damaged) = db.query(Sql.INVENTORY) { Triple(it.bytes(0), it.long(1).toInt(), it.long(2)) }.partition { it.first.size == 16 }
        for ((id, tag) in damaged) drop(tag, id)
        sound.map { Entry(Id(it.first), it.second, it.third) }.sortedBy { it.id }.also { snapshot = it }
    }

    /** The ids of the envelopes that are here, without those only remembered. */
    fun held(): Set<Id> = db.query(Sql.HELD_IDS) { Id(it.bytes(0)) }.toHashSet()

    fun envelope(id: Id): Envelope? = stored(id.bytes)?.takeIf { isLive(it.expires, clock.hour()) }

    /** A clock change must never let a cancelled message leave later. Never spread a damaged token. */
    fun cancel(id: ByteArray, secret: ByteArray?) {
        val envelope = stored(id) ?: return
        val receipt = secret?.takeIf { it.size == 16 }?.let(envelope::receipt)
        if (receipt?.id == envelope.id && learn(receipt, own = true) == STORED) return
        // A damaged reference is not authority to delete something carried for another sender.
        db.exec(Sql.ENVELOPE_CANCEL, id)
        snapshot = null
    }

    private fun stored(id: ByteArray): Envelope? =
        db.query(Sql.ENVELOPE_RAW, id) { (if (it.isNull(0)) null else it.bytes(0)) to it.long(1) }.firstOrNull()
            ?.let { (raw, expires) -> checked(id, raw, expires) }

    fun receipt(id: Id): Receipt? = db.query(Sql.RECEIPT_RAW, id.bytes) { it.bytes(0) to it.long(1) }.firstOrNull()
        ?.let { (raw, expires) -> checkedReceipt(id.bytes, raw, expires) }?.takeIf { isLive(it.expires, clock.hour()) }

    /** The envelope of a row, or null after removing a row that does not hold the envelope it names. */
    fun checked(id: ByteArray, raw: ByteArray?, expires: Long): Envelope? {
        val envelope = try { raw?.let(::Envelope) } catch (_: IllegalArgumentException) { null }
        if (envelope != null && envelope.id.bytes.contentEquals(id) && envelope.expires == expires) return envelope
        drop(ENVELOPE, id)
        return null
    }

    private fun checkedReceipt(id: ByteArray, raw: ByteArray, expires: Long): Receipt? {
        val receipt = try { Receipt(raw) } catch (_: IllegalArgumentException) { null }
        if (receipt != null && receipt.id.bytes.contentEquals(id) && receipt.expires == expires) return receipt
        drop(RECEIPT, id)
        return null
    }

    private fun drop(tag: Int, id: ByteArray) {
        runCatching { db.exec(if (tag == RECEIPT) Sql.RECEIPT_DELETE else Sql.ENVELOPE_DELETE, id) }
        snapshot = null
    }

    /** The answer to an envelope that a neighbour gives: STORED only once it is durable, REFUSED also when writing fails. */
    fun admit(envelope: Envelope, via: String): Int {
        val status = try { store(envelope, via) } catch (_: Exception) { REFUSED }
        count(status)
        return status
    }

    fun count(status: Int) = stats.add(when (status) { STORED -> "envelopes_stored"; KNOWN -> "envelopes_known"; else -> "envelopes_refused" })

    /**
     * Throws when writing fails. A [file] has no window limit and counts as one neighbour; when it has given all the
     * new items it may, it is not [allowed] more and what is known still answers KNOWN.
     */
    fun store(envelope: Envelope, via: String, file: Boolean = false, allowed: Boolean = true): Int {
        val id = envelope.id.bytes
        if (db.count(Sql.KNOWN, id, id) > 0) return KNOWN
        val now = clock.now()
        val ticks = clock.ticks()
        if (!allowed || !isLive(envelope.expires, now / HOUR_MILLIS) || !file && !window.allows(ticks, via)) return REFUSED
        val evicted = db.transaction {
            val full = db.count(Sql.COUNT_HELD) >= Limits.CARRIED
            if (full && !evict(via, now)) return@transaction null
            db.insert(Sql.ENVELOPE_INSERT, id, envelope.raw, envelope.expires, 0, via, now, Opening.NOT_TRIED)
            full
        } ?: return REFUSED
        if (evicted) stats.evictions++
        if (!file) window.stored(ticks, via)
        snapshot = null
        return STORED
    }

    /** Inside a transaction, with the message row: an own envelope is never opened here. False if there is no place. */
    fun write(envelope: Envelope, now: Long): Boolean {
        val full = db.count(Sql.COUNT_HELD) >= Limits.CARRIED
        if (full && !evict("", now)) return false
        db.insert(Sql.ENVELOPE_INSERT, envelope.id.bytes, envelope.raw, envelope.expires, 1, "", now, Opening.NOT_FOR_US)
        if (full) stats.evictions++
        snapshot = null
        return true
    }

    /** Makes one place for an envelope from [giver]; the id of the one that goes is remembered while there is room. */
    private fun evict(giver: String, now: Long): Boolean {
        val holdings = db.query(Sql.HOLDINGS) { Holding(it.text(0), it.long(1).toInt(), it.long(2)) }
        val loser = Eviction.loser(holdings, giver, now) ?: return false
        val id = db.query(Sql.OLDEST_OF, loser) { it.bytes(0) }.first()
        db.exec(if (db.count(Sql.COUNT_REMEMBERED) < Limits.OTHER_IDS) Sql.ENVELOPE_FORGET else Sql.ENVELOPE_DELETE, id)
        snapshot = null
        return true
    }

    /**
     * Takes over a live receipt: it replaces the envelope in one step. STORED if it is new here, KNOWN if it was held,
     * REFUSED if it is not live, not [allowed] (see [store]) or there is no place for it. When all places are taken, a
     * receipt for an envelope that was never here is ignored; one for an envelope carried here, or [own] (made here),
     * takes the place of the least useful, whose id stays remembered while there is room.
     */
    fun learn(receipt: Receipt, own: Boolean = false, allowed: Boolean = true): Int {
        val id = receipt.id.bytes
        // After a clock rollback keep our own receipts, but do not offer or export them until live.
        val hour = clock.hour()
        if (receipt.expires <= hour || !own && !isLive(receipt.expires, hour)) return REFUSED
        if (db.count(Sql.RECEIPT_HAS, id) > 0) return KNOWN
        if (!allowed) return REFUSED
        val taken = db.transaction {
            val had = own || db.count(Sql.ENVELOPE_CARRIED, id) > 0
            val full = db.count(Sql.RECEIPT_COUNT) >= Limits.RECEIPTS
            if (full && !had) return@transaction false
            // The incoming id may itself free a remembered slot for the displaced receipt.
            db.exec(Sql.ENVELOPE_DELETE, id)
            if (full) {
                val (least, expires, carried) = db.query(Sql.RECEIPT_LEAST) { Triple(it.bytes(0), it.long(1), it.long(2) != 0L) }.first()
                db.exec(Sql.RECEIPT_DELETE, least)
                if (db.count(Sql.COUNT_REMEMBERED) < Limits.OTHER_IDS) {
                    val state = if (carried) Opening.NOT_FOR_US else Opening.RECEIPT_ONLY
                    db.exec(Sql.ENVELOPE_REMEMBER, least, expires, clock.now(), state)
                }
            }
            // Publishing locally already removes the pending row. A cancellation from elsewhere retires it too.
            if (!own) db.exec(Sql.DUE_DELETE, id)
            db.insert(Sql.RECEIPT_INSERT, id, receipt.raw, receipt.expires, if (had) 1 else 0)
            // A cancelled message stays cancelled, whatever receipt arrives.
            db.exec(Sql.MESSAGE_CLOSED, MessageState.DELIVERED.ordinal, id, MessageState.WAITING.ordinal)
            true
        }
        if (!taken) return REFUSED
        snapshot = null
        return STORED
    }

    /** The receipts of one frame of a neighbour in one transaction; the number of new ones. */
    fun learnAll(receipts: List<Receipt>): Int {
        val ticks = clock.ticks()
        val room = learned.left(ticks)
        val stored = db.transaction {
            var count = 0
            for (receipt in receipts) {
                if (count == room) break
                if (learn(receipt) == STORED) count++
            }
            count
        }
        repeat(stored) { learned.add(ticks) }
        return stored
    }

    /**
     * Removes what is over at [hour]; true if something went. An own message is recorded as expired in the same step: if
     * the clock was wrong and goes back, it must not look as if it were still on its way.
     */
    fun expire(hour: Long): Boolean {
        val envelopes = db.count(Sql.COUNT_EXPIRED, hour)
        val gone = db.transaction {
            db.exec(Sql.ENVELOPE_EXPIRE, hour) + db.exec(Sql.RECEIPT_EXPIRE, hour) + db.exec(Sql.DUE_EXPIRE, hour) +
                db.exec(Sql.MESSAGE_EXPIRED, MessageState.EXPIRED.ordinal, MessageState.WAITING.ordinal, hour * HOUR_MILLIS)
        }
        stats.add("envelopes_expired", envelopes)
        if (gone > 0) snapshot = null
        return gone > 0
    }

    /**
     * Every live envelope and receipt on board as a `.dropnet` file: the envelopes first, in an order that tells nothing
     * about when they arrived, then the receipts, read in pages.
     */
    fun export(out: OutputStream, random: Random): Int {
        val hour = clock.hour()
        var items = 0
        out.write(FILE_MAGIC)
        for (id in db.query(Sql.EXPORT_IDS, hour, hour + MAX_AHEAD_HOURS) { it.bytes(0) }.shuffled(random)) {
            val envelope = stored(id) ?: continue
            out.write(DropFile.item(envelope.raw))
            items++
        }
        var after = ByteArray(0)
        while (true) {
            val page = db.query(Sql.EXPORT_RECEIPTS, after, hour, hour + MAX_AHEAD_HOURS) { Triple(it.bytes(0), it.bytes(1), it.long(2)) }
            for ((id, raw, expires) in page) {
                after = id
                val receipt = checkedReceipt(id, raw, expires) ?: continue
                out.write(DropFile.item(receipt.raw))
                items++
            }
            if (page.size < 256) break
        }
        return items
    }
}
