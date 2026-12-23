// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.net.Uri
import android.widget.Toast

/**
 * What must outlive a screen while the phone is turned or the user looks elsewhere. Only in memory: unsent texts are
 * never written to a file of the app (the system keeps them with the state of the screen). Main thread only.
 */
object Memory {
    /** Unsent text by contact. */
    val drafts = HashMap<Long, String>()

    /** Contacts with a message being saved right now, so that a second tap cannot send it twice. */
    val sending = HashSet<Long>()

    /** The conversation that [MainActivity] opens next. Not in its intent, because other apps can write those. */
    var chat: Long? = null
    fun takeChat(): Long? = chat.also { chat = null }

    /** A file is being read or written. */
    var busy = false

    /** Something the user has to read; it stays until it is closed. */
    var notice: Notice? = null
        private set

    /** Everything was erased: the open screens show data that no longer exists. */
    var wiped = false

    /** What was said last in passing. */
    var said: Toast? = null

    /** The activity on the screen. */
    var listener: (() -> Unit)? = null

    fun tell(news: Notice) { notice = news; listener?.invoke() }
    fun noticeRead() { notice = null }

    /** Adds to what is already there: a text from another app never replaces one that was being written. */
    fun addToDraft(contact: Long, text: String) {
        val old = drafts[contact].orEmpty()
        drafts[contact] = if (old.isBlank()) text else old.trimEnd() + "\n" + text
    }

    fun clear() {
        drafts.clear()
        sending.clear()
        chat = null
        notice = null
        said?.cancel()
    }
}

/** [share] is a file that was just written and can be passed on. */
class Notice(val title: String, val text: String, val share: Uri? = null)
