// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.dropnet.core.DataCodec
import org.dropnet.core.Message
import java.util.UUID
import java.util.concurrent.atomic.AtomicLong

/** Enhanced logical queue with priority, storage pressure eviction, and metrics. */
class NodeStore(context: Context, name: String, val nodeId: UUID,
                private val capacity: Int = 65536,
                private val dedupCapacity: Int = 256,
                private val inboxCapacity: Int = 100) : SQLiteOpenHelper(context, name, null, 2) {

    enum class Acceptance(val wire: Int) { REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3) }

    /** Message priority for queue ordering. */
    enum class Priority(val weight: Int) {
        URGENT(100),   // Direct messages to this node, low hop count
        NORMAL(50),    // Standard relay messages
        LOW(10)        // Bulk/background, high hop count
    }

    /** Metrics snapshot for monitoring. */
    data class Metrics(
        val queuedCount: Int,
        val queuedBytes: Long,
        val seenCount: Int,
        val inboxCount: Int,
        val totalAccepted: Long,
        val totalRejected: Long,
        val totalDelivered: Long,
        val totalRelayed: Long,
        val totalDuplicates: Long,
        val evictionCount: Long,
        val capacityBytes: Int,
        val capacityUtilization: Double
    )

    companion object {
        private const val DATABASE_VERSION = 2
        private const val URGENT_HOP_THRESHOLD = 3
        private const val LOW_HOP_THRESHOLD = 6
    }

    private val metrics = MetricsTracker()

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE queue(id TEXT PRIMARY KEY, created INTEGER, expires INTEGER, body BLOB, size INTEGER, priority INTEGER DEFAULT 50)")
        db.execSQL("CREATE TABLE seen(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, expires INTEGER)")
        db.execSQL("CREATE TABLE inbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, received INTEGER, body BLOB)")
        db.execSQL("CREATE TABLE identity(id TEXT NOT NULL)")
        db.execSQL("INSERT INTO identity VALUES(?)", arrayOf(nodeId.toString()))
        db.execSQL("CREATE INDEX idx_queue_priority_created ON queue(priority DESC, created ASC)")
        db.execSQL("CREATE INDEX idx_queue_expires ON queue(expires ASC)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) {
            // Add priority column to existing queue
            db.execSQL("ALTER TABLE queue ADD COLUMN priority INTEGER DEFAULT 50")
            db.execSQL("CREATE INDEX IF NOT EXISTS idx_queue_priority_created ON queue(priority DESC, created ASC)")
            db.execSQL("CREATE INDEX IF NOT EXISTS idx_queue_expires ON queue(expires ASC)")
        }
    }

    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        db.rawQuery("SELECT id FROM identity", null).use {
            check(it.moveToFirst() && it.getString(0) == nodeId.toString()) { "Node identity changed" }
        }
    }

    private fun expire(db: SQLiteDatabase, now: Long) {
        db.delete("queue", "expires<=?", arrayOf(now.toString()))
        db.delete("seen", "expires<=?", arrayOf(now.toString()))
    }

    private fun computePriority(message: Message, now: Long): Priority {
        val isDestination = message.destination == nodeId
        val hopRatio = message.hops.toDouble() / message.hopLimit
        return when {
            isDestination -> Priority.URGENT
            message.hops <= URGENT_HOP_THRESHOLD -> Priority.URGENT
            message.hops >= LOW_HOP_THRESHOLD -> Priority.LOW
            else -> Priority.NORMAL
        }
    }

    @Synchronized fun accept(message: Message, now: Long = System.currentTimeMillis()): Acceptance {
        if (!message.isLive(now)) return Acceptance.REJECTED
        val body = DataCodec.encode(message)
        val priority = computePriority(message, now)
        val db = writableDatabase
        var result = Acceptance.REJECTED
        db.beginTransaction()
        try {
            expire(db, now)
            val duplicate = db.rawQuery("SELECT id FROM seen WHERE id=? UNION SELECT id FROM queue WHERE id=?",
                arrayOf(message.id.toString(), message.id.toString())).use { it.moveToFirst() }
            if (duplicate) {
                result = Acceptance.DUPLICATE
                metrics.recordDuplicate()
            } else {
                val used = db.rawQuery("SELECT COALESCE(SUM(size),0) FROM queue", null).use { it.moveToFirst(); it.getLong(0) }
                val destination = message.destination == nodeId
                val canStore = destination || used + body.size <= capacity

                if (canStore) {
                    // Apply storage pressure eviction if needed
                    if (!destination && used + body.size > capacity * 0.9) {
                        evictUnderPressure(db, body.size, now)
                    }

                    val seen = ContentValues().apply { put("id", message.id.toString()); put("expires", message.expires) }
                    db.insertOrThrow("seen", null, seen)
                    trimSeen(db)
                    val values = ContentValues().apply {
                        put("id", message.id.toString())
                        put("body", body)
                        put("priority", priority.weight)
                    }
                    if (destination) {
                        values.put("received", now)
                        db.insertOrThrow("inbox", null, values)
                        trimInbox(db)
                        result = Acceptance.DELIVERED
                        metrics.recordDelivered()
                    } else {
                        values.put("created", message.created)
                        values.put("expires", message.expires)
                        values.put("size", body.size)
                        db.insertOrThrow("queue", null, values)
                        result = Acceptance.RELAY
                        metrics.recordRelayed()
                    }
                }
                if (result != Acceptance.REJECTED) {
                    metrics.recordAccepted()
                } else {
                    metrics.recordRejected()
                }
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
        return result
    }

    /**
     * Evict lower-priority messages to make room under storage pressure.
     * Evicts LOW priority first, then NORMAL, preserving URGENT.
     */
    private fun evictUnderPressure(db: SQLiteDatabase, neededBytes: Long, now: Long) {
        var freed = 0L
        val target = neededBytes + (capacity * 0.1).toLong() // Free 10% extra headroom

        // Evict in priority order: LOW -> NORMAL
        val priorities = listOf(Priority.LOW.weight, Priority.NORMAL.weight)
        for (p in priorities) {
            if (freed >= target) break
            val cursor = db.rawQuery(
                "SELECT id, size FROM queue WHERE priority=? ORDER BY created ASC",
                arrayOf(p.toString())
            )
            try {
                while (cursor.moveToNext() && freed < target) {
                    val id = cursor.getString(0)
                    val size = cursor.getLong(1)
                    db.delete("queue", "id=?", arrayOf(id))
                    freed += size
                    metrics.recordEviction()
                }
            } finally {
                cursor.close()
            }
        }

        // If still not enough, evict oldest regardless of priority (but not URGENT if possible)
        if (freed < target) {
            val cursor = db.rawQuery(
                "SELECT id, size, priority FROM queue WHERE priority < ? ORDER BY created ASC",
                arrayOf(Priority.URGENT.weight.toString())
            )
            try {
                while (cursor.moveToNext() && freed < target) {
                    val id = cursor.getString(0)
                    val size = cursor.getLong(1)
                    db.delete("queue", "id=?", arrayOf(id))
                    freed += size
                    metrics.recordEviction()
                }
            } finally {
                cursor.close()
            }
        }
    }

    private fun trimSeen(db: SQLiteDatabase) {
        db.execSQL("DELETE FROM seen WHERE seq IN (SELECT seq FROM seen ORDER BY seq DESC LIMIT -1 OFFSET ?)", arrayOf(dedupCapacity))
    }

    private fun trimInbox(db: SQLiteDatabase) {
        db.execSQL("DELETE FROM inbox WHERE seq IN (SELECT seq FROM inbox ORDER BY seq DESC LIMIT -1 OFFSET ?)", arrayOf(inboxCapacity))
    }

    @Synchronized fun queued(now: Long = System.currentTimeMillis()): List<Message> {
        val db = writableDatabase
        expire(db, now)
        // Return ordered by priority (DESC) then created (ASC)
        return db.rawQuery("SELECT body FROM queue ORDER BY priority DESC, created ASC, id ASC", null).use { cursor ->
            buildList { while (cursor.moveToNext()) add(DataCodec.decode(cursor.getBlob(0))) }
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

    /** Get queued messages filtered by priority. */
    @Synchronized fun queuedByPriority(priority: Priority, now: Long = System.currentTimeMillis()): List<Message> {
        val db = writableDatabase
        expire(db, now)
        return db.rawQuery("SELECT body FROM queue WHERE priority=? ORDER BY created ASC", arrayOf(priority.weight.toString())).use { cursor ->
            buildList { while (cursor.moveToNext()) add(DataCodec.decode(cursor.getBlob(0))) }
        }
    }

    /** Get count of messages per priority. */
    @Synchronized fun queueCountsByPriority(now: Long = System.currentTimeMillis()): Map<Priority, Int> {
        val db = readableDatabase
        expire(db, now)
        val counts = mutableMapOf<Priority, Int>()
        Priority.values().forEach { counts[it] = 0 }
        db.rawQuery("SELECT priority, COUNT(*) FROM queue GROUP BY priority", null).use { cursor ->
            while (cursor.moveToNext()) {
                val p = cursor.getInt(0)
                val c = cursor.getInt(1)
                Priority.values().find { it.weight == p }?.let { counts[it] = c }
            }
        }
        return counts
    }

    /** Export metrics for monitoring. */
    @Synchronized fun getMetrics(now: Long = System.currentTimeMillis()): Metrics {
        val db = readableDatabase
        expire(db, now)
        val queuedCount = db.rawQuery("SELECT COUNT(*) FROM queue", null).use { it.moveToFirst(); it.getInt(0) }
        val queuedBytes = db.rawQuery("SELECT COALESCE(SUM(size),0) FROM queue", null).use { it.moveToFirst(); it.getLong(0) }
        val seenCount = db.rawQuery("SELECT COUNT(*) FROM seen", null).use { it.moveToFirst(); it.getInt(0) }
        val inboxCount = db.rawQuery("SELECT COUNT(*) FROM inbox", null).use { it.moveToFirst(); it.getInt(0) }
        val utilization = if (capacity > 0) queuedBytes.toDouble() / capacity else 0.0
        return Metrics(
            queuedCount = queuedCount,
            queuedBytes = queuedBytes,
            seenCount = seenCount,
            inboxCount = inboxCount,
            totalAccepted = metrics.totalAccepted,
            totalRejected = metrics.totalRejected,
            totalDelivered = metrics.totalDelivered,
            totalRelayed = metrics.totalRelayed,
            totalDuplicates = metrics.totalDuplicates,
            evictionCount = metrics.evictionCount,
            capacityBytes = capacity,
            capacityUtilization = utilization
        )
    }

    /** Reset metrics counters. */
    fun resetMetrics() = metrics.reset()

    /** Inner class for thread-safe metrics tracking. */
    private class MetricsTracker {
        val totalAccepted = AtomicLong(0)
        val totalRejected = AtomicLong(0)
        val totalDelivered = AtomicLong(0)
        val totalRelayed = AtomicLong(0)
        val totalDuplicates = AtomicLong(0)
        val evictionCount = AtomicLong(0)

        fun recordAccepted() = totalAccepted.incrementAndGet()
        fun recordRejected() = totalRejected.incrementAndGet()
        fun recordDelivered() = totalDelivered.incrementAndGet()
        fun recordRelayed() = totalRelayed.incrementAndGet()
        fun recordDuplicate() = totalDuplicates.incrementAndGet()
        fun recordEviction() = evictionCount.incrementAndGet()
        fun reset() {
            totalAccepted.set(0)
            totalRejected.set(0)
            totalDelivered.set(0)
            totalRelayed.set(0)
            totalDuplicates.set(0)
            evictionCount.set(0)
        }
    }
}