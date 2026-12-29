// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.InputStream
import java.io.OutputStream
import java.security.SecureRandom
import java.util.Random

/**
 * The node of protocol 4 (protocol/SPEC.md, docs/ARCHITECTURE.md) on a database that it creates or finds. It throws if
 * the database is damaged or was written by a later version, and leaves the file as it is. Without [identity] it only
 * carries. [wall] is the clock of the day and [elapsed] one that never goes back, both in milliseconds.
 */
class Node(db: Db, private val identity: LocalIdentity?, vault: KeyVault, wall: () -> Long, elapsed: () -> Long) : NodeApi {
    init { Schema.open(db) }

    internal val stats = Stats(db)
    private val db: Db = Recording(db, stats)

    /** For what a neighbour can see: nonces and the order of offers. Tests put a fixed sequence here. */
    internal var random: Random = SecureRandom()
    private val secure = SecureRandom()
    internal val clock = Clock(stats, wall, elapsed)
    internal val hold = Hold(this.db, clock, stats)
    internal val inbox = Inbox(this.db, identity, vault, clock, hold, stats, secure, ::changed)
    internal val tries = Tries()

    private var links = 0
    private var incoming = 0
    private var swept = -1L
    private var flushed: Long? = null

    // The first receive key; if the vault fails now, maintain tries again.
    init { runCatching { inbox.rotate(clock.now()) } }

    override val me: PublicIdentity? get() = identity?.public
    override var onChange: ((Change) -> Unit)? = null
    override var receipts: Boolean
        get() = inbox.receipts
        set(value) {
            inbox.receipts = value
            if (!value) scrub()
            changed(Change.OTHER)
        }

    internal fun changed(change: Change) {
        onChange?.invoke(change)
    }

    // Screens

    /** The numbers include what is not written yet. Only complete encounters tell something about the clock. */
    override fun overview(): Overview {
        val now = clock.now()
        val day = stats.day(now)
        val differs = HashMap<String, Boolean>()
        for (met in day) differs[met.via] = met.differs
        val (total, travelling) = db.query(Sql.ON_WAY_COUNT, MessageState.WAITING.ordinal, now) {
            it.long(0).toInt() to it.long(1).toInt()
        }.single()
        return Overview(
            carried = db.count(Sql.COUNT_CARRIED),
            waiting = total - travelling,
            travelling = travelling,
            capacity = Limits.CARRIED,
            bytes = db.query(Sql.BYTES) { it.long(0) }.single() + db.query(Sql.RECEIPT_BYTES) { it.long(0) }.single(),
            encounters = day.count { now - it.time < HOUR_MILLIS },
            lastEncounter = stats.lastEncounter,
            unread = db.count(Sql.UNREAD),
            heldBack = db.count(Sql.COUNT_OPENED, Opening.UNKNOWN_SENDER),
            clockSuspect = Limits.clockSuspect(differs.size, differs.values.count { it }),
        )
    }

    override fun chatList(): ChatList {
        val now = clock.now()
        var count = 0
        val chats = db.query(Sql.CHATS) { row ->
            val person = known(row, 14)?.contact ?: return@query null
            count++
            if (row.isNull(0)) null else Chat(person, Stored(row, now).message, row.long(23).toInt())
        }.filterNotNull().sortedByDescending { it.last.received }
        return ChatList(chats, count)
    }

    override fun messages(contact: Long, limit: Int, boundary: Boundary?): List<ChatMessage> {
        val now = clock.now()
        val size = limit.coerceIn(0, MESSAGES_AT_ONCE)
        fun decode(row: Db.Row) = Stored(row, now).message
        if (boundary == null) return db.query(Sql.MESSAGES, contact, size, row = ::decode).reversed()
        val rows = db.query(if (boundary.newer) Sql.NEWER else Sql.OLDER, contact, boundary.received, boundary.id, size, row = ::decode)
        return if (boundary.newer) rows else rows.reversed()
    }

    override fun markRead(contact: Long, shown: List<Long>) {
        if (shown.isEmpty()) return
        val count = db.transaction { shown.sumOf { db.exec(Sql.MARK_READ, contact, it) } }
        if (count > 0) changed(Change.OTHER)
    }

