// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.content.Intent

/** The app itself. It may be opened by a `dropnet:` link, by a notification or by [ShareActivity]. */
class MainActivity : ScreenActivity() {
    override fun first(intent: Intent): List<Screen> {
        // Opened again from the list of recent apps: the link was already used.
        val fresh = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0
        return listOfNotNull(make(Place.HOME), if (fresh) wanted(intent) else null,
            if (Choices.welcomed(this)) null else make(Place.WELCOME))
    }

    /** What the intent asks for. It comes from outside: it opens a screen, it never changes anything. */
    private fun wanted(intent: Intent): Screen? {
        val link = intent.data?.takeIf { intent.action == Intent.ACTION_VIEW && it.scheme == "dropnet" }
        val contact = intent.getLongExtra(CONTACT, -1)
        return if (link != null) make(Place.ADD, AddScreen.given(link.toString()))
            else if (contact >= 0) make(Place.CHAT, ChatScreen.args(contact)) else null
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val contact = intent.getLongExtra(CONTACT, -1)
        if (contact >= 0) showChat(contact) else wanted(intent)?.let { open(Place.ADD, it.args) }
    }

    override fun showChat(contact: Long) {
        if (backTo { it is ChatScreen && it.contact == contact }) return
        if (top is PickScreen) replace(top, Place.CHAT, ChatScreen.args(contact)) else open(Place.CHAT, ChatScreen.args(contact))
    }

    companion object {
        private const val CONTACT = "org.dropnet.demo.CONTACT"
        fun chat(context: Context, contact: Long): Intent = Intent(context, MainActivity::class.java).putExtra(CONTACT, contact)
    }
}
