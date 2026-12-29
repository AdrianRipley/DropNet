// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.system.Os
import android.system.OsConstants
import java.io.File

/** The marker outlives every store and preference. No database can open until cleanup completes. */
internal object Erase {
    private fun marker(context: Context) = File(context.noBackupFilesDir, "erase.pending")
    fun pending(context: Context) = marker(context).exists()

    fun run(context: Context) {
        marker(context).outputStream().use { it.fd.sync() }
        sync(context.noBackupFilesDir)
        resume(context)
    }

    fun resume(context: Context) {
        if (!pending(context)) return
        finish(marker(context), { name ->
            val path = context.getDatabasePath(name)
            context.deleteDatabase(name)
            for (suffix in listOf("", "-wal", "-shm", "-journal")) check(!File(path.path + suffix).exists())
        }, {
            context.getDatabasePath("dropnet4.sqlite").parentFile?.takeIf { it.exists() }?.let(::sync)
            IdentityStore.erase(context)
            AndroidVault(context).erase()
            Files.eraseCopies(context)
            val directory = File(context.applicationInfo.dataDir, "shared_prefs")
            val files = if (directory.exists()) checkNotNull(directory.listFiles()) else emptyArray()
            val names = files.mapNotNull { file ->
                file.name.removeSuffix(".bak").takeIf { it.endsWith(".xml") }?.removeSuffix(".xml")
            }.toSet() + setOf("node", "screens")
            for (name in names) check(context.getSharedPreferences(name, 0).edit().clear().commit())
        })
        sync(context.noBackupFilesDir)
    }

    // Delete both sources before their import marker. All operations must survive repetition.
    internal fun finish(marker: File, delete: (String) -> Unit, clear: () -> Unit) {
        if (!marker.exists()) return
        delete("dropnet.sqlite")
        delete("dropnet-old.sqlite")
        delete("dropnet4.sqlite")
        clear()
        check(marker.delete())
    }

    private fun sync(directory: File) {
        val dir = Os.open(directory.path, OsConstants.O_RDONLY, 0)
        try { Os.fsync(dir) } finally { Os.close(dir) }
    }
}
