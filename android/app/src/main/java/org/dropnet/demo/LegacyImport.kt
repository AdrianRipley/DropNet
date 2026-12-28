// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteDatabaseCorruptException
import org.dropnet.core.*
import java.io.File
import java.nio.ByteBuffer

/** The marker commits with the imported rows, so a crash before rename cannot duplicate history. */
internal object LegacyImport {
    fun archive(source: File) = File(source.parentFile, "dropnet-old.sqlite")

    /** The source might still be needed to retry an import. Only the renamed copy is disposable. */
    fun deleteArchive(source: File): Boolean {
        val old = archive(source)
        if (old.isFile) SQLiteDatabase.deleteDatabase(old)
        return !old.exists()
    }

    fun run(source: File, target: Db, node: NodeApi): Int {
        if (!source.exists()) return 0
        val backup = archive(source)
        check(!backup.exists())
        val skipped = target.transaction {
            target.exec("CREATE TABLE IF NOT EXISTS legacy_import(done INTEGER PRIMARY KEY)")
            if (target.query("SELECT done FROM legacy_import") { it.long(0) }.isNotEmpty()) return@transaction 0
            val missing = SQLiteDatabase.openDatabase(source.path, null, SQLiteDatabase.OPEN_READONLY,
                { throw SQLiteDatabaseCorruptException() }).use { read(it, node) }
            target.exec("INSERT INTO legacy_import VALUES(1)")
            missing
        }
        // Never separate an uncheckpointed database from its WAL.
        check(File(source.path + "-wal").length() == 0L)
        check(source.renameTo(backup))
        return skipped
    }

    private fun read(old: SQLiteDatabase, node: NodeApi): Int {
        val tables = old.rawQuery("SELECT name FROM sqlite_master WHERE type='table'", null).use {
            buildSet { while (it.moveToNext()) add(it.getString(0)) }
        }
        if ("contacts" !in tables) {
            check("own_sent" !in tables && "sealed_inbox" !in tables)
            return 0 // 0.5 only had plaintext.
        }
        val names = node.contacts().map { it.name }.toMutableList()
        val byRoute = mutableMapOf<ByteBuffer, Long>()
        old.rawQuery("SELECT petname, ed, x, rid, state, new_ed, new_x FROM contacts ORDER BY rowid", null).use { c ->
            while (c.moveToNext()) {
                val original = c.getString(0).trim()
                var name = original
                var index = 2
                while (names.any { ContactRules.sameName(it, name) }) {
                    val suffix = " (" + index++ + ")"
                    name = original.take(ContactRules.MAX_NAME - suffix.length)
                        .dropLastWhile { it.isHighSurrogate() }.trimEnd() + suffix
                }
                names.add(name)
                val key = PublicIdentity(c.getBlob(1), c.getBlob(2))
                val route = c.getBlob(3)
                check(route.contentEquals(key.contactId))
                val state = ContactState.entries[c.getInt(4)]
                val pinned = node.addContact(name, key.contactCode(), state != ContactState.PENDING)
                check(pinned.result == AddResult.ADDED || pinned.result == AddResult.UNCHANGED)
                val contact = checkNotNull(pinned.contact)
                check(contact.key == key)
                if (state == ContactState.KEY_CHANGED) {
                    val pending = PublicIdentity(c.getBlob(5), c.getBlob(6))
                    val changed = node.addContact(name, pending.contactCode(), false)
                    check(changed.contact?.id == contact.id && changed.contact?.pendingKey == pending)
                }
                byRoute[ByteBuffer.wrap(route)] = contact.id
            }
        }
        var skipped = 0
        fun history(table: String, columns: String, mine: Boolean) {
            if (table !in tables) return
            old.rawQuery("SELECT $columns FROM $table ORDER BY seq", null).use { c ->
                while (c.moveToNext()) {
                    // Names can be reused after a contact is removed. Never assign by name.
                    val id = byRoute[ByteBuffer.wrap(c.getBlob(0))]
                    if (id == null) skipped++ else node.archive(id, c.getString(1), c.getLong(2), c.getLong(3), mine)
                }
            }
        }
        history("sealed_inbox", "sender, text, created, received", false)
        history("own_sent", "rid, text, created, created", true)
        return skipped
    }
}