    override fun send(contacts: List<Long>, text: String, days: Int): SendResult {
        val me = identity ?: return SendResult.NO_IDENTITY
        if (contacts.size !in 1..MAX_RECIPIENTS || contacts.distinct().size != contacts.size)
            return SendResult.INVALID_RECIPIENTS
        val recipients = contacts.map { id ->
            db.contact(id)?.takeIf { it.contact.state == ContactState.VERIFIED } ?: return SendResult.NOT_VERIFIED
        }
        val clean = text.trim()
        if (clean.isEmpty()) return SendResult.EMPTY
        val body = clean.toByteArray()
        if (body.size > MAX_TEXT_BYTES) return SendResult.TOO_LONG
        val now = clock.now()
        if (db.count(Sql.ON_WAY_COUNT, MessageState.WAITING.ordinal, now) + recipients.size > Limits.ON_THE_WAY)
            return SendResult.FULL
        // Messages written in the same millisecond keep their order on the other side.
        val last = db.query(Sql.LAST_WRITTEN) { if (it.isNull(0)) null else it.long(0) }.single()
        val first = if (last != null && last in now until now + 1_000) last + 1 else now
        val hour = now / HOUR_MILLIS
        val announcement = inbox.announcement(now)
        if (announcement.isEmpty()) return SendResult.KEY_UNAVAILABLE
        // Seal separately before taking the write lock. No group or shared identifier is stored.
        val messages = recipients.mapIndexed { index, to ->
            val secret = Limits.secret(secure)
            val envelope = Sealing.seal(me, to.contact.key, clean, first + index, Limits.expires(now, days, secure), secret,
                ext = announcement, receiveKey = sealKey(to, hour).takeUnless { it.contentEquals(to.contact.key.x) })
            envelope to secret
        }
        try {
            db.transaction {
                messages.forEachIndexed { index, (envelope, secret) ->
                    val created = first + index
                    check(hold.write(envelope, now))
                    check(db.insert(Sql.MESSAGE_INSERT, recipients[index].contact.id, 1, body, created, created,
                        envelope.expires * HOUR_MILLIS, envelope.id.bytes, secret, MessageState.WAITING.ordinal, 0, 0) >= 0)
                }
            }
        } catch (_: Exception) { return SendResult.SAVE_FAILED }
        changed(Change.OFFER)
        return SendResult.SAVED
    }

    /** The X25519 key to which a message for [to] is sealed at [hour]: the receive key it sent while that is valid. */
    internal fun sealKey(to: Known, hour: Long): ByteArray =
        to.receiveKey?.takeIf { hour <= to.receiveLast && PublicIdentity.validX25519(it) } ?: to.contact.key.x

    override fun cancel(message: Long): Boolean {
        val found = stored(message)?.takeIf { it.onWay } ?: return false
        db.transaction { stop(found) }
        changed(Change.OFFER)
        return true
    }

    override fun cancelPending(contact: Long): Int {
        if (db.contact(contact)?.contact?.state != ContactState.KEY_CHANGED) return 0
        val now = clock.now()
        val pending = db.query(Sql.ON_WAY_TO, contact, MessageState.WAITING.ordinal) { Stored(it, now) }.filter { it.onWay }
        if (pending.isNotEmpty()) {
            db.transaction { pending.forEach(::stop) }
            changed(Change.OFFER)
        }
        return pending.size
    }

    /** The cancellation is recorded first; then the receipt takes the place of the envelope, for every carrier alike. */
    private fun stop(own: Stored) {
        db.exec(Sql.MESSAGE_STATE, MessageState.CANCELLED.ordinal, own.message.id)
        own.envelope?.let { hold.cancel(it, own.secret) }
    }

    override fun delete(message: Long): Boolean {
        val found = stored(message)?.takeIf { !it.onWay } ?: return false
        db.transaction {
            // An expired message may still have its envelope until the next sweep.
            if (found.waiting) stop(found)
            db.exec(Sql.MESSAGE_DELETE, message)
        }
        scrub()
        changed(Change.OTHER)
        return true
    }

    /** After a deletion that the user asked for: what was deleted must not stay in the write-ahead log either. */
    private fun scrub() {
        runCatching { db.query(Sql.CHECKPOINT) { } }
    }

    private fun stored(message: Long): Stored? {
        val now = clock.now()
        return db.query(Sql.MESSAGE, message) { Stored(it, now) }.firstOrNull()
    }

    override fun contact(id: Long): Contact? = db.contact(id)?.contact

    override fun contacts(): List<Contact> = db.contacts().map { it.contact }.sortedBy { it.name.lowercase() }

    override fun addContact(name: String, code: String, inPerson: Boolean): Added {
        if (ContactRules.normalize(name) == null) return Added(AddResult.INVALID_NAME, null)
        val key = try { PublicIdentity.parse(code) } catch (_: IllegalArgumentException) { return Added(AddResult.INVALID_CODE, null) }
        val all = db.contacts().map { it.contact }
        val outcome = ContactRules.add(all, name, key, me, inPerson)
        val write = outcome.write
            ?: return Added(outcome.result, all.firstOrNull { outcome.result == AddResult.UNCHANGED && ContactRules.sameName(it.name, name) })
        val saved = db.transaction { save(write, all.firstOrNull { it.id == write.id }) }
        changed(Change.OTHER)
        return Added(outcome.result, saved)
    }

