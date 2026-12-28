// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.File
import java.io.FileNotFoundException

/** Private fixtures for the document picker checks, including pipes that deliberately block. */
class TestDocuments : ContentProvider() {
    override fun onCreate() = true
    override fun getType(uri: Uri) = "application/octet-stream"

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val name = uri.lastPathSegment ?: throw FileNotFoundException()
        if (name !in setOf("check.dropnet", "slow.dropnet", "source.dropnet", "target.dropnet")) throw FileNotFoundException()
        return ParcelFileDescriptor.open(File(checkNotNull(context).cacheDir, name), ParcelFileDescriptor.parseMode(mode))
    }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?,
                       sortOrder: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Nothing = throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Nothing = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Nothing =
        throw UnsupportedOperationException()
}
