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
import org.dropnet.core.SealedRelayPolicy
import org.dropnet.core.SealedReplayLog
import org.dropnet.core.DataCodec
import org.dropnet.core.EvictionPolicy
import org.dropnet.core.LocalIdentity
import org.dropnet.core.Message
import org.dropnet.core.PublicIdentity
import org.dropnet.core.QueuedEntry
import org.dropnet.core.Sealed
import org.dropnet.core.SealedFrame
import java.nio.ByteBuffer
import java.util.UUID

/**
 * Logical queue quota (bytes and count, ranked eviction, see [EvictionPolicy]),
 * independently bounded dedup and inbox. Expiry and hop limit are clamped by
 * [AbuseLimits.clamp]. No delivery oracle; plaintext (v1/v2) messages authenticate no one.
 *
 * Sealed v3 copies share the same queue, quotas and dedup by ID; relays store them as
 * opaque bytes. A sealed copy addressed to this node enters the inbox only after
 * [Sealed.open] verified it against the pinned key of a Verified contact.
 */
class NodeStore(context: Context, name: String, val nodeId: UUID,
                private val capacity: Int = AbuseLimits.STORE_MAX_BYTES, private val dedupCapacity: Int = 256,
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
            "CREATE TABLE IF NOT EXISTS sealed_clock(name TEXT PRIMARY KEY, value INTEGER NOT NULL)")
        /** Earlier builds of this branch kept the mark in diag; move it once. */
        private val CLOCK_MIGRATION = listOf(
            "INSERT OR IGNORE INTO sealed_clock SELECT 'high_water', count FROM diag WHERE name='clock_high_water'",
            "DELETE FROM diag WHERE name='clock_high_water'")
        fun uuidOf(bytes: ByteArray): UUID = ByteBuffer.wrap(bytes).let { UUID(it.long, it.long) }
    }
    enum class Acceptance(val wire: Int) { REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3) }
    class SealedReceived(val id: UUID, val sender: ByteArray, val created: Long, val received: Long, val text: String)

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
        db.delete("seen", "expires<=?", arrayOf(now.toString()))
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
    @Synchronized fun accept(received: Message, now: Long = System.currentTimeMillis()): Acceptance =
        if (received.hops < 1) Acceptance.REJECTED else admit(received, now, local = false)

    private fun admit(received: Message, now: Long, local: Boolean): Acceptance {
        val message = AbuseLimits.clamp(received, now) ?: return Acceptance.REJECTED
        val body = DataCodec.encode(message)
        return store(message.id, message.destination == nodeId, local, message.created, message.expires,
            message.hops, body, now, checkSeen = true) { db ->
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
    @Synchronized fun acceptSealed(frame: SealedFrame, wallNow: Long = System.currentTimeMillis(), local: Boolean = false): Acceptance {
        // Clock rollback must not reopen the replay window: use the guarded high-water mark.
        val now = guardedNow(wallNow)
        if (local != (frame.hops == 0) || !frame.isLive(now)) return Acceptance.REJECTED
        val me = identity
        val destination = me != null && frame.isFor(me.public.routingId)
        if (local && destination) return Acceptance.REJECTED
        // Relays dedup by content (clear id + hash of H and body), capped per clear id, so junk reusing a
        // learned id cannot pre-empt the genuine copy. Recipients skip that and dedup by verified (sender, id).
        if (!destination && !SealedRelayPolicy.mayStore(frame, queuedKeys(frame.id))) return Acceptance.REJECTED
        return store(frame.relayKey(), destination, local, frame.created, frame.expires, frame.hops, frame.encode(), now,
            checkSeen = !destination) { db ->
            when (val outcome = SealedReceive.receive(frame, me!!, now, { rid -> verifiedKey(db, rid) }, replayLog(db))) {
                is SealedReceive.Outcome.Rejected -> {
                    bump(db, "sealed_" + (outcome.reason?.name?.lowercase() ?: "error")); Acceptance.REJECTED
                }
                SealedReceive.Outcome.Duplicate -> { bump(db, "sealed_duplicate_or_replay"); Acceptance.DUPLICATE }
                is SealedReceive.Outcome.Delivered -> {
                    db.insertOrThrow("sealed_inbox", null, ContentValues().apply {
                        put("id", frame.id.toString()); put("sender", outcome.opened.senderRoutingId); put("created", frame.created)
                        put("received", now); put("text", outcome.opened.text)
                    })
                    db.execSQL("DELETE FROM sealed_inbox WHERE seq IN (SELECT seq FROM sealed_inbox ORDER BY seq DESC LIMIT -1 OFFSET 200)")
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

    private fun queuedKeys(id: UUID): List<String> = readableDatabase.rawQuery(
        "SELECT id FROM queue WHERE id LIKE ?", arrayOf("s:$id:%")).use { c -> buildList { while (c.moveToNext()) add(c.getString(0)) } }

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
                      body: ByteArray, now: Long, checkSeen: Boolean, deliver: (SQLiteDatabase) -> Acceptance): Acceptance {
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
                val victims = EvictionPolicy.plan(entries(db), QueuedEntry(id.toString(), local, expires, hops, body.size),
                    capacity, maxMessages)
                if (victims != null) {
                    victims.forEach { db.delete("queue", "id=?", arrayOf(it)) }
                    if (local) db.execSQL("INSERT OR IGNORE INTO local_origin VALUES(?)", arrayOf(id.toString()))
                    recordSeen(db, id, expires)
                    db.insertOrThrow("queue", null, ContentValues().apply {
                        put("id", id.toString()); put("body", body)
                        put("created", created); put("expires", expires); put("size", body.size)
                    })
                    result = Acceptance.RELAY
                }
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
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
    private fun entries(db: SQLiteDatabase): List<QueuedEntry> =
        db.rawQuery("SELECT q.id, q.body, q.size, l.id IS NOT NULL FROM queue q LEFT JOIN local_origin l ON l.id = q.id", null).use { cursor ->
            buildList { while (cursor.moveToNext()) {
                val body = cursor.getBlob(1)
                val message = body?.takeUnless { SealedFrame.isSealed(it) }?.let(::decodeQueued)
                val sealed = body?.takeIf { SealedFrame.isSealed(it) }?.let(::decodeSealed)
                add(QueuedEntry(cursor.getString(0), cursor.getInt(3) != 0,
                    message?.expires ?: sealed?.expires ?: 0L, message?.hops ?: sealed?.hops ?: 0,
                    cursor.getInt(2), readable = message != null || sealed != null))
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

    /** Own plaintext still queued for a routing ID that became a contact: never sent, shown to the user. */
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

    @Synchronized fun inventory(now: Long = System.currentTimeMillis()): List<String> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT id FROM queue UNION SELECT id FROM seen", null).use { cursor ->
            buildList { while (cursor.moveToNext()) add(cursor.getString(0)) }
        }
    }

    @Synchronized fun inbox(): List<Message> = readableDatabase.rawQuery("SELECT body FROM inbox ORDER BY seq DESC", null).use { cursor ->
        buildList { while (cursor.moveToNext()) add(DataCodec.decode(cursor.getBlob(0))) }
    }

    @Synchronized fun sealedInbox(): List<SealedReceived> =
        readableDatabase.rawQuery("SELECT id, sender, created, received, text FROM sealed_inbox ORDER BY seq DESC", null).use { c ->
            buildList { while (c.moveToNext()) add(SealedReceived(UUID.fromString(c.getString(0)), c.getBlob(1), c.getLong(2), c.getLong(3), c.getString(4))) }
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
            outcome.write?.let { writeContact(db, it) }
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
    }

    @Synchronized fun removeContact(petname: String) { writableDatabase.delete("contacts", "petname=?", arrayOf(petname)) }
}
