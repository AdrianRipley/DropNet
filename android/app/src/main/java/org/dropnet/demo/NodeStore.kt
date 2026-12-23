// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.dropnet.core.AbuseLimits
import org.dropnet.core.AddResult
import org.dropnet.core.Contact
import org.dropnet.core.ContactRules
import org.dropnet.core.ContactState
import org.dropnet.core.PlaintextPolicy
import org.dropnet.core.SealedClock
import org.dropnet.core.SealedReceive
import org.dropnet.core.SealedReplayLog
import org.dropnet.core.DataCodec
import org.dropnet.core.EvictionPolicy
import org.dropnet.core.HopCover
import org.dropnet.core.LocalIdentity
import org.dropnet.core.Message
import org.dropnet.core.PublicIdentity
import org.dropnet.core.QueuedEntry
import org.dropnet.core.Sealed
import org.dropnet.core.SealedFrame
import org.dropnet.core.mixOffers
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.UUID

/**
 * Offer order for one neighbour, without the copies its [summaries] list and those already at their hop limit.
 * [plainPeer] is the neighbour's plaintext ID on v1/v2 links, null on v3 links where HELLO carries a temporary one.
 */
fun orderOffers(snapshot: List<NodeStore.Offer>, plainPeer: UUID?, summaries: List<(String) -> Boolean>,
                random: java.util.Random): List<NodeStore.Offer> {
    val missing = snapshot.filter { offer ->
        val item = offer.item
        (if (item is SealedFrame) item.hops < item.hopLimit else (item as Message).hops < item.hopLimit) &&
            summaries.none { it(offer.key) }
    }
    val (direct, others) = missing.partition { plainPeer != null && (it.item as? Message)?.destination == plainPeer }
    val (own, carried) = others.partition { it.own }
    val (sealed, plain) = carried.partition { it.item is SealedFrame }
    return mixOffers(direct, own, sealed, plain, random)
}

/**
 * Logical queue quota (bytes and count, fair to every neighbour, see [EvictionPolicy]),
 * independently bounded dedup and inbox. Expiry and hop limit are clamped by
 * [AbuseLimits.clamp]; copies carried for others also leave after [AbuseLimits.RELAY_MAX_STAY_MILLIS].
 * No delivery oracle; plaintext (v1/v2) messages authenticate no one.
 *
 * Sealed v3 copies share the same queue, quotas and dedup by ID; relays store them as
 * opaque bytes. A sealed copy addressed to this node enters the inbox only after
 * [Sealed.open] verified it against the pinned key of a Verified contact.
 */
