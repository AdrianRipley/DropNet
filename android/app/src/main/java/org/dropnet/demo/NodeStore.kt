// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.dropnet.core.AbuseLimits
import org.dropnet.core.DataCodec
import org.dropnet.core.EvictionPolicy
import org.dropnet.core.Message
import org.dropnet.core.QueuedEntry
import java.util.UUID

/**
 * Logical queue quota (bytes and count, ranked eviction, see [EvictionPolicy]),
 * independently bounded dedup and inbox. Expiry and hop limit are clamped by
 * [AbuseLimits.clamp]. No delivery oracle; none of this authenticates anyone.
 */
class NodeStore(context: Context, name: String, val nodeId: UUID,
                private val capacity: Int = AbuseLimits.STORE_MAX_BYTES, private val dedupCapacity: Int = 256,
                private val maxMessages: Int = AbuseLimits.STORE_MAX_MESSAGES) :
    SQLiteOpenHelper(context, name, null, 2) {
    private companion object {
        /** IDs of queued messages created on this node; the only source of eviction protection. */
        const val LOCAL_ORIGIN_DDL = "CREATE TABLE IF NOT EXISTS local_origin(id TEXT PRIMARY KEY)"
    }
    enum class Acceptance(val wire: Int) { REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3) }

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
    }

    /** A message created on this node (hops 0, source = this node); protected from eviction. */
    @Synchronized fun acceptLocal(created: Message, now: Long = System.currentTimeMillis()): Acceptance {
        require(created.source == nodeId && created.hops == 0) { "Not a locally created message" }
        return admit(created, now, local = true)
    }

    /** A network copy; it must have traversed a hop and is never treated as local. */
    @Synchronized fun accept(received: Message, now: Long = System.currentTimeMillis()): Acceptance =
        if (received.hops < 1) Acceptance.REJECTED else admit(received, now, local = false)

    private fun admit(received: Message, now: Long, local: Boolean): Acceptance {
        val message = AbuseLimits.clamp(received, now) ?: return Acceptance.REJECTED
        val body = DataCodec.encode(message)
        val db = writableDatabase
        var result = Acceptance.REJECTED
        db.beginTransaction()
        try {
            expire(db, now)
            val duplicate = db.rawQuery("SELECT id FROM seen WHERE id=? UNION SELECT id FROM queue WHERE id=?",
                arrayOf(message.id.toString(), message.id.toString())).use { it.moveToFirst() }
            if (duplicate) result = Acceptance.DUPLICATE
            else {
                val destination = message.destination == nodeId
                val victims = if (destination) emptyList() else EvictionPolicy.plan(entries(db),
                    QueuedEntry(message.id.toString(), local, message.expires, message.hops, body.size), capacity, maxMessages)
                if (victims != null) {
                    victims.forEach { db.delete("queue", "id=?", arrayOf(it)) }
                    if (local && !destination) db.execSQL("INSERT OR IGNORE INTO local_origin VALUES(?)", arrayOf(message.id.toString()))
                    val seen = ContentValues().apply { put("id", message.id.toString()); put("expires", message.expires) }
                    db.insertOrThrow("seen", null, seen)
                    db.execSQL("DELETE FROM seen WHERE seq IN (SELECT seq FROM seen ORDER BY seq DESC LIMIT -1 OFFSET ?)", arrayOf(dedupCapacity))
                    val values = ContentValues().apply { put("id", message.id.toString()); put("body", body) }
                    if (destination) {
                        values.put("received", now)
                        db.insertOrThrow("inbox", null, values)
                        db.execSQL("DELETE FROM inbox WHERE seq IN (SELECT seq FROM inbox ORDER BY seq DESC LIMIT -1 OFFSET 100)")
                        result = Acceptance.DELIVERED
                    } else {
                        values.put("created", message.created); values.put("expires", message.expires); values.put("size", body.size)
                        db.insertOrThrow("queue", null, values)
                        result = Acceptance.RELAY
                    }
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

    /** Decodes every queued row (<= maxMessages, <= capacity bytes) on each relay admission. */
    private fun entries(db: SQLiteDatabase): List<QueuedEntry> =
        db.rawQuery("SELECT q.id, q.body, q.size, l.id IS NOT NULL FROM queue q LEFT JOIN local_origin l ON l.id = q.id", null).use { cursor ->
            buildList { while (cursor.moveToNext()) {
                val message = decodeQueued(cursor.getBlob(1))
                add(QueuedEntry(cursor.getString(0), cursor.getInt(3) != 0,
                    message?.expires ?: 0L, message?.hops ?: 0, cursor.getInt(2), readable = message != null))
            } }
        }

    @Synchronized fun queued(now: Long = System.currentTimeMillis()): List<Message> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT body FROM queue ORDER BY created,id", null).use { cursor ->
            buildList { while (cursor.moveToNext()) decodeQueued(cursor.getBlob(0))?.let { add(it) } }
        }
    }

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

    @Synchronized fun usedBytes(): Long = readableDatabase.rawQuery("SELECT COALESCE(SUM(size),0) FROM queue", null).use {
        it.moveToFirst(); it.getLong(0)
    }
}
