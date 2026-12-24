// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.lang.reflect.Modifier
import java.sql.DriverManager
import java.sql.PreparedStatement
import java.sql.ResultSet
import java.util.Random

internal const val HOUR = 494_000L

internal fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

/** One `[name]` of a vector file with its `key=value` lines in order. */
internal class Section(val name: String, val pairs: List<Pair<String, String>>) {
    operator fun get(key: String) = pairs.first { it.first == key }.second
    fun find(key: String) = pairs.firstOrNull { it.first == key }?.second
}

internal fun sections(name: String): List<Section> {
    val out = ArrayList<Pair<String, ArrayList<Pair<String, String>>>>()
    for (line in vectorLines(name)) {
        if (line.startsWith("[")) out += line.substring(1, line.length - 1) to ArrayList()
        else out.last().second += line.substringBefore('=') to line.substringAfter('=')
    }
    return out.map { Section(it.first, it.second) }
}

/** The statements of [Sql]: the only ones the node may give to the database. */
internal val statements: Set<String> = Sql.SCHEMA.toSet() + Sql::class.java.declaredFields
    .filter { Modifier.isStatic(it.modifiers) && it.type == String::class.java }
    .map { it.isAccessible = true; it.get(null) as String }.filter { ' ' in it }

/** The node's database on sqlite-jdbc. [failing] makes chosen statements fail, as a full or broken disk would. */
internal class JdbcDb(path: String = ":memory:") : Db {
    private val connection = DriverManager.getConnection("jdbc:sqlite:$path")
    private var depth = 0
    var failing: (String) -> Boolean = { false }

    /** Statements that may change the database, counted, and every statement in order while [seen] is a list. */
    var writes = 0
    var seen: MutableList<String>? = null

    private fun <T> run(sql: String, args: Array<out Any?>, block: (PreparedStatement) -> T): T {
        check(sql in statements) { "A statement that is not in Sql: $sql" }
        check(depth == 0 || !sql.startsWith("PRAGMA")) { "PRAGMA inside a transaction" }
        seen?.add(sql)
        if (!sql.startsWith("SELECT") && !sql.startsWith("PRAGMA")) writes++
        if (failing(sql)) throw java.sql.SQLException("disk I/O error (test)")
        return connection.prepareStatement(sql).use { statement ->
            args.forEachIndexed { i, value ->
                when (value) {
                    null -> statement.setNull(i + 1, java.sql.Types.NULL)
                    is Long -> statement.setLong(i + 1, value)
                    is Int -> statement.setLong(i + 1, value.toLong())
                    is String -> statement.setString(i + 1, value)
                    is ByteArray -> statement.setBytes(i + 1, value)
                    else -> throw IllegalArgumentException("Unsupported argument ${value.javaClass.name}")
                }
            }
            block(statement)
        }
    }

    override fun exec(sql: String, vararg args: Any?): Int = run(sql, args) { it.executeUpdate() }

    override fun insert(sql: String, vararg args: Any?): Long = run(sql, args) {
        if (it.executeUpdate() == 0) -1 else connection.createStatement().use { s -> s.executeQuery("SELECT last_insert_rowid()").getLong(1) }
    }

    override fun <T> query(sql: String, vararg args: Any?, row: (Db.Row) -> T): List<T> = run(sql, args) {
        val rows = it.executeQuery()
        val view = View(rows)
        buildList { while (rows.next()) add(row(view)) }
    }

    override fun <T> transaction(block: () -> T): T {
        if (depth > 0) return block()
        connection.autoCommit = false
        depth++
        try {
            return block().also { connection.commit() }
        } catch (e: Throwable) {
            connection.rollback()
            throw e
        } finally {
            depth--
            connection.autoCommit = true
        }
    }

    /** For tests that look at or damage what is stored; not checked against [Sql]. */
    fun raw(sql: String): List<List<Any?>> = connection.createStatement().use { statement ->
        if (!statement.execute(sql)) return emptyList()
        val rows = statement.resultSet
        buildList { while (rows.next()) add((1..rows.metaData.columnCount).map { rows.getObject(it) }) }
    }

    override fun close() = connection.close()

    private class View(private val rows: ResultSet) : Db.Row {
        override fun isNull(column: Int) = rows.getObject(column + 1) == null
        override fun long(column: Int) = rows.getLong(column + 1)
        override fun text(column: Int): String = rows.getString(column + 1)
        override fun bytes(column: Int): ByteArray = rows.getBytes(column + 1)
    }
}

internal class MemoryVault : KeyVault {
    val secrets = HashMap<String, ByteArray>()
    val deleted = ArrayList<String>()

