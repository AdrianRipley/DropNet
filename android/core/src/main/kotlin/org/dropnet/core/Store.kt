// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * Every SQL statement of the node, so that a test can examine them all: Android 8 has SQLite 3.18. The tables are those
 * of docs/ARCHITECTURE.md, section 2. `held` is 1 while the raw envelope is here, 0 when only its id is remembered.
 */
internal object Sql {
    val SCHEMA = listOf(
        "CREATE TABLE meta(name TEXT PRIMARY KEY NOT NULL, value)",
        "CREATE TABLE envelope(id BLOB PRIMARY KEY NOT NULL, raw BLOB, expires INTEGER NOT NULL, own INTEGER NOT NULL, " +
            "via TEXT NOT NULL, arrived INTEGER NOT NULL, opened INTEGER NOT NULL, held INTEGER NOT NULL)",
        "CREATE INDEX envelope_held ON envelope(held, own, via, arrived)",
        "CREATE INDEX envelope_opened ON envelope(opened, held)",
        "CREATE TABLE receipt(id BLOB PRIMARY KEY NOT NULL, raw BLOB NOT NULL, expires INTEGER NOT NULL, had INTEGER NOT NULL)",
        "CREATE TABLE due(id BLOB PRIMARY KEY NOT NULL, raw BLOB NOT NULL, expires INTEGER NOT NULL, release_at INTEGER NOT NULL, contact INTEGER)",
        "CREATE TABLE delivered(sender BLOB NOT NULL, commitment BLOB NOT NULL, until INTEGER NOT NULL, seen INTEGER, " +
            "PRIMARY KEY(sender, commitment))",
        "CREATE TABLE contact(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, ed BLOB NOT NULL, x BLOB NOT NULL, " +
            "state INTEGER NOT NULL, pending_ed BLOB, pending_x BLOB, receive_key BLOB, receive_last INTEGER)",
        "CREATE TABLE message(id INTEGER PRIMARY KEY AUTOINCREMENT, contact INTEGER NOT NULL, mine INTEGER NOT NULL, " +
            "body BLOB NOT NULL, created INTEGER NOT NULL, received INTEGER NOT NULL, expires INTEGER NOT NULL, " +
            "envelope BLOB UNIQUE, secret BLOB, state INTEGER NOT NULL, taken INTEGER NOT NULL, unread INTEGER NOT NULL, " +
            "unsupported INTEGER NOT NULL, current_code INTEGER)",
        "CREATE INDEX message_contact ON message(contact, received)",
        "CREATE TABLE receive_key(public BLOB PRIMARY KEY NOT NULL, last_hour INTEGER NOT NULL, due_seen INTEGER)",
        "CREATE TABLE met(id INTEGER PRIMARY KEY AUTOINCREMENT, time INTEGER NOT NULL, via TEXT NOT NULL, differs INTEGER NOT NULL)",
    )

    const val HAS_META = "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    const val META_GET = "SELECT value FROM meta WHERE name = ?"
    const val META_DELETE = "DELETE FROM meta WHERE name = ?"
    const val META_SET = "INSERT OR REPLACE INTO meta(name, value) VALUES(?, ?)"

    /** Both answer with a row, so they go through `query`, outside any transaction. */
    const val SECURE_DELETE = "PRAGMA secure_delete = ON"
    const val CHECKPOINT = "PRAGMA wal_checkpoint(TRUNCATE)"

