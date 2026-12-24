// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.database.Cursor
import android.database.sqlite.SQLiteCursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteProgram
import org.dropnet.core.Db

/** The node's database operations on Android's SQLite. */
class AndroidDb(private val db: SQLiteDatabase) : Db {
    override fun exec(sql: String, vararg args: Any?): Int =
        db.compileStatement(sql).use { it.bindAll(args); it.executeUpdateDelete() }

    override fun insert(sql: String, vararg args: Any?): Long =
        db.compileStatement(sql).use { it.bindAll(args); it.executeInsert() }

    // rawQuery binds only text; the cursor factory gives access to the typed bindings.
    override fun <T> query(sql: String, vararg args: Any?, row: (Db.Row) -> T): List<T> =
        db.rawQueryWithFactory({ _, driver, table, query -> query.bindAll(args); SQLiteCursor(driver, table, query) },
            sql, null, "").use { cursor ->
            val view = View(cursor)
            buildList { while (cursor.moveToNext()) add(row(view)) }
        }

    override fun <T> transaction(block: () -> T): T {
        db.beginTransaction()
        try { return block().also { db.setTransactionSuccessful() } } finally { db.endTransaction() }
    }

    override fun close() = db.close()

    private fun SQLiteProgram.bindAll(args: Array<out Any?>) = args.forEachIndexed { index, value ->
        when (value) {
            null -> bindNull(index + 1)
            is Long -> bindLong(index + 1, value)
            is Int -> bindLong(index + 1, value.toLong())
            is String -> bindString(index + 1, value)
            is ByteArray -> bindBlob(index + 1, value)
            else -> throw IllegalArgumentException("Unsupported argument ${value.javaClass.name}")
        }
    }

    private class View(private val cursor: Cursor) : Db.Row {
        override fun isNull(column: Int) = cursor.isNull(column)
        override fun long(column: Int) = cursor.getLong(column)
        override fun text(column: Int): String = cursor.getString(column)
        override fun bytes(column: Int): ByteArray = cursor.getBlob(column)
    }
}
