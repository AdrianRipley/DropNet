// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.content.SharedPreferences

/** The few choices that concern only the screens. */
object Choices {
    private fun file(context: Context): SharedPreferences = context.getSharedPreferences("screens", Context.MODE_PRIVATE)

    fun welcomed(context: Context) = file(context).getBoolean("welcomed", false)
    fun setWelcomed(context: Context) = file(context).edit().putBoolean("welcomed", true).apply()

    /** Days a new message may travel. */
    fun lifetime(context: Context) = file(context).getInt("lifetime", 3)
    fun setLifetime(context: Context, days: Int) = file(context).edit().putInt("lifetime", days).apply()

    fun clear(context: Context) = file(context).edit().clear().apply()
}
