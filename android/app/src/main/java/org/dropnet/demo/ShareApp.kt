// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.*
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileNotFoundException

object ShareApp {
    internal const val TYPE = "application/vnd.android.package-archive"

    internal fun uri(context: Context): Uri? {
        if (!context.applicationInfo.splitSourceDirs.isNullOrEmpty()) return null
        val version = context.packageManager.getPackageInfo(context.packageName, 0).versionName
        return Uri.Builder().scheme("content").authority("${context.packageName}.apk")
            .appendPath("DropNet-$version.apk").build()
    }

    fun intent(context: Context): Intent? {
        val uri = uri(context) ?: return null
        val send = Intent(Intent.ACTION_SEND).apply {
            type = TYPE
            putExtra(Intent.EXTRA_STREAM, uri)
            clipData = ClipData.newUri(context.contentResolver, uri.lastPathSegment, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return Intent.createChooser(send, null)
    }
}

/** Only the exact URI of this installed, single-file package can be opened. */
class ApkProvider : ContentProvider() {
    override fun onCreate() = true
    private fun apk(uri: Uri): File {
        val app = checkNotNull(context)
        if (uri != ShareApp.uri(app)) throw FileNotFoundException()
        return File(app.applicationInfo.sourceDir)
    }

    override fun getType(uri: Uri): String? = ShareApp.TYPE.takeIf { uri == ShareApp.uri(checkNotNull(context)) }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw FileNotFoundException()
        return ParcelFileDescriptor.open(apk(uri), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?,
                       sortOrder: String?): Cursor {
        val file = apk(uri)
        val fields = mapOf(OpenableColumns.DISPLAY_NAME to uri.lastPathSegment, OpenableColumns.SIZE to file.length())
        val columns = projection?.filter { it in fields } ?: fields.keys.toList()
        return MatrixCursor(columns.toTypedArray()).apply { addRow(columns.map { fields[it] }) }
    }

    override fun insert(uri: Uri, values: ContentValues?): Nothing = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Nothing =
        throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Nothing =
        throw UnsupportedOperationException()
}