    override fun verify(contact: Long, shown: PublicIdentity): Boolean {
        val found = db.contact(contact)?.contact?.takeIf { it.shownKey == shown } ?: return false
        db.transaction { save(ContactRules.verify(found), found) }
        changed(Change.OTHER)
        return true
    }

    /** A contact with another pinned key starts without a receive key; a verified one may have envelopes waiting. */
    private fun save(contact: Contact, old: Contact?): Contact {
        val pending = contact.pendingKey
        val id = if (old == null) db.insert(Sql.CONTACT_INSERT, contact.name, contact.key.ed, contact.key.x, contact.state.ordinal,
            pending?.ed, pending?.x) else contact.id
        if (old != null) {
            db.exec(Sql.CONTACT_UPDATE, contact.key.ed, contact.key.x, contact.state.ordinal, pending?.ed, pending?.x, id)
            if (old.key != contact.key) {
                db.exec(Sql.PREVIOUS_CODE, id)
                db.exec(Sql.CONTACT_RECEIVE_KEY, null, null, id)
                db.exec(Sql.DUE_REMOVE, id)
            }
        }
        if (contact.state == ContactState.VERIFIED) inbox.retry()
        return Contact(id, contact.name, contact.key, contact.state, pending)
    }

    /** Another contact must not have the same name ([ContactRules.sameName]); the spelling of its own name may change. */
    override fun rename(contact: Long, name: String): AddResult {
        val clean = ContactRules.normalize(name) ?: return AddResult.INVALID_NAME
        val all = db.contacts().map { it.contact }
        if (all.any { it.id != contact && ContactRules.sameName(it.name, clean) }) return AddResult.NAME_TAKEN
        if (all.none { it.id == contact }) return AddResult.UNCHANGED
        db.exec(Sql.CONTACT_RENAME, clean, contact)
        changed(Change.OTHER)
        return AddResult.REPLACED
    }

    override fun removeContact(contact: Long) {
        val now = clock.now()
        db.transaction {
            db.query(Sql.ON_WAY_TO, contact, MessageState.WAITING.ordinal) { Stored(it, now) }.forEach(::stop)
            db.exec(Sql.DUE_REMOVE, contact)
            db.exec(Sql.MESSAGES_DELETE, contact)
            db.exec(Sql.CONTACT_DELETE, contact)
        }
        scrub()
        changed(Change.OFFER)
    }

    /**
     * History of an older version: no envelope, no receipt, nothing to send and nothing unread. A message of the other
     * person is RECEIVED; an own one is EXPIRED, because whether it arrived is not known here and its time is over.
     */
    override fun archive(contact: Long, text: String, created: Long, received: Long, mine: Boolean) {
        if (db.count(Sql.CONTACT, contact) == 0) return
        val arrival = if (mine) created else received
        db.insert(Sql.MESSAGE_INSERT, contact, if (mine) 1 else 0, text.toByteArray(), created, arrival, created, null, null,
            (if (mine) MessageState.EXPIRED else MessageState.RECEIVED).ordinal, 0, 0)
    }

    override fun counters(): Map<String, Long> = stats.all()

    // Files

    override fun export(out: OutputStream): Int = hold.export(out, random)

    /**
     * A file counts as one neighbour and has no window limits. Each step reads at most 16 items and handles them in one
     * transaction; nothing of the database stays open between two steps. Every new envelope is tried at once, also one
     * that found no place. Items of other sizes belong to later versions and are passed over.
     */
    override fun importSteps(input: InputStream): Iterator<Imported> = iterator {
        val label = "file-" + ByteArray(8).also(secure::nextBytes).joinToString("") { "%02x".format(it) }
        val count = IntArray(3)
        val reader = DropFile.Reader(input)
        if (!reader.header()) {
            yield(Imported(0, 0, 0, true))
            return@iterator
        }
        var seen = 0
        while (seen < Limits.FILE_SEEN) {
            val before = seen
            val items = ArrayList<Any>()
            var done = false
            var damaged = false
            try {
                while (seen < Limits.FILE_SEEN && seen - before < Limits.FILE_STEP) {
                    val item = reader.next()
                    if (item == null) {
                        done = true
                        break
                    }
                    seen++
                    if (item !== DropFile.OTHER) items += item
                }
            } catch (_: IllegalArgumentException) {
                done = true
                damaged = true
            }
            if (items.isNotEmpty()) take(items, label, count)
            // The file ended exactly with the step before: its answer was already the outcome.
            if (done && !damaged && seen == before && before > 0) return@iterator
            yield(Imported(count[STORED], count[KNOWN], count[REFUSED], damaged))
            if (done) return@iterator
        }
    }

