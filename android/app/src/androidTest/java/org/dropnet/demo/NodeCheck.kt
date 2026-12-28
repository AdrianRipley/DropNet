// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.database.sqlite.SQLiteDatabase
import org.dropnet.core.LocalIdentity
import org.dropnet.core.Node
import java.security.MessageDigest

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
                db.exec("DROP TABLE message")
                db.exec("CREATE TABLE message(id INTEGER PRIMARY KEY AUTOINCREMENT, contact INTEGER NOT NULL, mine INTEGER NOT NULL, " +
                    "body BLOB NOT NULL, created INTEGER NOT NULL, received INTEGER NOT NULL, expires INTEGER NOT NULL, " +
                    "envelope BLOB UNIQUE, secret BLOB, state INTEGER NOT NULL, taken INTEGER NOT NULL, unread INTEGER NOT NULL, " +
                    "unsupported INTEGER NOT NULL)")
                db.exec("DROP TABLE due")
                db.exec("CREATE TABLE due(id BLOB PRIMARY KEY NOT NULL, raw BLOB NOT NULL, expires INTEGER NOT NULL, release_at INTEGER NOT NULL)")
                db.exec("UPDATE meta SET value = 1 WHERE name = 'schema'")
                // Only a confirmation whose sender and commitment are both known survives. The other one is an orphan.
                val key = LocalIdentity.generate().public
                val token = ByteArray(16) { 7 }
                val expires = byteArrayOf(0, 0, 0, 9)
                val bodyHash = ByteArray(32) { 5 }
                val commit = digest("DropNet/ack/4".toByteArray(), token)
                val id = digest("DropNet/id/4".toByteArray(), byteArrayOf(0xD4.toByte()), commit, expires, bodyHash)
                val receipt = byteArrayOf(0xA4.toByte()) + expires + bodyHash + token
                db.insert("INSERT INTO due VALUES(?, ?, 9, 8)", id, receipt)
                db.insert("INSERT INTO due VALUES(?, ?, 9, 8)", ByteArray(16), receipt)
                db.insert("INSERT INTO contact(name, ed, x, state) VALUES('test', ?, ?, 1)", key.ed, key.x)
                db.insert("INSERT INTO delivered(sender, commitment, until) VALUES(?, ?, 9)", key.contactId, commit)
                db.insert("INSERT INTO message(contact, mine, body, created, received, expires, envelope, state, taken, unread, unsupported) " +
                    "VALUES(1, 0, ?, 1, 1, 9, ?, 0, 0, 0, 0)", blob, id)
                val node = open()
                check(db.query("SELECT contact, id FROM due") { it.long(0) == 1L && it.bytes(1).contentEquals(id) } == listOf(true))
                check(node.messages(1, 1).single().currentCode == null)
                node.receipts = false
                check(db.query("SELECT count(*) FROM due") { it.long(0) } == listOf(0L))
                node.close()
            }
        } finally { SQLiteDatabase.deleteDatabase(file) }
    }

    private fun digest(vararg parts: ByteArray) = MessageDigest.getInstance("SHA-256").run {
        parts.forEach(::update)
        digest().copyOf(16)
    }
}
