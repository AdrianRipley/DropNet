// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ClipData
import android.content.ContentResolver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import org.dropnet.core.Imported
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.TimeoutException
import kotlin.concurrent.thread

/**
 * `.dropnet` files: envelopes that travel on a stick, by mail or in another app instead of over Bluetooth. The app that
 * keeps the document may be slow or never answer, so the node only sees a copy of ours, which is deleted at the end.
 */
object Files {
    const val NAME = "messages.dropnet"

    /** All that this phone can carry takes less than a tenth. */
    private const val MOST_BYTES = 32L shl 20

    /** How long another app may take, in milliseconds. */
    internal var patience = 120_000L
    private const val TYPE = "application/octet-stream"

    fun choose(): Intent = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")

    fun create(): Intent = Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType(TYPE)
        .putExtra(Intent.EXTRA_TITLE, NAME)

    fun import(ui: ScreenActivity, uri: Uri) {
        val context = ui.applicationContext
        val host = ui.host
        val installation = Choices.installation(context)
        work<Imported>(ui, uri, R.string.import_failed, { copy, answer ->
            outside({ copy.outputStream().use { to -> checkNotNull(context.contentResolver.openInputStream(uri)).use { fill(it, to) } } }) { read ->
                if (read.isSuccess && Choices.installation(context) == installation) host.import({ copy.inputStream().buffered() }, answer)
                else answer(Result.failure(read.exceptionOrNull() ?: IllegalStateException("erased meanwhile")))
            }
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
        work<Int>(ui, uri, R.string.export_failed, { copy, answer ->
            ui.host.ask({ node -> copy.outputStream().buffered().use(node::export) }) { written ->
                if (written.isFailure) answer(written)
                else outside({ copy.inputStream().use { from -> checkNotNull(context.contentResolver.openOutputStream(uri, "wt")).use { from.copyTo(it) } } }) { saved ->
                    answer(saved.map { written.getOrThrow() })
                }
            }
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

    /** From a document without an end only the beginning is taken. */
    private fun fill(from: InputStream, to: OutputStream) {
        val piece = ByteArray(1 shl 16)
        var room = MOST_BYTES
        while (room > 0) {
            val count = from.read(piece, 0, minOf(room, piece.size.toLong()).toInt())
            if (count < 0) return
            check(count > 0) { "document stopped making progress" }
            to.write(piece, 0, count)
            room -= count
        }
    }

    /**
     * Runs [task], which needs another app, on a thread of its own. [done] is called once, on the main thread, in any
     * case. A task that comes too late must not touch the next copy: it opens its own before it asks the other app.
     */
    private fun <T> outside(task: () -> T, done: (Result<T>) -> Unit) {
        val main = Handler(Looper.getMainLooper())
        var open = true
        fun answer(result: Result<T>) { if (open) { open = false; done(result) } }
        val late = Runnable { answer(Result.failure(TimeoutException())) }
        main.postDelayed(late, patience)
        thread(isDaemon = true, name = "document") {
            val result = runCatching(task)
            main.post { main.removeCallbacks(late); answer(result) }
        }
    }

    internal fun eraseCopies(context: Context) {
        val directory = File(context.cacheDir, "documents")
        check(!directory.exists() || directory.deleteRecursively())
    }

    /**
     * One file at a time, through a copy that [start] fills and [work] deletes. The outcome is told even if the screen
     * that began the work is gone by then.
     */
    private fun <T> work(ui: ScreenActivity, uri: Uri, failed: Int, start: (File, (Result<T>) -> Unit) -> Unit, told: (T) -> Notice) {
        if (Memory.busy) return
        val problem = Notice(ui.getString(R.string.file_problem), ui.getString(failed))
        // A picker cannot grant access to a private path. Never open one on its behalf.
        if (uri.scheme != ContentResolver.SCHEME_CONTENT || uri.authority.isNullOrEmpty()) {
            Memory.tell(problem)
            return
        }
        Memory.busy = true
        val directory = File(ui.applicationContext.cacheDir, "documents")
        directory.deleteRecursively() // Left behind if the app was ended in the middle.
        directory.mkdirs()
        val copy = File(directory, NAME)
        start(copy) { answer ->
            copy.delete()
            Memory.busy = false
            Memory.tell(answer.fold(told) { problem })
        }
        Memory.listener?.invoke()
    }
}