    const val INVENTORY = "SELECT id, 212, expires FROM envelope UNION ALL SELECT id, 164, expires FROM receipt LIMIT 10240"
    const val KNOWN = "SELECT (SELECT count(*) FROM envelope WHERE id = ?) + (SELECT count(*) FROM receipt WHERE id = ?)"
    const val ENVELOPE_CARRIED = "SELECT count(*) FROM envelope WHERE id = ? AND opened <> ${Opening.RECEIPT_ONLY}"
    const val ENVELOPE_RAW = "SELECT raw, expires FROM envelope WHERE id = ? AND held = 1"
    const val ENVELOPE_INSERT = "INSERT INTO envelope(id, raw, expires, own, via, arrived, opened, held) VALUES(?, ?, ?, ?, ?, ?, ?, 1)"
    const val ENVELOPE_OPENED = "UPDATE envelope SET opened = ? WHERE id = ?"
    const val ENVELOPE_DELETE = "DELETE FROM envelope WHERE id = ?"
    const val ENVELOPE_CANCEL = "DELETE FROM envelope WHERE id = ? AND own = 1"
    const val ENVELOPE_FORGET = "UPDATE envelope SET raw = NULL, held = 0 WHERE id = ?"
    const val ENVELOPE_REMEMBER = "INSERT OR IGNORE INTO envelope(id, raw, expires, own, via, arrived, opened, held) " +
        "VALUES(?, NULL, ?, 0, '', ?, ?, 0)"
    const val ENVELOPE_EXPIRE = "DELETE FROM envelope WHERE expires <= ?"
    const val COUNT_HELD = "SELECT count(*) FROM envelope WHERE held = 1"
    const val COUNT_CARRIED = "SELECT count(*) FROM envelope WHERE held = 1 AND own = 0"
    const val COUNT_REMEMBERED = "SELECT count(*) FROM envelope WHERE held = 0"
    const val COUNT_OPENED = "SELECT count(*) FROM envelope WHERE opened = ? AND held = 1"
    const val COUNT_EXPIRED = "SELECT count(*) FROM envelope WHERE held = 1 AND expires <= ?"
    const val BYTES = "SELECT ifnull(sum(length(raw)), 0) FROM envelope WHERE held = 1"
    const val HOLDINGS = "SELECT via, count(*), min(arrived) FROM envelope WHERE held = 1 AND own = 0 GROUP BY via"
    const val OLDEST_OF = "SELECT id FROM envelope WHERE held = 1 AND own = 0 AND via = ? ORDER BY arrived LIMIT 1"
    const val WITH_STATE = "SELECT id, raw, expires, arrived FROM envelope WHERE opened = ? AND held = 1 AND expires > ? AND expires <= ? LIMIT ?"
    const val HELD_IDS = "SELECT id FROM envelope WHERE held = 1 LIMIT 4096"
    const val SET_STATE = "UPDATE envelope SET opened = ? WHERE opened = ?"
    const val EXPORT_IDS = "SELECT id FROM envelope WHERE held = 1 AND expires > ? AND expires <= ? LIMIT 2048"

    const val RECEIPT_HAS = "SELECT count(*) FROM receipt WHERE id = ?"
    const val RECEIPT_RAW = "SELECT raw, expires FROM receipt WHERE id = ?"
    const val RECEIPT_INSERT = "INSERT INTO receipt(id, raw, expires, had) VALUES(?, ?, ?, ?)"
    const val RECEIPT_COUNT = "SELECT count(*) FROM receipt"
    const val RECEIPT_BYTES = "SELECT ifnull(sum(length(raw)), 0) FROM receipt"
    const val RECEIPT_LEAST = "SELECT id, expires, had FROM receipt ORDER BY had, expires LIMIT 1"
    const val RECEIPT_DELETE = "DELETE FROM receipt WHERE id = ?"
    const val RECEIPT_EXPIRE = "DELETE FROM receipt WHERE expires <= ?"
    const val EXPORT_RECEIPTS = "SELECT id, raw, expires FROM receipt WHERE id > ? AND expires > ? AND expires <= ? ORDER BY id LIMIT 256"

    const val DUE_ADD_CONTACT = "ALTER TABLE due ADD COLUMN contact INTEGER"
    const val DUE_BAD_SIZE = "DELETE FROM due WHERE length(id) <> 16 OR length(raw) <> ?"
    const val DUE_PAGE = "SELECT id, raw, contact FROM due WHERE id > ? ORDER BY id LIMIT 64"
    const val DUE_OWNER = "SELECT contact FROM message WHERE envelope = ? AND mine = 0 LIMIT 1"
    const val DUE_ASSIGN = "UPDATE due SET contact = ? WHERE id = ?"
    const val DUE_INSERT = "INSERT OR IGNORE INTO due(id, raw, expires, release_at, contact) VALUES(?, ?, ?, ?, ?)"
    const val DUE_READY = "SELECT id, raw FROM due WHERE release_at <= ? LIMIT 64"
    const val DUE_NEXT = "SELECT min(release_at) FROM due"
    const val DUE_DELETE = "DELETE FROM due WHERE id = ?"
    const val DUE_REMOVE = "DELETE FROM due WHERE ifnull(contact, 0) = ?"
    const val DUE_CLEAR = "DELETE FROM due"
    const val DUE_EXPIRE = "DELETE FROM due WHERE expires <= ?"