    /** The system can refuse to read a key for a while. */
    var failing = false
    override fun save(name: String, secret: ByteArray) {
        check(!failing) { "The vault cannot be written now" }
        secrets[name] = secret.copyOf()
    }
    override fun load(name: String): ByteArray? {
        check(!failing) { "The vault cannot be read now" }
        return secrets[name]?.copyOf()
    }
    override fun delete(name: String) {
        if (secrets.remove(name) != null) deleted += name
    }
}

/** An envelope that nobody can open: enough for everything that carriers do. */
internal fun fakeEnvelope(random: Random, token: ByteArray, expires: Long = HOUR + 72, size: Int = ENVELOPE_SIZES[0]): Envelope =
    Envelope(byteArrayOf(ENVELOPE.toByte()) + commitOf(token) + bytesOf(expires, 4) + ByteArray(size - HEADER_BYTES).also(random::nextBytes))

internal fun items(random: Random, count: Int, expires: () -> Long = { HOUR + 72 }): List<Pair<Envelope, Receipt>> = List(count) {
    val token = ByteArray(16).also(random::nextBytes)
    fakeEnvelope(random, token, expires()).let { it to it.receipt(token) }
}

/** A node kept in memory, without policy, for tests of the encounter engine. [space]: envelopes it still stores. */
internal open class MemoryCarrier(var space: Int = Int.MAX_VALUE) : Carrier {
    val envelopes = HashMap<Id, Envelope>()
    val receipts = HashMap<Id, Receipt>()
    val remembered = HashMap<Id, Long>()
    val considered = ArrayList<Id>()
    val takenIds = ArrayList<Id>()

    fun add(envelope: Envelope) { envelopes[envelope.id] = envelope }
    fun remember(envelope: Envelope) { remembered[envelope.id] = envelope.expires }
    fun close(receipt: Receipt) {
        receipts[receipt.id] = receipt
        envelopes.remove(receipt.id)
        remembered.remove(receipt.id)
    }

    fun ids(): Map<Id, Pair<Int, Long>> = remembered.mapValues { ENVELOPE to it.value } + envelopes.mapValues { ENVELOPE to it.value.expires } +
        receipts.mapValues { RECEIPT to it.value.expires }

    override fun inventory() = ids().map { Entry(it.key, it.value.first, it.value.second) }
    override fun envelope(id: Id) = envelopes[id]
    override fun receipt(id: Id) = receipts[id]
    override fun choose(ids: List<Id>, count: Int) = ids.sorted().take(count)
    override fun admit(envelope: Envelope): Int {
        if (envelope.id in ids()) return KNOWN
        if (space == 0) return REFUSED
        space--
        add(envelope)
        return STORED
    }
    override fun consider(envelope: Envelope) { considered += envelope.id }
    override fun learn(receipts: List<Receipt>) = receipts.forEach(::close)
    override fun taken(id: Id) { takenIds += id }
}

/** Carries frames between two engines, one at a time in random order. Returns the frames delivered with their side. */
internal fun run(a: Encounter, b: Encounter, random: Random = Random(0), now: Long = 0): List<Pair<Char, ByteArray>> {
    a.start(now)
    b.start(now)
    val log = ArrayList<Pair<Char, ByteArray>>()
    repeat(100_000) {
        val ready = listOf(a, b).filter { it.ready }
        if (ready.isEmpty()) return log
        val side = ready[random.nextInt(ready.size)]
        val frame = side.poll(now)!!
        log += (if (side.initiator) 'I' else 'R') to frame
        (if (side === a) b else a).receive(frame, now)
        if (listOf(a, b).any { it.closed != null && it.closed != "done" }) return log
    }
    return log
}

/** The clocks of a test: every peer reads them, each with its own shift of the clock of the day. */
internal class Time(var wall: Long = HOUR * HOUR_MILLIS + 600_000, var elapsed: Long = 50_000) {
    fun advance(millis: Long) {
        wall += millis
        elapsed += millis
    }
}

