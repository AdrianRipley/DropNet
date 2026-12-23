// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * The few SQLite operations the node needs, so that the same node runs on Android and in JVM tests. One thread.
 * Arguments are Long, Int, String, ByteArray or null. Android 8 has SQLite 3.18: no upsert, no window functions,
 * no RETURNING, no DROP COLUMN.
 */
interface Db : AutoCloseable {
    /** Returns the number of rows changed. */
    fun exec(sql: String, vararg args: Any?): Int

    /** Returns the row number of the new row, or -1 if INSERT OR IGNORE added nothing. */
    fun insert(sql: String, vararg args: Any?): Long
    fun <T> query(sql: String, vararg args: Any?, row: (Row) -> T): List<T>

    /** Everything inside is undone if [block] throws; a nested call joins the outer transaction. */
    fun <T> transaction(block: () -> T): T

    interface Row {
        fun isNull(column: Int): Boolean
        fun long(column: Int): Long
        fun text(column: Int): String
        fun bytes(column: Int): ByteArray
    }
}
