// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ClipData
import android.content.Intent
import android.net.Uri
import org.dropnet.core.Imported

/** `.dropnet` files: envelopes that travel on a stick, by mail or in another app instead of over Bluetooth. */
object Files {
    const val NAME = "messages.dropnet"
    private const val TYPE = "application/octet-stream"

    fun choose(): Intent = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")

    fun create(): Intent = Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType(TYPE)
        .putExtra(Intent.EXTRA_TITLE, NAME)

    fun import(ui: ScreenActivity, uri: Uri) {
        val context = ui.applicationContext
        work<Imported>(ui, R.string.import_failed, { answer ->
            ui.host.import({ checkNotNull(context.contentResolver.openInputStream(uri)) }, answer)
        }) { done ->
            val lines = mutableListOf(context.resources.getQuantityString(R.plurals.import_stored, done.stored, done.stored))
            if (done.known > 0) lines += context.resources.getQuantityString(R.plurals.import_known, done.known, done.known)
            // Without anything new the next attempt would end in the same way.
            val left = if (done.stored > 0) R.plurals.import_refused else R.plurals.import_stuck
            if (done.refused > 0) lines += context.resources.getQuantityString(left, done.refused, done.refused)
            if (done.damaged) lines += context.getString(R.string.import_damaged)
            Notice(context.getString(R.string.import_done), lines.joinToString("\n\n"))
        }
    }

    fun export(ui: ScreenActivity, uri: Uri) {
        val context = ui.applicationContext
        work<Int>(ui, R.string.export_failed, { answer ->
            ui.host.ask({ node -> context.contentResolver.openOutputStream(uri, "wt")!!.use(node::export) }, answer)
        }) { count ->
            Notice(context.getString(R.string.export_done), context.resources.getQuantityString(R.plurals.export_count, count, count), uri)
        }
    }

    /** Passes on a file that the user has just saved; our permission to read it is lent to the chosen app. */
    fun share(ui: ScreenActivity, uri: Uri) {
        val send = Intent(Intent.ACTION_SEND).setType(TYPE).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        send.clipData = ClipData.newRawUri(null, uri)
        ui.start(Intent.createChooser(send, null))
    }

    /** The outcome is told even if the screen that began the work is gone by then. */
    private fun <T> work(ui: ScreenActivity, failed: Int, start: ((Result<T>) -> Unit) -> Unit, told: (T) -> Notice) {
        if (Memory.busy) return
        Memory.busy = true
        val problem = Notice(ui.getString(R.string.file_problem), ui.getString(failed))
        start { answer ->
            Memory.busy = false
            Memory.tell(answer.fold(told) { problem })
        }
        Memory.listener?.invoke()
    }
}