    const val DELIVERED_HAS = "SELECT count(*) FROM delivered WHERE sender = ? AND commitment = ?"
    const val DELIVERED_INSERT = "INSERT INTO delivered(sender, commitment, until) VALUES(?, ?, ?)"
    const val DELIVERED_COUNT = "SELECT count(*) FROM delivered"
    const val DELIVERED_OF = "SELECT count(*) FROM delivered WHERE sender = ?"

    /** `seen` is the first moment at which a row was found to be over; it holds only while the clock agrees. */
    const val DELIVERED_NOT_OVER = "UPDATE delivered SET seen = NULL WHERE seen > ? OR seen <= ? AND until > ?"
    const val DELIVERED_OVER = "UPDATE delivered SET seen = ? WHERE until <= ? AND ifnull(seen, 0) = 0"
    const val DELIVERED_FORGET = "DELETE FROM delivered WHERE seen <= ?"

    private const val CONTACT_COLUMNS = "id, name, ed, x, state, pending_ed, pending_x, receive_key, receive_last"
    const val CONTACTS = "SELECT $CONTACT_COLUMNS FROM contact ORDER BY name LIMIT 10000"
    const val CONTACT_BY_ID = "SELECT $CONTACT_COLUMNS FROM contact WHERE id = ?"
    const val CONTACT_INSERT = "INSERT INTO contact(name, ed, x, state, pending_ed, pending_x) VALUES(?, ?, ?, ?, ?, ?)"
    const val CONTACT_UPDATE = "UPDATE contact SET ed = ?, x = ?, state = ?, pending_ed = ?, pending_x = ? WHERE id = ?"
    const val CONTACT = "SELECT count(*) FROM contact WHERE id = ?"
    const val CONTACT_RECEIVE_KEY = "UPDATE contact SET receive_key = ?, receive_last = ? WHERE id = ?"
    const val CONTACT_RENAME = "UPDATE contact SET name = ? WHERE id = ?"
    const val CONTACT_DELETE = "DELETE FROM contact WHERE id = ?"

    const val MESSAGE_ADD_CODE = "ALTER TABLE message ADD COLUMN current_code INTEGER"
    const val PREVIOUS_CODE = "UPDATE message SET current_code = 0 WHERE contact = ? AND current_code = 1"
    private const val MESSAGE_COLUMNS = "message.id, contact, mine, body, created, received, expires, message.state, taken, " +
        "unsupported, envelope, secret, current_code, unread"
    // The contact index supplies the last row, including the row id tie-breaker, without loading every body.
    const val CHATS = "SELECT $MESSAGE_COLUMNS, c.id, name, ed, x, c.state, pending_ed, pending_x, receive_key, receive_last, " +
        "(SELECT count(*) FROM message WHERE contact = c.id AND unread = 1) FROM contact AS c " +
        "LEFT JOIN message ON message.id = (SELECT id FROM message WHERE contact = c.id ORDER BY received DESC, id DESC LIMIT 1) " +
        "ORDER BY name LIMIT 10000"
    const val MESSAGE_INSERT = "INSERT OR IGNORE INTO message(contact, mine, body, created, received, expires, envelope, secret, state, " +
        "taken, unread, unsupported, current_code) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 1)"
    /** Own messages have their time of writing in `received`, the others their time of arrival. */
    const val MESSAGES = "SELECT $MESSAGE_COLUMNS FROM message WHERE contact = ? ORDER BY received DESC, id DESC LIMIT ?"
    const val OLDER = "SELECT $MESSAGE_COLUMNS FROM message WHERE contact = ? AND (received, id) < (?, ?) ORDER BY received DESC, id DESC LIMIT ?"
    const val NEWER = "SELECT $MESSAGE_COLUMNS FROM message WHERE contact = ? AND (received, id) > (?, ?) ORDER BY received, id LIMIT ?"
    const val MESSAGE = "SELECT $MESSAGE_COLUMNS FROM message WHERE id = ?"
    const val MESSAGE_STATE = "UPDATE message SET state = ?, secret = NULL WHERE id = ?"
    const val MESSAGE_CLOSED = "UPDATE message SET state = ?, secret = NULL WHERE envelope = ? AND mine = 1 AND state = ?"
    const val MESSAGE_EXPIRED = "UPDATE message SET state = ?, secret = NULL WHERE mine = 1 AND state = ? AND expires <= ?"
    const val MESSAGE_TAKEN = "UPDATE message SET taken = taken + 1 WHERE envelope = ? AND mine = 1 AND state = ? AND expires > ?"
    const val MESSAGE_DELETE = "DELETE FROM message WHERE id = ?"
    const val MESSAGES_DELETE = "DELETE FROM message WHERE contact = ?"
    const val ON_WAY_TO = "SELECT $MESSAGE_COLUMNS FROM message WHERE contact = ? AND mine = 1 AND state = ? ORDER BY expires DESC LIMIT 1000"
    const val ON_WAY_COUNT = "SELECT count(*), ifnull(sum(taken > 0), 0) FROM message WHERE mine = 1 AND state = ? AND expires > ?"
    const val LAST_WRITTEN = "SELECT max(created) FROM message WHERE mine = 1"
    const val UNREAD = "SELECT count(*) FROM message WHERE unread = 1"
    const val MARK_READ = "UPDATE message SET unread = 0 WHERE contact = ? AND id = ? AND unread = 1"

