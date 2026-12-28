// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.database.sqlite.SQLiteDatabase
import org.dropnet.core.Node

/** The node on the phone's own SQLite: what the JVM tests cannot see. */
object NodeCheck {
    fun run(test: SelfTestInstrumentation) {
        database(test)
    }

    private fun database(test: SelfTestInstrumentation) {
        val file = test.targetContext.getDatabasePath("check-${System.nanoTime()}.sqlite")
        file.parentFile!!.mkdirs()
        try {
            AndroidDb(SQLiteDatabase.openOrCreateDatabase(file, null)).use { db ->
                db.exec("CREATE TABLE t(a INTEGER PRIMARY KEY, b BLOB, c TEXT)")
                val blob = byteArrayOf(0, -1, 5)
                check(db.insert("INSERT INTO t(b, c) VALUES(?, ?)", blob, "è") == 1L)
                check(db.insert("INSERT OR IGNORE INTO t(a) VALUES(?)", 1) == -1L)
                check(db.query("SELECT a, b, c, NULL FROM t WHERE b = ? AND a = ?", blob, 1L) {
                    it.long(0) == 1L && it.bytes(1).contentEquals(blob) && it.text(2) == "è" && it.isNull(3)
                } == listOf(true))
                runCatching { db.transaction { db.exec("DELETE FROM t"); db.transaction { error("stop") } } }
                check(db.query("SELECT count(*) FROM t") { it.long(0) } == listOf(1L))
                check(db.exec("UPDATE t SET c = ?", null) == 1)

                // Exercise the private queue upgrade with the platform's typed bindings and transactional DDL.
                fun open() = Node(db, null, AndroidVault(test.targetContext), System::currentTimeMillis, { 0L })
                open().close()
                db.exec("DROP TABLE due")
                db.exec("CREATE TABLE due(id BLOB PRIMARY KEY NOT NULL, raw BLOB NOT NULL, expires INTEGER NOT NULL, release_at INTEGER NOT NULL)")
                db.exec("UPDATE meta SET value = 1 WHERE name = 'schema'")
                val id = ByteArray(16)
                db.insert("INSERT INTO due VALUES(?, ?, 9, 8)", id, blob)
                db.insert("INSERT INTO contact(name, ed, x, state) VALUES('test', ?, ?, 1)", blob, blob)
                db.insert("INSERT INTO message(contact, mine, body, created, received, expires, envelope, state, taken, unread, unsupported) " +
                    "VALUES(1, 0, ?, 1, 1, 9, ?, 0, 0, 0, 0)", blob, id)
                val node = open()
                check(db.query("SELECT contact FROM due") { it.long(0) } == listOf(1L))
                node.receipts = false
                check(db.query("SELECT count(*) FROM due") { it.long(0) } == listOf(0L))
                node.close()
            }
        } finally { SQLiteDatabase.deleteDatabase(file) }
    }
}
