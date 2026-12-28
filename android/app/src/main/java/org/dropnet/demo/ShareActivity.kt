// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import android.os.Build

/** Receives a text or a .dropnet file from another app; the user still chooses what happens with it. */
class ShareActivity : ScreenActivity() {
    override fun first(intent: Intent): List<Screen> {
        // Extras come from another process and may not even be readable as a parcel.
        val file = try { file(intent) } catch (_: RuntimeException) { null }
        val text = try {
            if (file == null) intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.take(MAX_TEXT) else null
        } catch (_: RuntimeException) { null }
        return listOf(when {
            file != null -> make(Place.IMPORT, ImportScreen.args(file))
            !text.isNullOrBlank() -> make(Place.PICK, PickScreen.args(text))
            else -> make(Place.IMPORT)
        })
    }

    /** Only files that another app offers: a path could point to the private files of this app. */
    private fun file(intent: Intent): Uri? {
        @Suppress("DEPRECATION") // The typed variant exists only from Android 13.
        val uri = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
            else intent.getParcelableExtra(Intent.EXTRA_STREAM) as? Uri
        return uri?.takeIf { it.scheme == ContentResolver.SCHEME_CONTENT }
    }

    override fun showChat(contact: Long) {
        Memory.chat = contact
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }

    /** Far more than a message holds, so that the user can still choose what to keep. */
    private companion object { const val MAX_TEXT = 4000 }
}
