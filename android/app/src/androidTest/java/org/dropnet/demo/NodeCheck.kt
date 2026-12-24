// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.database.sqlite.SQLiteDatabase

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
            }
        } finally { SQLiteDatabase.deleteDatabase(file) }
    }
}
