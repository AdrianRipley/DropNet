// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.content.SharedPreferences
import java.util.UUID

/** The few choices that concern only the screens. */
object Choices {
    private fun file(context: Context): SharedPreferences = context.getSharedPreferences("screens", Context.MODE_PRIVATE)

    fun welcomed(context: Context) = file(context).all["welcomed"] == true
    fun setWelcomed(context: Context) = file(context).edit().putBoolean("welcomed", true).apply()

    fun askedNotifications(context: Context) = file(context).all["askedNotifications"] == true
    fun setAskedNotifications(context: Context) = file(context).edit().putBoolean("askedNotifications", true).apply()

    /** Days a new message may travel. */
    fun lifetime(context: Context) = file(context).getInt("lifetime", 3)
    fun setLifetime(context: Context, days: Int) = file(context).edit().putInt("lifetime", days).apply()

    /** Tells this installation from the one before "Erase everything", which takes this name away too. */
    fun installation(context: Context): String = file(context).run {
        if (Erase.pending(context)) return UUID.randomUUID().toString()
        getString("installation", null) ?: UUID.randomUUID().toString().also { edit().putString("installation", it).apply() }
    }

    fun clear(context: Context) = file(context).edit().clear().apply()
}