/** A whole node in memory with its database, its vault and what it told the interface. */
internal class Peer(val name: String, private val time: Time, val identity: LocalIdentity? = testIdentity(name),
                    val db: JdbcDb = JdbcDb(), val vault: MemoryVault = MemoryVault()) {
    var shift = 0L
    val changes = ArrayList<Change>()
    var node = start()
        private set

    private fun start() = Node(db, identity, vault, { time.wall + shift }, { time.elapsed }).also {
        it.random = Random(name.hashCode().toLong())
        it.onChange = { change -> changes += change }
    }

    /** The program ends, with or without closing the node, and starts again on the same database. */
    fun restart(close: Boolean = true) {
        if (close) node.close()
        node = start()
    }

    fun code() = node.me!!.contactCode()
    fun knows(other: Peer, inPerson: Boolean = true): Long = node.addContact(other.name, other.code(), inPerson).contact!!.id
    fun count(table: String, where: String = "1 = 1") = (db.raw("SELECT count(*) FROM $table WHERE $where")[0][0] as Number).toInt()
    fun texts(contact: Long) = node.messages(contact, 1_000).map { it.text }
    fun states(contact: Long) = node.messages(contact, 1_000).associate { it.text to it.state }
    fun hello(): Frame.Hello {
        val session = node.open(true, "probe", LinkKind.BLUETOOTH)!!
        session.start()
        return (Frame.decode(session.poll()!!) as Frame.Hello).also { session.end() }
    }

    /** What must hold whatever a neighbour or a file did. */
    fun assertConsistent() {
        val held = db.raw("SELECT id, raw, expires, held FROM envelope")
        val receipts = db.raw("SELECT id, raw, expires FROM receipt")
        for ((id, raw, expires, kept) in held) if (kept == 1) {
            val envelope = Envelope(raw as ByteArray)
            check(envelope.id == Id(id as ByteArray) && envelope.expires == (expires as Number).toLong()) { "envelope row" }
        } else check(raw == null) { "remembered id with bytes" }
        for ((id, raw, expires) in receipts) {
            val receipt = Receipt(raw as ByteArray)
            check(receipt.id == Id(id as ByteArray) && receipt.expires == (expires as Number).toLong()) { "receipt row" }
        }
        val ids = held.map { Id(it[0] as ByteArray) }
        check(ids.none { id -> receipts.any { Id(it[0] as ByteArray) == id } }) { "envelope and receipt of the same id" }
        check(held.count { it[3] == 1 } <= Limits.CARRIED && held.count { it[3] == 0 } <= Limits.OTHER_IDS &&
            receipts.size <= Limits.RECEIPTS) { "more than the limits" }
        check(node.hold.inventory().map { it.id }.toSet() == (ids + receipts.map { Id(it[0] as ByteArray) }).toSet()) { "inventory" }
        check(count("message", "mine = 0 AND envelope IS NOT NULL AND expires > ${node.clock.now()}") <= count("delivered")) { "delivered" }
        check(db.raw("SELECT count(*) FROM message WHERE mine = 1 AND state = 1 AND envelope NOT IN (SELECT id FROM envelope WHERE held = 1) " +
            "AND expires > ${(node.clock.hour() + 1) * HOUR_MILLIS}")[0][0] == 0) { "own message on its way without envelope" }
    }
}

/** How two sessions talked: the frames in the order in which they were delivered, and what each side made of it. */
internal class Meeting(val log: List<Pair<Char, ByteArray>>, val closed: Pair<String?, String?>,
                       val outcomes: Pair<Session.Outcome, Session.Outcome>) {
    fun frames(side: Char) = log.filter { it.first == side }.map { hex(it.second) }
    fun acks(side: Char) = log.filter { it.first == side && it.second[0].toInt() == 7 }.map { it.second.last().toInt() }
}

/**
 * [a] meets [b] as initiator, one frame from each side in turn. [onFrame] sees every frame before it is delivered and may
 * replace it or, with null, cut the link there.
 */
internal fun meet(a: Peer, b: Peer, kind: LinkKind = LinkKind.BLUETOOTH, onFrame: (Char, ByteArray) -> ByteArray? = { _, frame -> frame }): Meeting {
    val i = a.node.open(true, b.name, kind)!!
    val r = b.node.open(false, a.name, kind)!!
    val log = ArrayList<Pair<Char, ByteArray>>()
    i.start()
    r.start()
    pump@ while (log.size < 100_000) {
        var quiet = true
        for ((side, from, to) in listOf(Triple('I', i, r), Triple('R', r, i))) {
            val frame = from.poll() ?: continue
            val delivered = onFrame(side, frame) ?: break@pump
            log += side to delivered
            to.received(delivered)
            i.tick()
            r.tick()
            quiet = false
        }
        if (quiet) break
    }
    val closed = i.closed to r.closed
    return Meeting(log, closed, i.end() to r.end())
}

internal fun dropFile(items: List<ByteArray>): ByteArray = FILE_MAGIC + items.fold(ByteArray(0)) { all, raw -> all + DropFile.item(raw) }
