// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.text.format.DateFormat
import android.text.format.DateUtils
import org.dropnet.core.AddResult
import org.dropnet.core.ChatMessage
import org.dropnet.core.Contact
import org.dropnet.core.ContactState
import org.dropnet.core.MessageState
import org.dropnet.core.PublicIdentity
import org.dropnet.core.SendResult

/** Turns values of the node into words. The states of a message are those of docs/ARCHITECTURE.md, section 4. */
object Words {
    fun state(context: Context, message: ChatMessage): String {
        val label = if (message.state == MessageState.TRAVELLING)
            context.resources.getQuantityString(R.plurals.state_travelling_by, message.takenBy, message.takenBy)
        else context.getString(stateName(message.state))
        return when (message.currentCode) {
            true -> label
            false -> context.getString(R.string.earlier_code, label)
            null -> context.getString(R.string.unknown_code, label)
        }
    }

    fun stateName(state: MessageState): Int = when (state) {
        MessageState.RECEIVED -> R.string.state_received
        MessageState.WAITING -> R.string.state_waiting
        MessageState.TRAVELLING -> R.string.state_travelling
        MessageState.DELIVERED -> R.string.state_delivered
        MessageState.EXPIRED -> R.string.state_expired
        MessageState.CANCELLED -> R.string.state_cancelled
    }

    fun stateSign(state: MessageState): Int = when (state) {
        MessageState.RECEIVED -> R.drawable.state_received
        MessageState.WAITING -> R.drawable.state_waiting
        MessageState.TRAVELLING -> R.drawable.state_travelling
        MessageState.DELIVERED -> R.drawable.state_delivered
        MessageState.EXPIRED -> R.drawable.state_expired
        MessageState.CANCELLED -> R.drawable.state_cancelled
    }

    fun stateMeaning(state: MessageState): Int = when (state) {
        MessageState.RECEIVED -> R.string.meaning_received
        MessageState.WAITING -> R.string.meaning_waiting
        MessageState.TRAVELLING -> R.string.meaning_travelling
        MessageState.DELIVERED -> R.string.meaning_delivered
        MessageState.EXPIRED -> R.string.meaning_expired
        MessageState.CANCELLED -> R.string.meaning_cancelled
    }

    fun onItsWay(state: MessageState) = state == MessageState.WAITING || state == MessageState.TRAVELLING

    fun content(context: Context, message: ChatMessage): String =
        if (message.unsupported) context.getString(R.string.message_unsupported) else message.text

    fun contactState(state: ContactState): Int = when (state) {
        ContactState.VERIFIED -> R.string.contact_verified
        ContactState.PENDING -> R.string.contact_pending
        ContactState.KEY_CHANGED -> R.string.contact_changed
    }

    fun contactSign(state: ContactState): Int = when (state) {
        ContactState.VERIFIED -> R.drawable.ic_verified
        ContactState.PENDING -> R.drawable.ic_pending
        ContactState.KEY_CHANGED -> R.drawable.ic_warning
    }

    /** What happened when a code was added; the last four leave everything as it was. */
    fun added(context: Context, result: AddResult, contact: Contact?): String {
        val name = contact?.name.orEmpty()
        return when (result) {
            AddResult.ADDED ->
                context.getString(if (contact?.state == ContactState.VERIFIED) R.string.added_verified else R.string.added_pending, name)
            AddResult.UNCHANGED -> context.getString(when (contact?.state) {
                ContactState.KEY_CHANGED -> R.string.added_still_changed
                ContactState.PENDING -> R.string.added_still_pending
                else -> R.string.added_unchanged
            }, name)
            AddResult.REPLACED ->
                context.getString(if (contact?.state == ContactState.VERIFIED) R.string.added_replaced_verified else R.string.added_replaced, name)
            AddResult.KEY_CHANGED -> context.getString(R.string.added_changed, name)
            AddResult.DUPLICATE_KEY -> context.getString(R.string.added_duplicate)
            AddResult.SELF -> context.getString(R.string.added_self)
            AddResult.INVALID_CODE -> context.getString(R.string.added_bad_code)
            AddResult.INVALID_NAME -> context.getString(R.string.added_bad_name)
            AddResult.NAME_TAKEN -> context.getString(R.string.name_taken)
        }
    }

    fun notSent(result: SendResult): Int = when (result) {
        SendResult.SAVED -> R.string.state_waiting
        SendResult.INVALID_RECIPIENTS -> R.string.pick_limit
        SendResult.NOT_VERIFIED -> R.string.send_not_verified
        SendResult.NO_IDENTITY -> R.string.send_no_identity
        SendResult.EMPTY -> R.string.send_empty
        SendResult.TOO_LONG -> R.string.send_too_long
        SendResult.KEY_UNAVAILABLE -> R.string.send_key_unavailable
        SendResult.SAVE_FAILED -> R.string.send_failed
        SendResult.FULL -> R.string.send_full
    }

    fun days(context: Context, days: Int): String = context.resources.getQuantityString(R.plurals.days, days, days)

    // Times, in the format chosen on the phone

    fun hour(context: Context, time: Long): String = DateFormat.getTimeFormat(context).format(time)

    fun dayAndHour(context: Context, time: Long): String = DateUtils.formatDateTime(context, time,
        DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_WEEKDAY or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_ALL)

    /** "Today", "Yesterday" or the date. */
    fun day(context: Context, time: Long): String =
        if (DateUtils.isToday(time) || DateUtils.isToday(time + DateUtils.DAY_IN_MILLIS))
            DateUtils.getRelativeTimeSpanString(time, System.currentTimeMillis(), DateUtils.DAY_IN_MILLIS).toString()
        else DateUtils.formatDateTime(context, time, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_WEEKDAY)

    /** The shortest that is clear in a list: the time for today, then the day. */
    fun short(context: Context, time: Long): String = when {
        DateUtils.isToday(time) -> hour(context, time)
        DateUtils.isToday(time + DateUtils.DAY_IN_MILLIS) -> day(context, time)
        else -> DateUtils.formatDateTime(context, time, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_ABBREV_ALL)
    }

    fun sameDay(a: Long, b: Long): Boolean {
        val calendar = java.util.Calendar.getInstance()
        calendar.timeInMillis = a
        val day = calendar[java.util.Calendar.DAY_OF_YEAR] to calendar[java.util.Calendar.YEAR]
        calendar.timeInMillis = b
        return day == calendar[java.util.Calendar.DAY_OF_YEAR] to calendar[java.util.Calendar.YEAR]
    }

    /** The time of a message: when it was written, but never later than when it arrived here. */
    fun time(message: ChatMessage): Long = minOf(message.created, message.received)

    /** The different contact codes inside a longer text, for example the message one was sent with. */
    fun codes(text: String): List<String> = CODE.findAll(text).map { it.value }.distinct().take(2).toList()

    /** Letter by letter, for a screen reader. */
    fun spelled(text: String): String = text.toList().joinToString(" ")

    fun initial(name: String): String {
        val first = name.trim()
        return if (first.isEmpty()) "?" else first.substring(0, first.offsetByCodePoints(0, 1)).uppercase()
    }

    // Keep padding attached so the strict contact parser rejects a non-canonical code.
    private val CODE = Regex(Regex.escape(PublicIdentity.PREFIX) + "[A-Za-z0-9_=-]+")
}
