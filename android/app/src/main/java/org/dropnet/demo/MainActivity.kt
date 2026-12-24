// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Intent
import android.os.Bundle

/** The app itself. It may be opened by a `dropnet:` link, by a notification or by [ShareActivity]. */
class MainActivity : ScreenActivity() {
    override fun first(intent: Intent): List<Screen> {
        // Opened again from the list of recent apps: the link was already used.
        val fresh = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0
        val chat = Memory.takeChat()
        val link = if (fresh) link(intent) else null
        return listOfNotNull(make(Place.HOME),
            if (chat != null) make(Place.CHAT, ChatScreen.args(chat)) else if (link != null) make(Place.ADD, link) else null,
            if (Choices.welcomed(this)) null else make(Place.WELCOME))
    }

    /** A code from outside opens a screen, it never changes anything. */
    private fun link(intent: Intent): Bundle? =
        intent.data?.takeIf { intent.action == Intent.ACTION_VIEW && it.scheme == "dropnet" }?.let { AddScreen.given(it.toString()) }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val chat = Memory.takeChat()
        when {
            chat != null -> showChat(chat)
            // A notification: whoever looks at the screen must not see who has written. The icon of the app has an action.
            intent.action == null -> if (Choices.welcomed(this)) showChats()
            else -> link(intent)?.let { open(Place.ADD, it) }
        }
    }

    private fun showChats() {
        backTo { it is HomeScreen }
        (top as HomeScreen).showChats()
    }

    override fun showChat(contact: Long) {
        if (backTo { it is ChatScreen && it.contact == contact }) return
        if (top is PickScreen) replace(top, Place.CHAT, ChatScreen.args(contact)) else open(Place.CHAT, ChatScreen.args(contact))
    }
}