    const val KEYS = "SELECT public, last_hour, due_seen FROM receive_key ORDER BY last_hour DESC LIMIT ${Limits.RECEIVE_KEYS}"
    const val KEY_INSERT = "INSERT INTO receive_key(public, last_hour, due_seen) VALUES(?, ?, NULL)"
    const val KEY_SEEN = "UPDATE receive_key SET due_seen = ? WHERE public = ?"
    const val KEY_DELETE = "DELETE FROM receive_key WHERE public = ?"

    const val MET = "SELECT id, time, via, differs FROM met ORDER BY id LIMIT 2048"
    const val MET_INSERT = "INSERT INTO met(time, via, differs) VALUES(?, ?, ?)"
    const val MET_EXPIRE = "DELETE FROM met WHERE time <= ? OR time > ?"
    const val MET_TRIM = "DELETE FROM met WHERE id < ?"
}

/** Opening state of an envelope (docs/ARCHITECTURE.md, section 2). */
internal object Opening {
    const val NOT_TRIED = 0
    const val NOT_FOR_US = 1
    const val UNKNOWN_SENDER = 2
    const val DELIVERED = 3

    /** For this user, but the memory of what was delivered is full: it waits. */
    const val WAITS = 4

    /** It did not open while the vault could not give one of the receive keys: it waits for that key. */
    const val NO_KEY = 5

    /** A remembered id from a displaced receipt whose envelope was never here. */
    const val RECEIPT_ONLY = 6
}

internal object Schema {
    const val VERSION = 4L

    /**
     * Creates the tables in a database that has none of this node, or checks that this version can use what it finds.
     * A file that is damaged or was written by a later version gives an exception and stays as it is.
     */
    fun open(db: Db) {
        val found = try {
            db.query(Sql.HAS_META) { it.long(0) }.single() > 0
        } catch (e: Exception) { throw IllegalStateException("The database cannot be read", e) }
        // What is deleted is overwritten in the file.
        db.query(Sql.SECURE_DELETE) { }
        if (!found) {
            db.transaction {
                Sql.SCHEMA.forEach { db.exec(it) }
                db.exec(Sql.META_SET, "schema", VERSION)
            }
            return
        }
        val version = try {
            db.query(Sql.META_GET, "schema") { if (it.isNull(0)) 0 else it.long(0) }.firstOrNull() ?: 0
        } catch (e: Exception) { throw IllegalStateException("The database cannot be read", e) }
        check(version <= VERSION) { "The database was written by a later version of DropNet ($version)" }
        if (version in 1L..3L) return db.transaction {
            // Previous releases reused the contact row. Its present code cannot identify an older message.
            db.exec(Sql.MESSAGE_ADD_CODE)
            if (version < 3) upgradeQueue(db, version)
            db.exec(Sql.META_SET, "schema", VERSION)
            Unit
        }
        check(version == VERSION) { "The database is not one of DropNet" }
    }