class NodeStore(context: Context, name: String, val nodeId: UUID,
                private val capacity: Int = AbuseLimits.STORE_MAX_BYTES, private val dedupCapacity: Int = AbuseLimits.DEDUP_MAX,
                private val maxMessages: Int = AbuseLimits.STORE_MAX_MESSAGES,
                /** Null when no identity could be loaded: sealed copies are then only relayed. */
                val identity: LocalIdentity? = null) :
    SQLiteOpenHelper(context, name, null, 2) {
    companion object {
        /** IDs of queued messages created on this node; the only source of eviction protection. */
        private const val LOCAL_ORIGIN_DDL = "CREATE TABLE IF NOT EXISTS local_origin(id TEXT PRIMARY KEY)"
        /** v3 tables, added without a schema version bump (like local_origin). */
        private val SEALED_DDL = listOf(
            "CREATE TABLE IF NOT EXISTS contacts(petname TEXT PRIMARY KEY, ed BLOB NOT NULL, x BLOB NOT NULL, " +
                "rid BLOB NOT NULL UNIQUE, state INTEGER NOT NULL, new_ed BLOB, new_x BLOB)",
            "CREATE TABLE IF NOT EXISTS sealed_seen(sender BLOB NOT NULL, id TEXT NOT NULL, until INTEGER NOT NULL, " +
                "PRIMARY KEY(sender, id))",
            "CREATE TABLE IF NOT EXISTS sealed_inbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, " +
                "sender BLOB NOT NULL, created INTEGER NOT NULL, received INTEGER NOT NULL, text TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS diag(name TEXT PRIMARY KEY, count INTEGER NOT NULL)",
            // Clock high-water mark (see SealedClock); kept out of diag so it is never shown as a discard count.
            "CREATE TABLE IF NOT EXISTS sealed_clock(name TEXT PRIMARY KEY, value INTEGER NOT NULL)",
            // Which neighbour handed a copy over: a random label of this process, never an address.
            "CREATE TABLE IF NOT EXISTS relay_via(id TEXT PRIMARY KEY, via TEXT, stored INTEGER NOT NULL)",
            // Copies addressed to this node that did not open; not decrypted again until the contacts change.
            "CREATE TABLE IF NOT EXISTS sealed_failed(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, until INTEGER NOT NULL)",
            // What the user wrote, for their own list; never sent from here.
            "CREATE TABLE IF NOT EXISTS own_sent(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, petname TEXT NOT NULL, " +
                "rid BLOB NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL, text TEXT NOT NULL, " +
                "start INTEGER NOT NULL, handed INTEGER NOT NULL)")
        private const val MAX_FAILED = 512
        private const val MAX_OWN_SENT = 200
        private const val MAX_SEALED_INBOX = 1000
        /** Own messages keep looking for a way for three days; 11 hops leave at least 8 after [HopCover]. */
        const val OWN_TTL_MILLIS = 3L * 24 * 3600 * 1000
        const val OWN_HOP_LIMIT = 8 + HopCover.MAX_START
        /** Earlier builds of this branch kept the mark in diag; move it once. */
        private val CLOCK_MIGRATION = listOf(
            "INSERT OR IGNORE INTO sealed_clock SELECT 'high_water', count FROM diag WHERE name='clock_high_water'",
            "DELETE FROM diag WHERE name='clock_high_water'")
        fun uuidOf(bytes: ByteArray): UUID = ByteBuffer.wrap(bytes).let { UUID(it.long, it.long) }
    }
    /** [wire] is the ACK status. LIMITED (budget) and UNREADABLE (for us, did not open) are set by the transport only. */
    enum class Acceptance(val wire: Int) { REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3), LIMITED(0), UNREADABLE(1) }
    enum class SendResult { SAVED, NO_VERIFIED_CONTACT, NO_IDENTITY, TOO_LONG, FULL }
    class SealedReceived(val seq: Long, val id: UUID, val sender: ByteArray, val created: Long, val received: Long, val text: String)
    class PlainReceived(val seq: Long, val source: UUID, val received: Long, val text: String)
    /** [handedTo] counts neighbours that took a copy: not a delivery receipt. [waiting]: still offered from here. */
    class OwnMessage(val key: String, val petname: String, val created: Long, val expires: Long, val text: String,
                     val handedTo: Int, val waiting: Boolean)
    class NetworkSummary(val carriedForOthers: Int, val ownWaiting: Int, val usedBytes: Long, val capacityBytes: Int)
    /** A queued copy ready to be offered: [item] is a [Message] or a [SealedFrame]; [own] and [start] never go on air. */
    class Offer(val item: Any, val own: Boolean, val start: Int) {
        val key: String get() = if (item is SealedFrame) item.relayKey() else (item as Message).id.toString()
    }

    private val random = SecureRandom()

    /** Changes when there is something new to offer or to be offered; read from the main thread. */
    @Volatile var revision = 0L
        private set

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE queue(id TEXT PRIMARY KEY, created INTEGER, expires INTEGER, body BLOB, size INTEGER)")
        db.execSQL("CREATE TABLE seen(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, expires INTEGER)")
        db.execSQL("CREATE TABLE inbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, received INTEGER, body BLOB)")
        db.execSQL("CREATE TABLE identity(id TEXT NOT NULL)")
        db.execSQL(LOCAL_ORIGIN_DDL)
        db.execSQL("INSERT INTO identity VALUES(?)", arrayOf(nodeId.toString()))
    }
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        check(oldVersion == 1 && newVersion == 2)
        verifyIdentity(db)
        // v1 also includes installs that acquired an empty marker table on open.
        // Recover only local zero-hop rows. Never infer ownership on new admissions.
        db.execSQL(LOCAL_ORIGIN_DDL)
        db.rawQuery("SELECT id, body FROM queue", null).use { rows ->
            while (rows.moveToNext()) {
                val message = decodeQueued(rows.getBlob(1)) ?: continue
                if (message.source == nodeId && message.hops == 0) {
                    db.execSQL("INSERT OR IGNORE INTO local_origin VALUES(?)", arrayOf(rows.getString(0)))
                }
            }
        }
    }
    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        verifyIdentity(db)
        if (!db.isReadOnly) {
            SEALED_DDL.forEach(db::execSQL)
            CLOCK_MIGRATION.forEach(db::execSQL)
        }
    }
    private fun verifyIdentity(db: SQLiteDatabase) {
        db.rawQuery("SELECT id FROM identity", null).use {
            check(it.moveToFirst() && it.getString(0) == nodeId.toString()) { "Node identity changed" }
        }
    }

    private fun expire(db: SQLiteDatabase, now: Long) {
        db.delete("queue", "expires<=?", arrayOf(now.toString()))
        db.execSQL("DELETE FROM local_origin WHERE id NOT IN (SELECT id FROM queue)")
        db.execSQL("DELETE FROM relay_via WHERE id NOT IN (SELECT id FROM queue)")
        db.delete("seen", "expires<=?", arrayOf(now.toString()))
        db.delete("sealed_failed", "until<=?", arrayOf(now.toString()))
        // Kept MAX_LEAD after expiry, so a bounded forward clock jump cannot erase replay records early.
        db.delete("sealed_seen", "until<=?", arrayOf(SealedClock.pruneBefore(now).toString()))
    }

    private fun bump(db: SQLiteDatabase, name: String) {
        db.execSQL("INSERT OR IGNORE INTO diag VALUES(?, 0)", arrayOf(name))
        db.execSQL("UPDATE diag SET count = count + 1 WHERE name = ?", arrayOf(name))
    }

    /** Every routing ID of a contact in any state (old and new keys): never a plaintext peer. */
    private fun contactRoutes(db: SQLiteDatabase): Set<UUID> =
        db.rawQuery("SELECT rid, new_ed, new_x FROM contacts", null).use { c ->
            buildSet { while (c.moveToNext()) {
                add(uuidOf(c.getBlob(0)))
                if (!c.isNull(1)) runCatching { add(PublicIdentity(c.getBlob(1), c.getBlob(2)).routingUuid) }
            } }
        }

    /** A message created on this node (hops 0, source = this node); protected from eviction. */
    @Synchronized fun acceptLocal(created: Message, now: Long = System.currentTimeMillis()): Acceptance {
        require(created.source == nodeId && created.hops == 0) { "Not a locally created message" }
        // Once a key is known for a routing ID, this node never sends plaintext to it.
        if (!PlaintextPolicy.mayQueueLocal(created.destination, contactRoutes(writableDatabase))) return Acceptance.REJECTED
        return admit(created, now, local = true)
    }

    /** A network copy; it must have traversed a hop and is never treated as local. */
    @Synchronized fun accept(received: Message, now: Long = System.currentTimeMillis(), via: String? = null): Acceptance =
        if (received.hops < 1) Acceptance.REJECTED else admit(received, now, local = false, via = via)

    private fun admit(received: Message, now: Long, local: Boolean, via: String? = null): Acceptance {
        val message = AbuseLimits.clamp(received, now) ?: return Acceptance.REJECTED
        val body = DataCodec.encode(message)
        return store(message.id, message.destination == nodeId, local, message.created, message.expires,
            message.hops, body, now, checkSeen = true, via = via) { db ->
            if (!PlaintextPolicy.mayDeliver(message.source, contactRoutes(db))) {
                // Plaintext claiming a contact's routing ID never enters the conversation.
                bump(db, "plain_claiming_contact")
                Acceptance.REJECTED
            } else {
                db.insertOrThrow("inbox", null, ContentValues().apply {
                    put("id", message.id.toString()); put("body", body); put("received", now)
                })
                db.execSQL("DELETE FROM inbox WHERE seq IN (SELECT seq FROM inbox ORDER BY seq DESC LIMIT -1 OFFSET 100)")
                Acceptance.DELIVERED
            }
        }
    }

    /**
     * Sealed (v3) copy. Local copies: hops 0, created here. Network copies: hops >= 1.
     * No clamping is needed: TTL <= 7 days and hopLimit <= 16 are enforced by [SealedFrame] itself,
     * because the header is authenticated and must not be rewritten by relays.
     */
    @Synchronized fun acceptSealed(frame: SealedFrame, wallNow: Long = System.currentTimeMillis(), local: Boolean = false,
                                   via: String? = null): Acceptance {
        // Clock rollback must not reopen the replay window: use the guarded high-water mark.
        val now = guardedNow(wallNow)
        if (local != (frame.hops == 0) || !frame.isLive(now)) return Acceptance.REJECTED
        val me = identity
        val destination = me != null && frame.isFor(me.public.routingId)
        if (local && destination) return Acceptance.REJECTED
        // The ID is a hash of the copy, so relays dedup by it safely; recipients also dedup by verified (sender, id).
        return store(frame.relayKey(), destination, local, frame.created, frame.expires, frame.hops, frame.encode(), now,
            checkSeen = !destination, via = via) { db ->
            when (val outcome = SealedReceive.receive(frame, me!!, now, { rid -> verifiedKey(db, rid) }, replayLog(db))) {
                is SealedReceive.Outcome.Rejected -> {
                    bump(db, "sealed_" + (outcome.reason?.name?.lowercase() ?: "error"))
                    if (outcome.reason != Sealed.Reason.EXPIRED && outcome.reason != Sealed.Reason.FUTURE) {
                        db.execSQL("INSERT OR IGNORE INTO sealed_failed(id, until) VALUES(?, ?)", arrayOf<Any>(frame.relayKey(), frame.expires))
                        db.execSQL("DELETE FROM sealed_failed WHERE seq IN (SELECT seq FROM sealed_failed ORDER BY seq DESC LIMIT -1 OFFSET $MAX_FAILED)")
                    }
                    Acceptance.REJECTED
                }
                SealedReceive.Outcome.Duplicate -> { bump(db, "sealed_duplicate_or_replay"); Acceptance.DUPLICATE }
                is SealedReceive.Outcome.Delivered -> {
                    db.insertOrThrow("sealed_inbox", null, ContentValues().apply {
                        put("id", frame.id.toString()); put("sender", outcome.opened.senderRoutingId); put("created", frame.created)
                        put("received", now); put("text", outcome.opened.text)
                    })
                    db.execSQL("DELETE FROM sealed_inbox WHERE seq IN (SELECT seq FROM sealed_inbox ORDER BY seq DESC LIMIT -1 OFFSET $MAX_SEALED_INBOX)")
                    Acceptance.DELIVERED
                }
            }
        }
    }

    private fun replayLog(db: SQLiteDatabase) = object : SealedReplayLog {
        override fun contains(sender: ByteArray, id: UUID) = db.rawQuery("SELECT 1 FROM sealed_seen WHERE sender=? AND id=?",
            arrayOf(hexOf(sender), id.toString())).use { it.moveToFirst() }
        override fun record(sender: ByteArray, id: UUID, until: Long) {
            db.insertOrThrow("sealed_seen", null, ContentValues().apply {
                put("sender", hexOf(sender)); put("id", id.toString()); put("until", until)
            })
        }
    }

    /** True for a copy already carried, delivered or found unreadable: answering costs no budget. */
    @Synchronized fun knows(key: String): Boolean = readableDatabase.rawQuery(
        "SELECT 1 FROM seen WHERE id=? UNION SELECT 1 FROM queue WHERE id=? UNION SELECT 1 FROM sealed_failed WHERE id=?",
        arrayOf(key, key, key)).use { it.moveToFirst() }

    /** Wall clock guarded by the persisted high-water mark, see [SealedClock]; a reset is counted as clock_reset. */
    private fun guardedNow(wallNow: Long): Long {
        val db = writableDatabase
        val stored = db.rawQuery("SELECT value FROM sealed_clock WHERE name='high_water'", null).use {
            if (it.moveToFirst()) it.getLong(0) else null }
        val reading = SealedClock.read(stored, wallNow)
        if (reading.glitch) bump(db, "clock_reset")
        if (reading.mark != stored) db.execSQL("INSERT OR REPLACE INTO sealed_clock VALUES('high_water', ?)", arrayOf(reading.mark))
        return reading.now
    }

    // Stored as text so the composite primary key compares reliably.
    private fun hexOf(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    /**
     * Shared queue/dedup admission. For copies addressed to this node [deliver] runs inside the
     * transaction and decides the result; they never enter the relay queue.
     */
    private fun store(id: Any, destination: Boolean, local: Boolean, created: Long, expires: Long, hops: Int,
                      body: ByteArray, now: Long, checkSeen: Boolean, via: String?, deliver: (SQLiteDatabase) -> Acceptance): Acceptance {
        val db = writableDatabase
        var result = Acceptance.REJECTED
        db.beginTransaction()
        try {
            expire(db, now)
            val duplicate = checkSeen && db.rawQuery("SELECT id FROM seen WHERE id=? UNION SELECT id FROM queue WHERE id=?",
                arrayOf(id.toString(), id.toString())).use { it.moveToFirst() }
            if (duplicate) result = Acceptance.DUPLICATE
            else if (destination) {
                result = deliver(db)
                if (result == Acceptance.DELIVERED) recordSeen(db, id, expires)
            } else {
                val victims = EvictionPolicy.plan(entries(db, now), QueuedEntry(id.toString(), local, expires, hops, body.size, via = via),
                    capacity, maxMessages)
                if (victims != null) {
                    victims.forEach { db.delete("queue", "id=?", arrayOf(it)) }
                    if (local) db.execSQL("INSERT OR IGNORE INTO local_origin VALUES(?)", arrayOf(id.toString()))
                    else db.execSQL("INSERT OR REPLACE INTO relay_via VALUES(?, ?, ?)", arrayOf<Any?>(id.toString(), via, now))
                    recordSeen(db, id, expires)
                    db.insertOrThrow("queue", null, ContentValues().apply {
                        put("id", id.toString()); put("body", body)
                        // Only this node's own shelf life: the copy itself and the dedup record keep the real expiry.
                        put("created", created); put("size", body.size)
                        put("expires", if (local) expires else minOf(expires, now + AbuseLimits.RELAY_MAX_STAY_MILLIS))
                    })
                    result = Acceptance.RELAY
                }
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
        if (result == Acceptance.RELAY) revision++
        // This method returns only AFTER the SQLite transaction has committed.
        return result
    }

    // A malformed legacy body remains on disk until normal expiry. Never offer it
    // or infer its origin, but reserve both its row and its stored byte quota.
    private fun decodeQueued(body: ByteArray?): Message? =
        try { body?.let(DataCodec::decode) } catch (_: IllegalArgumentException) { null }

    private fun decodeSealed(body: ByteArray): SealedFrame? =
        try { SealedFrame.decode(body) } catch (_: IllegalArgumentException) { null }

    private fun recordSeen(db: SQLiteDatabase, id: Any, expires: Long) {
        db.insertWithOnConflict("seen", null, ContentValues().apply { put("id", id.toString()); put("expires", expires) },
            SQLiteDatabase.CONFLICT_IGNORE)
        db.execSQL("DELETE FROM seen WHERE seq IN (SELECT seq FROM seen ORDER BY seq DESC LIMIT -1 OFFSET ?)", arrayOf(dedupCapacity))
    }

    /** Decodes every queued row (<= maxMessages, <= capacity bytes) on each relay admission. */
    private fun entries(db: SQLiteDatabase, now: Long): List<QueuedEntry> =
        db.rawQuery("SELECT q.id, q.body, q.size, l.id IS NOT NULL, v.via, v.stored FROM queue q " +
            "LEFT JOIN local_origin l ON l.id = q.id LEFT JOIN relay_via v ON v.id = q.id", null).use { cursor ->
            buildList { while (cursor.moveToNext()) {
                val body = cursor.getBlob(1)
                val message = body?.takeUnless { SealedFrame.isSealed(it) }?.let(::decodeQueued)
                val sealed = body?.takeIf { SealedFrame.isSealed(it) }?.let(::decodeSealed)
                add(QueuedEntry(cursor.getString(0), cursor.getInt(3) != 0,
                    message?.expires ?: sealed?.expires ?: 0L, message?.hops ?: sealed?.hops ?: 0,
                    cursor.getInt(2), readable = message != null || sealed != null, via = cursor.getString(4),
                    age = if (cursor.isNull(5)) 0 else maxOf(0, now - cursor.getLong(5))))
            } }
        }

    private fun queuedBodies(now: Long): List<Pair<ByteArray, Boolean>> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT q.body, l.id IS NOT NULL FROM queue q LEFT JOIN local_origin l ON l.id = q.id ORDER BY q.created, q.id", null).use { c ->
            buildList { while (c.moveToNext()) if (!c.isNull(0)) add(c.getBlob(0) to (c.getInt(1) != 0)) }
        }
    }

    /**
     * Plaintext copies to offer. Own plaintext queued for a routing ID that later became a
     * contact is suppressed (never sent in clear once a key is known).
     */
    @Synchronized fun queued(now: Long = System.currentTimeMillis()): List<Message> {
        val routes = contactRoutes(writableDatabase)
        return queuedBodies(now).filter { !SealedFrame.isSealed(it.first) }
            .mapNotNull { (body, own) -> decodeQueued(body)?.let { it to own } }
            .filter { (message, own) -> !PlaintextPolicy.ownBlocked(own, message.destination, routes) }
            .map { it.first }
    }

    /** Own plaintext still queued for a routing ID that became a contact: it is never sent. */
    @Synchronized fun blockedOwn(now: Long = System.currentTimeMillis()): List<Message> {
        val routes = contactRoutes(writableDatabase)
        return queuedBodies(now).filter { !SealedFrame.isSealed(it.first) }
            .mapNotNull { (body, own) -> decodeQueued(body)?.let { it to own } }
            .filter { (message, own) -> PlaintextPolicy.ownBlocked(own, message.destination, routes) }
            .map { it.first }
    }

    /** Sealed copies to offer, only on v3 links. */
    @Synchronized fun queuedSealed(now: Long = System.currentTimeMillis()): List<SealedFrame> =
        queuedBodies(now).filter { SealedFrame.isSealed(it.first) }.mapNotNull { decodeSealed(it.first) }

    /** Everything that may be offered on a link: sealed copies only where the link can carry them. */
    @Synchronized fun offers(includeSealed: Boolean, now: Long = System.currentTimeMillis()): List<Offer> {
        val db = writableDatabase
        val routes = contactRoutes(db)
        expire(db, now)
        return db.rawQuery("SELECT q.body, l.id IS NOT NULL, o.start FROM queue q LEFT JOIN local_origin l ON l.id = q.id " +
            "LEFT JOIN own_sent o ON o.id = q.id ORDER BY q.created, q.id", null).use { c ->
            buildList { while (c.moveToNext()) {
                val body = c.getBlob(0) ?: continue
                val own = c.getInt(1) != 0
                if (SealedFrame.isSealed(body)) {
                    if (includeSealed) decodeSealed(body)?.let { add(Offer(it, own, if (c.isNull(2)) 0 else c.getInt(2))) }
                } else decodeQueued(body)?.takeUnless { PlaintextPolicy.ownBlocked(own, it.destination, routes) }?.let { add(Offer(it, own, 0)) }
            } }
        }
    }

    /** Asked again just before sending: meanwhile the user may have cancelled a copy or added its recipient as a contact. */
    @Synchronized fun stillOffered(offer: Offer): Boolean {
        val db = writableDatabase
        if (!db.rawQuery("SELECT 1 FROM queue WHERE id=?", arrayOf(offer.key)).use { it.moveToFirst() }) return false
        val plain = offer.item as? Message ?: return true
        return !PlaintextPolicy.ownBlocked(offer.own, plain.destination, contactRoutes(db))
    }

    /** Copies this node does not need to be offered. Links that cannot carry sealed copies leave them out. */
    @Synchronized fun inventory(now: Long = System.currentTimeMillis(), includeSealed: Boolean = true): List<String> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT id FROM queue UNION SELECT id FROM seen UNION SELECT id FROM sealed_failed", null).use { cursor ->
            buildList { while (cursor.moveToNext()) cursor.getString(0).let { if (includeSealed || !it.startsWith("s:")) add(it) } }
        }
    }

    @Synchronized fun inbox(): List<Message> = readableDatabase.rawQuery("SELECT body FROM inbox ORDER BY seq DESC", null).use { cursor ->
        buildList { while (cursor.moveToNext()) add(DataCodec.decode(cursor.getBlob(0))) }
    }

    /** Newest first; a damaged row is skipped instead of hiding the others. */
    @Synchronized fun plainInbox(): List<PlainReceived> =
        readableDatabase.rawQuery("SELECT seq, received, body FROM inbox ORDER BY seq DESC", null).use { c ->
            buildList { while (c.moveToNext()) decodeQueued(c.getBlob(2))?.let { add(PlainReceived(c.getLong(0), it.source, c.getLong(1), it.text)) } }
        }

    @Synchronized fun sealedInbox(): List<SealedReceived> =
        readableDatabase.rawQuery("SELECT seq, id, sender, created, received, text FROM sealed_inbox ORDER BY seq DESC", null).use { c ->
            buildList { while (c.moveToNext()) add(SealedReceived(c.getLong(0), UUID.fromString(c.getString(1)), c.getBlob(2),
                c.getLong(3), c.getLong(4), c.getString(5))) }
        }

    @Synchronized fun deletePlainReceived(seq: Long) { writableDatabase.delete("inbox", "seq=?", arrayOf(seq.toString())) }
    /** The replay record stays, so another copy of the same message is not delivered again. */
    @Synchronized fun deleteSealedReceived(seq: Long) { writableDatabase.delete("sealed_inbox", "seq=?", arrayOf(seq.toString())) }

    // -------------------------------------------------------------- own messages

    /** Seals and queues [text]; it is listed in [ownMessages] in the same transaction. */
    @Synchronized fun sendSealed(petname: String, text: String, now: Long = System.currentTimeMillis()): SendResult {
        val me = identity ?: return SendResult.NO_IDENTITY
        val contact = contacts().firstOrNull { it.petname == petname && it.state == ContactState.VERIFIED }
            ?: return SendResult.NO_VERIFIED_CONTACT
        if (text.toByteArray(Charsets.UTF_8).size > Sealed.MAX_TEXT_BYTES) return SendResult.TOO_LONG
        val frame = Sealed.seal(me, contact.key, now, OWN_TTL_MILLIS, OWN_HOP_LIMIT, text)
        val db = writableDatabase
        db.beginTransaction()
        try {
            if (acceptSealed(frame, now, local = true) != Acceptance.RELAY) return SendResult.FULL
            db.insertOrThrow("own_sent", null, ContentValues().apply {
                put("id", frame.relayKey()); put("petname", petname); put("rid", contact.key.routingId)
                put("created", now); put("expires", frame.expires); put("text", text)
                put("start", random.nextInt(HopCover.MAX_START + 1)); put("handed", 0)
            })
            // A copy still travelling stays in the list, or the user could no longer cancel it.
            db.execSQL("DELETE FROM own_sent WHERE seq IN (SELECT seq FROM own_sent ORDER BY seq DESC LIMIT -1 OFFSET $MAX_OWN_SENT) " +
                "AND id NOT IN (SELECT id FROM queue)")
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
        return SendResult.SAVED
    }

    @Synchronized fun ownMessages(now: Long = System.currentTimeMillis()): List<OwnMessage> = readableDatabase.rawQuery(
        "SELECT o.id, o.petname, o.created, o.expires, o.text, o.handed, q.id IS NOT NULL FROM own_sent o " +
            "LEFT JOIN queue q ON q.id = o.id ORDER BY o.seq DESC", null).use { c ->
        buildList { while (c.moveToNext()) add(OwnMessage(c.getString(0), c.getString(1), c.getLong(2), c.getLong(3), c.getString(4),
            c.getInt(5), c.getInt(6) != 0 && c.getLong(3) > now)) }
    }

    /** A neighbour answered that it took a copy of this node's own message. Relayed copies are not counted. */
    @Synchronized fun ownHandedOver(key: String) {
        writableDatabase.execSQL("UPDATE own_sent SET handed = handed + 1 WHERE id=?", arrayOf(key))
    }

    /** Stops offering an own message and forgets its text. Copies already taken by neighbours cannot be recalled. */
    @Synchronized fun cancelOwn(key: String) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            if (db.delete("own_sent", "id=?", arrayOf(key)) > 0) {
                db.delete("queue", "id=?", arrayOf(key))
                db.delete("local_origin", "id=?", arrayOf(key))
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
    }

    @Synchronized fun networkSummary(now: Long = System.currentTimeMillis()): NetworkSummary {
        expire(writableDatabase, now)
        return readableDatabase.rawQuery("SELECT COUNT(*), COUNT(l.id), COALESCE(SUM(q.size),0) FROM queue q " +
            "LEFT JOIN local_origin l ON l.id = q.id", null).use {
            it.moveToFirst(); NetworkSummary(it.getInt(0) - it.getInt(1), it.getInt(1), it.getLong(2), capacity)
        }
    }

    @Synchronized fun usedBytes(): Long = readableDatabase.rawQuery("SELECT COALESCE(SUM(size),0) FROM queue", null).use {
        it.moveToFirst(); it.getLong(0)
    }

    @Synchronized fun diagnostics(): Map<String, Long> = readableDatabase.rawQuery("SELECT name, count FROM diag ORDER BY name", null).use { c ->
        buildMap { while (c.moveToNext()) put(c.getString(0), c.getLong(1)) }
    }

    // ------------------------------------------------------------------ contacts

    private fun verifiedKey(db: SQLiteDatabase, rid: ByteArray): PublicIdentity? =
        // Bound String parameters are TEXT, so the BLOB column is compared through its hex form.
        db.rawQuery("SELECT ed, x FROM contacts WHERE lower(hex(rid))=? AND state=?",
            arrayOf(hexOf(rid), ContactState.VERIFIED.ordinal.toString())).use {
            if (it.moveToFirst()) runCatching { PublicIdentity(it.getBlob(0), it.getBlob(1)) }.getOrNull() else null
        }

    @Synchronized fun contacts(): List<Contact> = readableDatabase.rawQuery(
        "SELECT petname, ed, x, state, new_ed, new_x FROM contacts ORDER BY petname COLLATE NOCASE", null).use { c ->
        buildList { while (c.moveToNext()) runCatching { Contact(c.getString(0), PublicIdentity(c.getBlob(1), c.getBlob(2)),
            ContactState.entries[c.getInt(3)], if (c.isNull(4)) null else PublicIdentity(c.getBlob(4), c.getBlob(5))) }.onSuccess { add(it) } }
    }

    @Synchronized fun contactByRoute(rid: ByteArray): Contact? = contacts().firstOrNull { it.key.routingId.contentEquals(rid) }

    /** Petnames are local labels only; the contact's own name is never taken from the network. */
    @Synchronized fun addContact(petname: String, key: PublicIdentity): AddResult {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val outcome = ContactRules.add(contacts(), petname, key, identity?.public)
            outcome.write?.let { writeContact(db, it); contactsChanged(db) }
            db.setTransactionSuccessful()
            return outcome.result
        } finally { db.endTransaction() }
    }

    private fun writeContact(db: SQLiteDatabase, contact: Contact) {
        db.insertWithOnConflict("contacts", null, ContentValues().apply {
            put("petname", contact.petname); put("ed", contact.key.ed); put("x", contact.key.x); put("rid", contact.key.routingId)
            put("state", contact.state.ordinal)
            val pending = contact.pendingKey
            if (pending == null) { putNull("new_ed"); putNull("new_x") } else { put("new_ed", pending.ed); put("new_x", pending.x) }
        }, SQLiteDatabase.CONFLICT_REPLACE)
    }

    /** User confirmed the safety number (in person or over an authenticated channel). */
    @Synchronized fun markVerified(petname: String) {
        val contact = contacts().firstOrNull { it.petname == petname } ?: return
        writeContact(writableDatabase, ContactRules.verify(contact))
        contactsChanged(writableDatabase)
    }

    @Synchronized fun removeContact(petname: String) {
        writableDatabase.delete("contacts", "petname=?", arrayOf(petname))
        contactsChanged(writableDatabase)
    }

    /** Copies that did not open may open now: let neighbours offer them again, without waiting for a long pause to end. */
    private fun contactsChanged(db: SQLiteDatabase) {
        db.delete("sealed_failed", null, null)
        revision++
    }
}
