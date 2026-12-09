// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.dropnet.core.AbuseLimits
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
    SQLiteOpenHelper(context, name, null, 1) {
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
            "CREATE TABLE IF NOT EXISTS diag(name TEXT PRIMARY KEY, count INTEGER NOT NULL)")
        const val SEALED_COPIES_PER_ID = 2
        fun uuidOf(bytes: ByteArray): UUID = ByteBuffer.wrap(bytes).let { UUID(it.long, it.long) }
    }
    enum class Acceptance(val wire: Int) { REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3) }
    enum class ContactState { PENDING, VERIFIED, KEY_CHANGED }
    /** [pendingKey] is the new, not yet verified key of a KEY_CHANGED contact. */
    class Contact(val petname: String, val key: PublicIdentity, val state: ContactState, val pendingKey: PublicIdentity?)
    class SealedReceived(val id: UUID, val sender: ByteArray, val created: Long, val received: Long, val text: String)
    enum class AddResult { ADDED, UNCHANGED, KEY_CHANGED, DUPLICATE_KEY, SELF }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE queue(id TEXT PRIMARY KEY, created INTEGER, expires INTEGER, body BLOB, size INTEGER)")
        db.execSQL("CREATE TABLE seen(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, expires INTEGER)")
        db.execSQL("CREATE TABLE inbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, received INTEGER, body BLOB)")
        db.execSQL("CREATE TABLE identity(id TEXT NOT NULL)")
        db.execSQL(LOCAL_ORIGIN_DDL)
        db.execSQL("INSERT INTO identity VALUES(?)", arrayOf(nodeId.toString()))
    }
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        error("No migration is defined; preserve the existing database")
    }
    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        // Added in v0.6/v0.7 without a schema version bump: older databases gain them here.
        if (!db.isReadOnly) { db.execSQL(LOCAL_ORIGIN_DDL); SEALED_DDL.forEach(db::execSQL) }
        db.rawQuery("SELECT id FROM identity", null).use {
            check(it.moveToFirst() && it.getString(0) == nodeId.toString()) { "Node identity changed" }
        }
    }

    private fun expire(db: SQLiteDatabase, now: Long) {
        db.delete("queue", "expires<=?", arrayOf(now.toString()))
        db.execSQL("DELETE FROM local_origin WHERE id NOT IN (SELECT id FROM queue)")
        db.delete("seen", "expires<=?", arrayOf(now.toString()))
        db.delete("sealed_seen", "until<=?", arrayOf(now.toString()))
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
        if (created.destination in contactRoutes(writableDatabase)) return Acceptance.REJECTED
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
            if (message.source in contactRoutes(db)) {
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
        // Clock rollback must not reopen the replay window: use the persisted high-water mark.
        val now = advanceClock(wallNow)
        if (local != (frame.hops == 0) || !frame.isLive(now)) return Acceptance.REJECTED
        val me = identity
        val destination = me != null && frame.isFor(me.public.routingId)
        if (local && destination) return Acceptance.REJECTED
        // Relays dedup by content (clear id + hash of H and body), capped per clear id, so junk reusing a
        // learned id cannot pre-empt the genuine copy. Recipients skip that and dedup by verified (sender, id).
        val key = frame.relayKey()
        if (!destination && perIdCopies(frame.id) >= SEALED_COPIES_PER_ID) return Acceptance.REJECTED
        return store(key, destination, local, frame.created, frame.expires, frame.hops, frame.encode(), now,
            checkSeen = !destination) { db ->
            val opened = try {
                Sealed.open(frame, me!!, now) { rid -> verifiedKey(db, rid) }
            } catch (rejected: Sealed.Rejected) {
                bump(db, "sealed_" + rejected.reason.name.lowercase())
                return@store Acceptance.REJECTED
            } catch (_: RuntimeException) {
                // Defensive: no library or data error may crash the receive path.
                bump(db, "sealed_error")
                return@store Acceptance.REJECTED
            }
            val already = db.rawQuery("SELECT 1 FROM sealed_seen WHERE sender=? AND id=?",
                arrayOf(hexOf(opened.senderRoutingId), frame.id.toString())).use { it.moveToFirst() }
            if (already) { bump(db, "sealed_duplicate_or_replay"); return@store Acceptance.DUPLICATE }
            db.insertOrThrow("sealed_seen", null, ContentValues().apply {
                put("sender", hexOf(opened.senderRoutingId)); put("id", frame.id.toString())
                put("until", frame.expires + Sealed.REPLAY_GRACE_MILLIS)
            })
            db.insertOrThrow("sealed_inbox", null, ContentValues().apply {
                put("id", frame.id.toString()); put("sender", opened.senderRoutingId); put("created", frame.created)
                put("received", now); put("text", opened.text)
            })
            db.execSQL("DELETE FROM sealed_inbox WHERE seq IN (SELECT seq FROM sealed_inbox ORDER BY seq DESC LIMIT -1 OFFSET 200)")
            Acceptance.DELIVERED
        }
    }

    private fun perIdCopies(id: UUID): Int = readableDatabase.rawQuery(
        "SELECT COUNT(*) FROM queue WHERE id LIKE ?", arrayOf("s:$id:%")).use { it.moveToFirst(); it.getInt(0) }

    /** max(wall clock, highest value seen so far), persisted. */
    private fun advanceClock(wallNow: Long): Long {
        val db = writableDatabase
        val mark = db.rawQuery("SELECT count FROM diag WHERE name='clock_high_water'", null).use {
            if (it.moveToFirst()) it.getLong(0) else Long.MIN_VALUE }
        if (wallNow > mark) {
            db.execSQL("INSERT OR REPLACE INTO diag VALUES('clock_high_water', ?)", arrayOf(wallNow))
            return wallNow
        }
        return mark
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
                val (expires, hops) = if (SealedFrame.isSealed(body)) SealedFrame.decode(body).let { it.expires to it.hops }
                    else DataCodec.decode(body).let { it.expires to it.hops }
                add(QueuedEntry(cursor.getString(0), cursor.getInt(3) != 0, expires, hops, cursor.getInt(2)))
            } }
        }

    private fun queuedBodies(now: Long): List<Pair<ByteArray, Boolean>> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT q.body, l.id IS NOT NULL FROM queue q LEFT JOIN local_origin l ON l.id = q.id ORDER BY q.created, q.id", null).use { c ->
            buildList { while (c.moveToNext()) add(c.getBlob(0) to (c.getInt(1) != 0)) }
        }
    }

    /**
     * Plaintext copies to offer. Own plaintext queued for a routing ID that later became a
     * contact is suppressed (never sent in clear once a key is known).
     */
    @Synchronized fun queued(now: Long = System.currentTimeMillis()): List<Message> {
        val routes = contactRoutes(writableDatabase)
        return queuedBodies(now).filter { !SealedFrame.isSealed(it.first) }
            .map { DataCodec.decode(it.first) to it.second }
            .filter { (message, own) -> !(own && message.destination in routes) }
            .map { it.first }
    }

    /** Sealed copies to offer, only on v3 links. */
    @Synchronized fun queuedSealed(now: Long = System.currentTimeMillis()): List<SealedFrame> =
        queuedBodies(now).filter { SealedFrame.isSealed(it.first) }.map { SealedFrame.decode(it.first) }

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
        val name = petname.trim()
        require(name.isNotEmpty() && name.length <= 40) { "Nome locale: 1..40 caratteri" }
        if (identity != null && key == identity.public) return AddResult.SELF
        val db = writableDatabase
        db.beginTransaction()
        try {
            val all = contacts()
            val existing = all.firstOrNull { it.petname == name }
            val result = when {
                all.any { it.petname != name && (it.key == key || it.pendingKey == key) } -> AddResult.DUPLICATE_KEY
                existing == null -> {
                    db.insertOrThrow("contacts", null, ContentValues().apply {
                        put("petname", name); put("ed", key.ed); put("x", key.x); put("rid", key.routingId)
                        put("state", ContactState.PENDING.ordinal)
                    }); AddResult.ADDED
                }
                existing.key == key -> AddResult.UNCHANGED
                else -> {
                    // Key change: the old pin stays until the user explicitly re-verifies; sending and receiving stop.
                    db.update("contacts", ContentValues().apply {
                        put("state", ContactState.KEY_CHANGED.ordinal); put("new_ed", key.ed); put("new_x", key.x)
                    }, "petname=?", arrayOf(name)); AddResult.KEY_CHANGED
                }
            }
            db.setTransactionSuccessful()
            return result
        } finally { db.endTransaction() }
    }

    /** User confirmed the safety number (in person or over an authenticated channel). */
    @Synchronized fun markVerified(petname: String) {
        val contact = contacts().firstOrNull { it.petname == petname } ?: return
        val key = contact.pendingKey ?: contact.key
        writableDatabase.update("contacts", ContentValues().apply {
            put("ed", key.ed); put("x", key.x); put("rid", key.routingId); put("state", ContactState.VERIFIED.ordinal)
            putNull("new_ed"); putNull("new_x")
        }, "petname=?", arrayOf(petname))
    }

    @Synchronized fun removeContact(petname: String) { writableDatabase.delete("contacts", "petname=?", arrayOf(petname)) }
}
