// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.io.File

/**
 * Android 8 has SQLite 3.18 and the tests run on a much newer one, which accepts what the old one does not know. So
 * every statement of the node is read word by word: only words on a list that SQLite 3.18 understands may appear,
 * together with a few rules of form. [JdbcDb] refuses any statement that is not in [Sql], and the sources are searched
 * for statements written elsewhere.
 */
class SqlTest {
    private val keywords = ("SELECT FROM WHERE AND OR NOT NULL INSERT INTO VALUES REPLACE IGNORE UPDATE SET DELETE CREATE TABLE INDEX ON " +
        "PRIMARY KEY AUTOINCREMENT UNIQUE INTEGER TEXT BLOB ORDER BY DESC LIMIT GROUP UNION ALL LEFT JOIN AS").split(" ").toSet()

    /** These two answer with a row and take no part in the examination of words: their text is fixed here. */
    private val pragmas = setOf("PRAGMA secure_delete = ON", "PRAGMA wal_checkpoint(TRUNCATE)")
    private val functions = setOf("count", "sum", "min", "max", "length", "ifnull")
    private val tables = setOf("meta", "envelope", "receipt", "due", "delivered", "contact", "message", "receive_key", "met", "sqlite_master")
    private val names = tables + ("envelope_held envelope_opened message_contact name value id raw expires own via arrived opened held had " +
        "release_at until sender commitment ed x state pending_ed pending_x receive_last mine body created received secret taken unread " +
        "unsupported current_code public last_hour due_seen time differs type seen c").split(" ")
    private val token = Regex("""'[^']*'|[A-Za-z_][A-Za-z_0-9]*|[0-9]+|<=|>=|[.(),=<>+*?]|\s+""")

    /** Null if SQLite 3.18 on Android runs [sql] and it cannot return rows without bound; otherwise what is wrong. */
    private fun fault(sql: String): String? {
        if (sql in pragmas) return null
        // SQLite 3.18 supports adding a nullable column, not dropping or renaming one.
        if (sql == "ALTER TABLE due ADD COLUMN contact INTEGER" || sql == "ALTER TABLE message ADD COLUMN current_code INTEGER") return null
        val tokens = ArrayList<String>()
        var at = 0
        while (at < sql.length) {
            val match = token.matchAt(sql, at) ?: return "character '${sql[at]}'"
            if (match.value.isNotBlank()) tokens += match.value
            at = match.range.last + 1
        }
        for ((i, word) in tokens.withIndex()) {
            if (!word[0].isLetter() && word[0] != '_') continue
            if (word !in keywords && word !in functions && word !in names) return "word $word"
            val called = tokens.getOrNull(i + 1) == "("
            // A key of two columns is written `PRIMARY KEY(a, b)`.
            val key = word == "KEY" && tokens.getOrNull(i - 1) == "PRIMARY"
            if (word in functions != called && word !in tables && word !in setOf("VALUES", "SELECT", "AND") && !key) return "use of $word"
        }
        val verb = tokens.first()
        // UPDATE FROM came with 3.33; ORDER BY and LIMIT on UPDATE and DELETE are not compiled into Android.
        if (verb in setOf("UPDATE", "DELETE") && tokens.drop(2).any { it in setOf("FROM", "LIMIT", "ORDER", "SELECT") }) return "form of $verb"
        if (verb == "SELECT" && !bounded(sql, tokens)) return "rows without bound"
        return null
    }

    /** One row by its key, one row of totals, or a LIMIT. */
    private fun bounded(sql: String, tokens: List<String>) = "LIMIT" in tokens || " WHERE id = ?" in sql || sql.endsWith(" WHERE name = ?") ||
        "GROUP" !in tokens && tokens.getOrNull(2) == "(" && (tokens[1] in functions || tokens[1] == "(") ||
        sql == Sql.HOLDINGS  // one row for each neighbour of at most 2,048 envelopes held

    @Test fun everyStatementIsOneThatAndroid8Understands() {
        assertTrue(statements.size > 70)
        assertEquals(emptyList<String>(), statements.mapNotNull { sql -> fault(sql)?.let { "$it: $sql" } })
    }

    @Test fun theExaminationSeesWhatAndroid8DoesNotKnow() {
        val newer = listOf(
            "INSERT INTO meta(name, value) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
            "INSERT INTO meta(name, value) VALUES(?, ?) ON CONFLICT DO NOTHING",
            "DELETE FROM due WHERE id = ? RETURNING raw",
            "SELECT id, row_number() OVER (ORDER BY id) FROM envelope LIMIT 1",
            "ALTER TABLE message DROP COLUMN secret",
            "ALTER TABLE message RENAME COLUMN body TO text",
            "UPDATE message SET state = contact.state FROM contact WHERE contact.id = message.contact",
            "UPDATE message SET state = (SELECT state FROM contact) WHERE id = ?",
            "CREATE TABLE other(id INTEGER) STRICT",
            "SELECT floor(expires) FROM envelope LIMIT 1",
            "SELECT id FROM envelope WHERE held IS TRUE LIMIT 1",
            "SELECT iif(held, 1, 2) FROM envelope LIMIT 1",
            "SELECT id FROM envelope ORDER BY expires NULLS LAST LIMIT 1",
            "SELECT count(*) FILTER (WHERE held = 1) FROM envelope",
            "DELETE FROM envelope WHERE held = 0 LIMIT 5",
            "SELECT raw -> 1 FROM envelope LIMIT 1",
            "SELECT id FROM envelope",
            "SELECT id FROM envelope WHERE held = 1",
            "SELECT via, count(*) FROM envelope GROUP BY via",
            "SELECT max FROM envelope LIMIT 1",
            "PRAGMA journal_mode = WAL",
            "PRAGMA wal_checkpoint(FULL)",
            "PRAGMA secure_delete = OFF",
            "SELECT KEY(id) FROM envelope LIMIT 1",
        )
        assertEquals(emptyList<String>(), newer.filter { fault(it) == null })
    }

    @Test fun noStatementIsWrittenOutsideSql() {
        val sources = File("src/main/kotlin/org/dropnet/core").listFiles { file -> file.name.endsWith(".kt") }!!
        assertTrue(sources.size > 15)
        val written = Regex(""""(SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|PRAGMA|REPLACE|WITH|VACUUM|ATTACH|BEGIN) """)
        assertEquals(listOf("Store.kt"), sources.filter { written.containsMatchIn(it.readText()) }.map { it.name })
        assertEquals(pragmas, setOf(Sql.SECURE_DELETE, Sql.CHECKPOINT))
        assertEquals(pragmas, statements.filter { it.startsWith("PRAGMA") }.toSet())
        // The tests give the node a database that refuses anything else.
        val db = JdbcDb()
        try {
            db.exec("DELETE FROM meta")
            fail()
        } catch (expected: IllegalStateException) {
        }
    }
}