    private fun upgradeQueue(db: Db, version: Long) {
        if (version == 1L) db.exec(Sql.DUE_ADD_CONTACT)
        if (db.query(Sql.META_GET, "receipts") { it.long(0) }.firstOrNull() == 0L) {
            db.exec(Sql.DUE_CLEAR)
        } else {
            db.exec(Sql.DUE_BAD_SIZE, RECEIPT_BYTES)
            var after = ByteArray(0)
            while (true) {
                val page = db.query(Sql.DUE_PAGE, after) {
                    Triple(it.bytes(0), it.bytes(1), if (it.isNull(2)) null else it.long(2))
                }
                if (page.isEmpty()) break
                val senders = mutableMapOf<Long, ByteArray?>()
                for ((id, raw, saved) in page) {
                    // Version two kept the contact after text deletion, even across a key replacement.
                    val contact = if (version == 1L) db.query(Sql.DUE_OWNER, id) { it.long(0) }.firstOrNull() else saved
                    val sender = if (contact == null) null else senders.getOrPut(contact) {
                        db.contact(contact)?.contact?.key?.contactId
                    }
                    val receipt = try { Receipt(raw) } catch (_: IllegalArgumentException) { null }
                    if (sender == null || receipt == null || !receipt.id.bytes.contentEquals(id) ||
                        db.count(Sql.DELIVERED_HAS, sender, receipt.commit) == 0) db.exec(Sql.DUE_DELETE, id)
                    else if (version == 1L) db.exec(Sql.DUE_ASSIGN, contact, id)
                }
                after = page.last().first
            }
        }
    }
}

/** The clock of the day behind its highest value seen, and a clock for quotas that never goes back. */
internal class Clock(private val stats: Stats, private val wall: () -> Long, private val elapsed: () -> Long) {
    private var last = Long.MIN_VALUE

    fun now(): Long {
        val reading = GuardedClock.read(stats.mark, wall())
        stats.mark = reading.mark
        return reading.now
    }

    fun hour(): Long = now() / HOUR_MILLIS

    /** A high-water mark by itself cannot confirm that a private key or replay record is due for deletion. */
    fun confirmed(now: Long): Long = minOf(now, wall())

    /** The moment of [time] on the device's own clock, which may be behind [now]. */
    fun onWall(time: Long): Long = wall() + time - now()

    fun ticks(): Long {
        last = maxOf(last, elapsed())
        return last
    }
}

/** A complete encounter: when, by the clock of the day, with which neighbour, and whether its hour was 2 or more from ours. */
internal class Met(val time: Long, val via: String, val differs: Boolean) {
    /** Row number once it is written. */
    var row = -1L
}

/**
 * Counters of the test report (from the installation on), complete encounters of the last 24 hours, time of the last
 * one and highest time seen. They stay in memory and are written with the next change of content ([Recording]) or by
 * [flush]: the end of an encounter alone writes nothing, however many neighbours come and go.
 */
internal class Stats(private val db: Db) {
    private val values = NAMES.associateWithTo(LinkedHashMap()) { name -> db.query(Sql.META_GET, name) { it.long(0) }.firstOrNull() ?: 0L }
    private val changed = HashSet<String>()
    private val met = ArrayDeque(db.query(Sql.MET) { row -> Met(row.long(1), row.text(2), row.long(3) != 0L).also { it.row = row.long(0) } })
    private var fresh = false
    private var trim = false
    private var staged = emptyList<Pair<Met, Long>>()
    private var savedMark = db.query(Sql.META_GET, "clock") { it.long(0) }.firstOrNull()
    private var savedLast = db.query(Sql.META_GET, "last_encounter") { it.long(0) }.firstOrNull()

    /** Highest time seen on the clock of the day. */
    var mark: Long? = savedMark
    var lastEncounter: Long? = savedLast
        private set

    val dirty: Boolean get() = changed.isNotEmpty() || fresh || trim || mark != savedMark || lastEncounter != savedLast

    fun add(name: String, count: Int = 1) {
        if (count == 0) return
        values[name] = values.getValue(name) + count
        changed += name
    }

    fun all(): Map<String, Long> = LinkedHashMap(values)

    // An eviction can precede a failing message insert or a failed file batch.
    var evictions: Long
        get() = values.getValue("envelopes_evicted")
        set(value) {
            values["envelopes_evicted"] = value
            changed += "envelopes_evicted"
        }

