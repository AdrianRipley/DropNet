// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Toast

/**
 * ACTION_SEND text/plain target. It only validates the shared text and hands it to
 * MainActivity, which pre-fills the composer; the user still enters a destination UUID
 * and taps save. Nothing is stored or transmitted from here.
 */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = if (intent?.action == Intent.ACTION_SEND) intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString() else null
        when {
            text.isNullOrBlank() -> toast("Nessun testo da condividere")
            text.toByteArray(Charsets.UTF_8).size > MAX_TEXT_BYTES ->
                toast("Testo troppo lungo: massimo $MAX_TEXT_BYTES byte UTF-8. Non importato.")
            else -> {
                toast("DropNet è una demo in chiaro: non condividere testi privati. Inserisci il destinatario e salva.")
                startActivity(Intent(this, MainActivity::class.java).putExtra(EXTRA_SHARED_TEXT, text))
            }
        }
        finish()
    }

    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

    companion object {
        const val EXTRA_SHARED_TEXT = "org.dropnet.demo.SHARED_TEXT"
        const val MAX_TEXT_BYTES = 512 // same limit enforced by core Message
    }
}