    /** One step of a file. What does not fit, is over or cannot be written counts as refused. */
    private fun take(items: List<Any>, label: String, count: IntArray) {
        var room = Limits.FILE_ITEMS - count[STORED]
        val results = try {
            db.transaction {
                items.map { item ->
                    val status = if (item is Envelope) hold.store(item, label, file = true, allowed = room > 0)
                        else hold.learn(item as Receipt, allowed = room > 0)
                    if (status == STORED) room--
                    status
                }
            }
        } catch (_: Exception) { List(items.size) { REFUSED } }
        for ((item, status) in items.zip(results)) {
            count[status]++
            if (item is Receipt) {
                if (status == STORED) stats.add("receipts_learned")
                continue
            }
            hold.count(status)
            if (status != KNOWN) inbox.consider(item as Envelope, status == STORED)
        }
        if (STORED in results) changed(Change.OFFER)
    }

    // Links

    override fun open(initiator: Boolean, neighbour: String, link: LinkKind): Session? {
        if (links >= Limits.LINKS || !initiator && incoming >= Limits.LINKS_INCOMING) return null
        val session = try { Link(this, initiator, neighbour, link) } catch (_: Exception) { return null }
        links++
        if (!initiator) incoming++
        return session
    }

    internal fun taken(id: Id) {
        stats.add("envelopes_taken")
        if (db.exec(Sql.MESSAGE_TAKEN, id.bytes, MessageState.WAITING.ordinal, clock.now()) > 0) changed(Change.OTHER)
    }

    /**
     * Nothing is written here: a stranger that opens and closes links must not make the disk work. [differs]: the
     * neighbour announced an hour 2 or more away from ours.
     */
    internal fun ended(neighbour: String, initiator: Boolean, complete: Boolean, differs: Boolean) {
        links--
        if (!initiator) incoming--
        stats.add(if (complete) "encounters_done" else "encounters_broken")
        if (complete) stats.encounter(clock.now(), neighbour, differs)
        changed(Change.OTHER)
    }

    override fun maintain(): Long {
        val now = clock.now()
        val hour = now / HOUR_MILLIS
        var next = (hour + 1) * HOUR_MILLIS
        try {
            // First: keys that cannot be read now must not hold back the receipts.
            inbox.release(now)
            if (hour != swept) {
                val gone = hold.expire(hour)
                inbox.forget(clock.confirmed(now))
                inbox.rotate(now)
                inbox.again()
                swept = hour
                if (gone) changed(Change.OTHER)
            } else if (!inbox.complete) inbox.rotate(now)
            if (inbox.unopened) inbox.resume()
            inbox.nextRelease()?.let { next = minOf(next, it) }
            if (!inbox.complete) next = minOf(next, now + RETRY_MILLIS)
            if (inbox.unopened) next = now
        } catch (_: Exception) {
            // A write that failed is not tried again at once.
            next = now + RETRY_MILLIS
        }
        val ticks = clock.ticks()
        if (flushed?.let { ticks - it >= FLUSH_MILLIS } != false) {
            stats.flush()
            flushed = ticks
        }
        return clock.onWall(maxOf(next, now))
    }

    /** Writes the statistics still in memory. Call it before the database is closed. */
    override fun close() {
        runCatching { inbox.retryDisable() }
        stats.flush()
    }

    /** A message row; an own message is on its way until its receipt, its cancellation or its expiry. */
    private class Stored(row: Db.Row, now: Long) {
        private val state = MessageState.values()[row.long(7).toInt()]
        private val expires = row.long(6)
        val waiting = state == MessageState.WAITING
        val onWay = waiting && expires > now
        val envelope = if (row.isNull(10)) null else row.bytes(10)
        val secret = if (row.isNull(11)) null else row.bytes(11)
        val message = ChatMessage(row.long(0), row.long(1), String(row.bytes(3), Charsets.UTF_8), row.long(4), row.long(5), expires,
            if (state != MessageState.WAITING) state else if (!onWay) MessageState.EXPIRED
            else if (row.long(8) > 0) MessageState.TRAVELLING else MessageState.WAITING,
            row.long(8).toInt(), row.long(9) != 0L, if (row.isNull(12)) null else row.long(12) == 1L, row.long(13) == 1L)
    }

    private companion object {
        const val MESSAGES_AT_ONCE = 10_000
        const val RETRY_MILLIS = 60_000L
        const val FLUSH_MILLIS = 60_000L
    }
}