    fun encounter(now: Long, via: String, differs: Boolean) {
        lastEncounter = now
        met.addLast(Met(now, via, differs))
        fresh = true
        if (met.size > MET_KEPT) trim = met.removeFirst().row >= 0 || trim
    }

    /** The complete encounters of the 24 hours before [now], oldest first. */
    fun day(now: Long): List<Met> {
        met.removeAll { it.time > now || now - it.time >= DAY_MILLIS }
        return met.toList()
    }

    /** Inside a transaction; [written] tells that it was committed. */
    fun write() {
        for (name in changed) db.exec(Sql.META_SET, name, values.getValue(name))
        if (mark != savedMark) db.exec(Sql.META_SET, "clock", mark)
        if (lastEncounter != savedLast) db.exec(Sql.META_SET, "last_encounter", lastEncounter)
        staged = met.filter { it.row < 0 }.map { it to db.insert(Sql.MET_INSERT, it.time, it.via, if (it.differs) 1 else 0) }
        mark?.let { db.exec(Sql.MET_EXPIRE, it - DAY_MILLIS, it) }
        if (trim) (met.firstOrNull { it.row >= 0 }?.row ?: staged.firstOrNull()?.second)?.let { db.exec(Sql.MET_TRIM, it) }
    }

    fun written() {
        changed.clear()
        for ((entry, row) in staged) entry.row = row
        staged = emptyList()
        fresh = false
        trim = false
        savedMark = mark
        savedLast = lastEncounter
    }

    /** Writes what is not written yet; a failure leaves it for the next time. */
    fun flush() {
        if (dirty) runCatching { db.transaction { write() } }.onSuccess { written() }
    }

    companion object {
        val NAMES = listOf("encounters_done", "encounters_broken", "envelopes_stored", "envelopes_known", "envelopes_refused",
            "envelopes_taken", "envelopes_evicted", "envelopes_expired", "messages_opened", "receipts_learned", "receipts_released")
        const val MET_KEPT = 2_048
        const val DAY_MILLIS = 24 * HOUR_MILLIS
    }
}

/** The database as the node uses it: a write that changes content takes the statistics along, in the same transaction. */
internal class Recording(private val db: Db, private val stats: Stats) : Db {
    private var depth = 0
    private var changed = false

    override fun exec(sql: String, vararg args: Any?): Int = write { db.exec(sql, *args).also { changed = changed || it > 0 } }

    override fun insert(sql: String, vararg args: Any?): Long = write { db.insert(sql, *args).also { changed = changed || it >= 0 } }

    override fun <T> query(sql: String, vararg args: Any?, row: (Db.Row) -> T): List<T> = db.query(sql, *args, row = row)

    override fun <T> transaction(block: () -> T): T = write(block)

    private fun <T> write(block: () -> T): T {
        if (depth > 0) return block()
        depth++
        changed = false
        val before = stats.evictions
        try {
            var taken = false
            val result = db.transaction {
                block().also {
                    taken = changed && stats.dirty
                    if (taken) stats.write()
                }
            }
            if (taken) stats.written()
            return result
        } catch (e: Exception) {
            if (stats.evictions != before) stats.evictions = before
            throw e
        } finally {
            depth--
        }
    }

    override fun close() = db.close()
}

/** A contact with the receive key it sent last. */
internal class Known(val contact: Contact, val receiveKey: ByteArray?, val receiveLast: Long)

internal fun Db.count(sql: String, vararg args: Any?): Int = query(sql, *args) { it.long(0) }.single().toInt()

/** A row that cannot be read as a contact is left out. */
internal fun known(row: Db.Row, start: Int = 0): Known? = runCatching {
    val pending = if (row.isNull(start + 5)) null else PublicIdentity(row.bytes(start + 5), row.bytes(start + 6))
    Known(Contact(row.long(start), row.text(start + 1), PublicIdentity(row.bytes(start + 2), row.bytes(start + 3)),
        ContactState.entries[row.long(start + 4).toInt()], pending),
        if (row.isNull(start + 7)) null else row.bytes(start + 7), if (row.isNull(start + 8)) 0 else row.long(start + 8))
}.getOrNull()

internal fun Db.contacts(): List<Known> = query(Sql.CONTACTS) { known(it) }.filterNotNull()
internal fun Db.contact(id: Long): Known? = query(Sql.CONTACT_BY_ID, id) { known(it) }.firstOrNull()
