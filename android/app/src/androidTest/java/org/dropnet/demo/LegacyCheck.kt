// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import org.dropnet.core.*
import java.io.File
import java.lang.reflect.Proxy

internal object LegacyCheck {
    // The proxy for NodeApi.archive wraps undeclared checked exceptions.
    private class InterruptedImport : RuntimeException()

    fun run(context: Context) {
        val dir = File(context.cacheDir, "migration-${System.nanoTime()}")
        check(dir.mkdir())
        val source = File(dir, "dropnet.sqlite")
        val backup = File(dir, "dropnet-old.sqlite")
        val key = LocalIdentity.generate().public
        val next = LocalIdentity.generate().public
        val pending = LocalIdentity.generate().public
        try {
            SQLiteDatabase.openOrCreateDatabase(source, null).use {
                it.execSQL("CREATE TABLE contacts(petname TEXT, ed BLOB, x BLOB, rid BLOB, state INTEGER, new_ed BLOB, new_x BLOB)")
                it.execSQL("INSERT INTO contacts VALUES('Team', ?, ?, ?, 2, ?, ?)", arrayOf(key.ed, key.x, key.contactId, next.ed, next.x))
                it.execSQL("INSERT INTO contacts VALUES('team', ?, ?, ?, 0, NULL, NULL)", arrayOf(pending.ed, pending.x, pending.contactId))
                it.execSQL("CREATE TABLE sealed_inbox(seq INTEGER, sender BLOB, created INTEGER, received INTEGER, text TEXT)")
                it.execSQL("INSERT INTO sealed_inbox VALUES(1, ?, 10, 20, 'incoming')", arrayOf(key.contactId))
                it.execSQL("INSERT INTO sealed_inbox VALUES(2, ?, 15, 21, 'second')", arrayOf(pending.contactId))
                it.execSQL("CREATE TABLE own_sent(seq INTEGER, petname TEXT, rid BLOB, created INTEGER, text TEXT)")
                it.execSQL("INSERT INTO own_sent VALUES(1, 'Team', ?, 30, 'outgoing')", arrayOf(key.contactId))
                it.execSQL("INSERT INTO own_sent VALUES(2, 'Team', ?, 40, 'other')", arrayOf(ByteArray(16)))
                it.execSQL("CREATE TABLE inbox(seq INTEGER, body TEXT)")
                it.execSQL("INSERT INTO inbox VALUES(1, 'plain')")
            }
            AndroidDb(SQLiteDatabase.create(null)).use { db ->
                db.exec("CREATE TABLE history(contact INTEGER, text TEXT, created INTEGER, received INTEGER, mine INTEGER)")
                val contacts = mutableMapOf<String, Contact>()
                var cut = 0
                var writes = 0
                fun interrupt() { if (++writes == cut) throw InterruptedImport() }
                val interrupted = object : Db by db {
                    override fun exec(sql: String, vararg args: Any?) = db.exec(sql, *args).also { interrupt() }
                    override fun <T> transaction(block: () -> T) = db.transaction(block).also {
                        check(it == 1)
                        interrupt()
                    }
                }
                val node = Proxy.newProxyInstance(NodeApi::class.java.classLoader, arrayOf(NodeApi::class.java)) { _, method, args ->
                    when (method.name) {
                        "contacts" -> contacts.values.toList()
                        "addContact" -> {
                            val name = args[0] as String
                            val incoming = PublicIdentity.parse(args[1] as String)
                            val result = ContactRules.add(contacts.values.toList(), name, incoming, null, args[2] as Boolean)
                            result.write?.let {
                                contacts[name] = Contact(if (name == "Team") 1 else 2, name, it.key, it.state, it.pendingKey)
                            }
                            Added(result.result, contacts[name])
                        }
                        "archive" -> {
                            interrupted.exec("INSERT INTO history VALUES(?,?,?,?,?)", args[0], args[1], args[2], args[3], if (args[4] == true) 1 else 0)
                            null
                        }
                        else -> error(method.name)
                    }
                } as NodeApi
                // Create the marker table, write three history rows, insert the marker, commit.
                for (step in 1..6) {
                    cut = step
                    writes = 0
                    contacts.clear()
                    try {
                        LegacyImport.run(source, interrupted, node)
                        error("Import did not stop after write $step")
                    } catch (_: InterruptedImport) {
                        check(writes == step)
                    }
                    check(source.exists() && !backup.exists())
                    check(LegacyImport.deleteArchive(source) && source.exists())
                    val rows = db.query("SELECT COUNT(*) FROM history") { it.long(0) }.single()
                    check(rows == if (step < 6) 0L else 3L)
                }
                check(LegacyImport.run(source, db, node) == 0)
                check(!source.exists() && backup.exists())
                check(contacts["Team"]!!.state == ContactState.KEY_CHANGED && contacts["Team"]!!.pendingKey == next)
                check(contacts["team (2)"]!!.state == ContactState.PENDING)
                check(contacts.size == 2 && contacts["team (2)"]!!.key == pending)
                val restored = node.addContact("Team", key.contactCode(), false)
                check(restored.contact?.state == ContactState.KEY_CHANGED && restored.contact?.shownKey == key)
                check(backup.renameTo(source))
                LegacyImport.run(source, db, node)
                check(db.query("SELECT * FROM history ORDER BY created") {
                    listOf(it.long(0), it.text(1), it.long(2), it.long(3), it.long(4))
                } == listOf(listOf(1L, "incoming", 10L, 20L, 0L),
                    listOf(2L, "second", 15L, 21L, 0L), listOf(1L, "outgoing", 30L, 30L, 1L)))
                check(LegacyImport.archive(source) == backup && backup.isFile)
                check(LegacyImport.deleteArchive(source) && !backup.exists())
                check(db.query("SELECT COUNT(*) FROM history") { it.long(0) }.single() == 3L)
                db.exec("DROP TABLE legacy_import")
                SQLiteDatabase.openOrCreateDatabase(source, null).use {
                    it.execSQL("CREATE TABLE inbox(seq INTEGER, body TEXT)")
                    it.execSQL("INSERT INTO inbox VALUES(1, 'plain')")
                }
                check(LegacyImport.run(source, db, node) == 0 && backup.isFile)
                check(source.createNewFile())
                check(LegacyImport.deleteArchive(source) && !backup.exists() && source.isFile)
                check(db.query("SELECT COUNT(*) FROM history") { it.long(0) }.single() == 3L)
            }
        } finally { dir.deleteRecursively() }
    }
}
