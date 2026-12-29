// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.graphics.Rect
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.ViewTreeObserver
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.AbsListView
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import org.dropnet.core.Boundary
import org.dropnet.core.ChatMessage
import org.dropnet.core.Contact
import org.dropnet.core.ContactState
import org.dropnet.core.MessageState
import org.dropnet.core.Overview
import org.dropnet.core.SendResult

/** The messages with one contact and the field to write the next one. */
class ChatScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private class Data(val boundary: Boundary?, val contact: Contact?, val messages: List<ChatMessage>, val identity: Boolean, val overview: Overview)

    val contact = args.getLong(CONTACT)
    @Volatile private var boundary = if (args.containsKey(EDGE_ID))
        Boundary(args.getLong(EDGE_TIME), args.getLong(EDGE_ID), args.getBoolean(FORWARD)) else null
    private var displayed = boundary
    private val seen = mutableSetOf<Long>()
    private lateinit var forward: Button
    private lateinit var bar: Bar
    private val list = WideList(ui)
    private val head = Column(ui)
    private val foot = Column(ui)
    private val status = StatusLine(ui)
    private lateinit var help: TextView
    private lateinit var hint: TextView
    private val adapter = MessageAdapter()
    private lateinit var older: Button
    private lateinit var empty: Column
    private lateinit var emptyText: TextView
    private lateinit var newer: Button
    private lateinit var blocked: Column
    private lateinit var blockedText: TextView
    private lateinit var draftKept: TextView
    private lateinit var blockedButton: Button
    private lateinit var composer: Composer
    private val footer = WideFrame(ui)
    private var name = ""
    private var messages = emptyList<ChatMessage>()
    private var firstTime = true
    private var waiting = false
    override val lowerEdge: View get() = footer

    override fun create(): View {
        bar = Bar(ui, "", true)
        bar.button(R.drawable.ic_info, R.string.contact_details) { ui.open(Place.CONTACT, ContactScreen.args(contact)) }

        head.setPadding(ui.dp(20), 0, ui.dp(20), 0)
        older = head.button(R.string.messages_older, R.style.Action_Quiet) { move(messages.firstOrNull(), false) }
        empty = head.put(Column(ui)).apply {
            emptyText = words("", above = 24)
            button(R.string.my_code_show, R.style.Action_Quiet, R.drawable.ic_qr, 20) { ui.open(Place.MY_CODE) }
        }
        older.visibility = View.GONE
        empty.visibility = View.GONE
        list.id = R.id.list
        list.setPadding(0, 0, 0, ui.dp(8))
        list.addHeaderView(head, null, false)
        foot.setPadding(ui.dp(20), 0, ui.dp(20), 0)
        forward = foot.button(R.string.messages_newer, R.style.Action_Quiet) { move(messages.lastOrNull(), true) }
        forward.visibility = View.GONE
        foot.put(status, 8)
        hint = foot.point(R.drawable.ic_info, "", R.style.Words_Soft)
        help = foot.words(R.string.message_help, R.style.Words_Soft)
        help.visibility = View.GONE
        // Without words their signs would show alone until the messages are read.
        status.visibility = View.GONE
        hint.visibility = View.GONE
        // As with the header, only the children are meaningful. Android 10 otherwise offers the frame as a tap target.
        foot.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        list.addFooterView(foot, null, false)
        // The last message stays in view when the keyboard opens or the field grows.
        list.transcriptMode = AbsListView.TRANSCRIPT_MODE_NORMAL
        list.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            list.transcriptMode = AbsListView.TRANSCRIPT_MODE_NORMAL
            if (waiting) { waiting = false; list.post(::refresh) }
        }
        list.adapter = adapter
        list.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            private val listener = ViewTreeObserver.OnDrawListener { markVisible() }
            private val focus = ViewTreeObserver.OnWindowFocusChangeListener { if (it) list.invalidate() }
            override fun onViewAttachedToWindow(view: View) {
                view.viewTreeObserver.addOnDrawListener(listener)
                view.viewTreeObserver.addOnWindowFocusChangeListener(focus)
            }
            override fun onViewDetachedFromWindow(view: View) {
                view.viewTreeObserver.removeOnDrawListener(listener)
                view.viewTreeObserver.removeOnWindowFocusChangeListener(focus)
            }
        })
        list.setOnItemClickListener { _, _, position, _ -> messages.getOrNull(position - list.headerViewsCount)?.let(::details) }
        list.setOnItemLongClickListener { _, _, position, _ ->
            messages.getOrNull(position - list.headerViewsCount)?.let { details(it); true } ?: false
        }
        newer = Button(ui, null, 0, R.style.Action).apply {
            setText(R.string.message_arrived)
            setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.ic_down, 0, 0, 0)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
            setOnClickListener { visibility = View.GONE; latest() }
        }
        val body = FrameLayout(ui).apply {
            addView(list)
            addView(newer, FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply {
                bottomMargin = ui.dp(12)
            })
        }

        blocked = Column(ui).apply {
            setPadding(ui.dp(20), ui.dp(4), ui.dp(20), ui.dp(16))
            blockedText = words("")
            draftKept = words(R.string.chat_draft_kept, R.style.Words_Soft)
            blockedButton = button(R.string.verify_go, icon = R.drawable.ic_verified) { ui.open(Place.CONTACT, ContactScreen.args(contact)) }
            visibility = View.GONE
        }
        footer.addView(blocked)
        footer.setBackgroundColor(ui.getColor(R.color.rain_canvas))
        composer = Composer(ui, footer, args, { contact !in Memory.sending }, { text ->
            if (text.isEmpty()) Memory.drafts.remove(contact) else Memory.drafts[contact] = text
        }, ::send)
        composer.view.visibility = View.GONE
        composer.show(Memory.drafts[contact].orEmpty())
        return stacked(bar, body, footer)
    }

    override fun save(): Bundle {
        if (view != null) composer.save()
        return super.save()
    }

    // Reading

    override fun refresh() {
        composer.show(Memory.drafts[contact].orEmpty())
        load({ node ->
            val edge = boundary
            val person = node.contact(contact)
            val found = if (person == null) emptyList() else node.messages(contact, PAGE + 1, edge)
            Data(edge, person, found, node.me != null, node.overview())
        }, ::show)
    }

    private fun show(data: Data) {
        if (data.boundary != boundary) return
        if (data.messages.isEmpty() && data.boundary != null) return latest()
        val person = data.contact ?: return ui.close(this)
        name = person.name
        bar.title.text = name
        showFooter(person, data.identity)

        // Until the list has placed its rows its position means nothing: reading again afterwards keeps it right.
        if (!firstTime && list.isLayoutRequested) { waiting = true; return }

        val before = messages
        val atEnd = firstTime || endVisible()
        // The first visible message stays where it is, also when older ones are added above.
        val anchor = messages.getOrNull(maxOf(0, list.firstVisiblePosition - list.headerViewsCount))?.id
        val anchorView = list.getChildAt(maxOf(0, list.headerViewsCount - list.firstVisiblePosition))
        val offset = anchorView?.top ?: 0

        val switching = displayed != data.boundary
        displayed = data.boundary
        val ahead = data.boundary?.newer == true
        val extra = data.messages.size > PAGE
        messages = if (ahead) data.messages.take(PAGE) else data.messages.takeLast(PAGE)
        seen.retainAll(messages.mapTo(HashSet()) { it.id })
        older.visibility = if (ahead || extra) View.VISIBLE else View.GONE
        val hasNewer = if (ahead) extra else data.boundary != null
        forward.visibility = if (hasNewer) View.VISIBLE else View.GONE
        help.visibility = if (messages.isNotEmpty() && !hasNewer) View.VISIBLE else View.GONE
        empty.visibility = if (messages.isEmpty()) View.VISIBLE else View.GONE
        emptyText.text = text(R.string.chat_empty, name)
        showNext(data)
        // The Newer button is at the old page's bottom. Transcript mode would pin the new page
        // there too, overriding the explicit selection until this layout is complete.
        if (switching && ahead) list.transcriptMode = AbsListView.TRANSCRIPT_MODE_DISABLED
        adapter.notifyDataSetChanged()

        val arrived = !switching && !firstTime && messages.lastOrNull()?.let { new -> before.none { it.id == new.id } } == true
        if (switching) {
            newer.visibility = View.GONE
            if (ahead) list.setSelectionFromTop(list.headerViewsCount, 0) else toEnd()
        } else if (atEnd && messages.isNotEmpty()) toEnd()
        else {
            val index = messages.indexOfFirst { it.id == anchor }
            if (index >= 0) list.setSelectionFromTop(index + list.headerViewsCount, offset)
            if (arrived && messages.last().state == MessageState.RECEIVED) newer.visibility = View.VISIBLE
        }
        if (!firstTime && !switching) announce(before, arrived)
        firstTime = false
    }

    private fun move(row: ChatMessage?, ahead: Boolean) {
        if (row == null) return
        boundary = Boundary(row.received, row.id, ahead)
        args.putLong(EDGE_TIME, row.received)
        args.putLong(EDGE_ID, row.id)
        args.putBoolean(FORWARD, ahead)
        refresh()
    }

    private fun latest() {
        boundary = null
        args.remove(EDGE_ID)
        firstTime = true
        refresh()
    }

    // ListView also binds rows for measurement. Only a drawn text area in the foreground counts.
    private val visible = Rect()
    private fun markVisible() {
        if (!ui.shows(this) || !list.hasWindowFocus() || !list.isShown) return
        val ids = buildList {
            for (index in 0 until list.childCount) {
                val row = list.getChildAt(index)
                val message = row.tag as? ChatMessage ?: continue
                if (message.unread && message.id !in seen && row.findViewById<View>(R.id.text).getGlobalVisibleRect(visible))
                    add(message.id)
            }
        }
        if (ids.isEmpty()) return
        seen.addAll(ids)
        ui.host.ask({ it.markRead(contact, ids) }) { if (it.isFailure) seen.removeAll(ids.toSet()) }
    }

    /**
     * What to do while the last own message is on its way: what is missing on this phone or, as long as nothing ever went
     * from one to the other, what two people who try the app together have to look at.
     */
    private fun showNext(data: Data) {
        // Without keys the words in place of the field say enough.
        val open = data.identity && data.contact?.state == ContactState.VERIFIED
        val going = messages.lastOrNull { it.state != MessageState.RECEIVED && it.currentCode == true }?.state
            ?.takeIf { open && Words.onItsWay(it) }
        val missing = Status.of(ui, data.overview).takeIf {
            open && (it.problem || data.overview.encounters == 0) &&
                messages.any { m -> Words.onItsWay(m.state) && m.currentCode == true }
        }
        val met = messages.any { it.currentCode == true && (it.state == MessageState.RECEIVED || it.state == MessageState.DELIVERED) }
        status.visibility = if (missing == null) View.GONE else View.VISIBLE
        missing?.let(status::show)
        hint.visibility = if (going == null || met || missing?.problem == true) View.GONE else View.VISIBLE
        hint.text = text(if (going == MessageState.TRAVELLING) R.string.chat_travelling else R.string.chat_waiting, name)
    }

    /** Whether the last message can be seen to its end; the words below it do not count. */
    private fun endVisible(): Boolean {
        val index = messages.lastIndex + list.headerViewsCount - list.firstVisiblePosition
        return messages.isEmpty() || index < 0 || list.getChildAt(index).let { it != null && it.bottom <= list.height }
    }

    private fun toEnd() = list.setSelection(list.count - 1 - list.footerViewsCount)

    /** Changes that a screen reader cannot notice, because the row they are in has not the focus. */
    @Suppress("DEPRECATION") // A live region would read every row again while scrolling.
    private fun announce(before: List<ChatMessage>, arrived: Boolean) {
        val last = messages.lastOrNull() ?: return
        if (arrived && last.state == MessageState.RECEIVED) {
            list.announceForAccessibility(text(R.string.announce_message, name, Words.content(ui, last)))
            return
        }
        val states = before.associate { it.id to it.state }
        messages.lastOrNull { it.id in states && states[it.id] != it.state }
            ?.let { list.announceForAccessibility(text(R.string.announce_state, Words.state(ui, it))) }
    }

    private fun showFooter(person: Contact, identity: Boolean) {
        val open = identity && person.state == ContactState.VERIFIED
        composer.view.visibility = if (open) View.VISIBLE else View.GONE
        blocked.visibility = if (open) View.GONE else View.VISIBLE
        val changed = identity && person.state == ContactState.KEY_CHANGED
        blockedText.setTextColor(ui.getColor(if (changed) R.color.rain_alert_ink else R.color.rain_text))
        blockedText.text = when {
            !identity -> text(R.string.send_no_identity)
            changed -> text(R.string.chat_changed, name)
            else -> text(R.string.chat_pending, name)
        }
        draftKept.visibility = if (contact in Memory.drafts) View.VISIBLE else View.GONE
        blockedButton.setText(if (identity) R.string.verify_go else R.string.explain)
        blockedButton.setOnClickListener {
            if (identity) ui.open(Place.CONTACT, ContactScreen.args(contact)) else ui.open(Place.IDENTITY)
        }
    }

    private fun details(message: ChatMessage) = ui.ask {
        val mine = message.state != MessageState.RECEIVED
        setTitle(Words.state(ui, message))
        val lines = mutableListOf(text(if (message.unsupported) R.string.meaning_unsupported else Words.stateMeaning(message.state)))
        lines += text(R.string.details_written, Words.dayAndHour(ui, message.created))
        if (!mine) lines += text(R.string.details_arrived, Words.dayAndHour(ui, message.received))
        if (Words.onItsWay(message.state)) lines += text(R.string.details_until, Words.dayAndHour(ui, message.expires))
        setMessage(lines[0] + "\n\n" + lines.drop(1).joinToString("\n"))
        if (!message.unsupported) setPositiveButton(R.string.copy) { _, _ -> ui.copy(message.text, private = true) }
        if (Words.onItsWay(message.state)) setNegativeButton(R.string.message_cancel) { _, _ -> askCancel(message) }
        else setNegativeButton(R.string.delete) { _, _ -> askDelete(message) }
        setNeutralButton(R.string.close, null)
    }

    private fun askCancel(message: ChatMessage) = ui.ask {
        setTitle(R.string.cancel_title)
        setMessage(R.string.meaning_cancelled)
        setPositiveButton(R.string.message_cancel) { _, _ ->
            ask({ it.cancel(message.id) }) { done -> if (!done) ui.say(R.string.cancel_too_late); refresh() }
        }
        setNegativeButton(R.string.leave_it, null)
    }

    private fun askDelete(message: ChatMessage) = ui.ask {
        setTitle(R.string.delete_title)
        setMessage(R.string.delete_text)
        setPositiveButton(R.string.delete) { _, _ ->
            ask({ it.delete(message.id) }) { done -> if (!done) ui.say(R.string.delete_failed); refresh() }
        }
        setNegativeButton(R.string.leave_it, null)
    }

    // Writing

    private fun send(written: String, days: Int) {
        if (!Memory.sending.add(contact)) return
        composer.update()
        val screen = this
        // Not through ask(): the draft must go away also if the phone is turned before the answer comes.
        ui.host.ask({ it.send(contact, written.trim(), days) }) { answer ->
            Memory.sending.remove(contact)
            val result = answer.getOrNull()
            if (result == SendResult.SAVED && Memory.drafts[contact] == written) Memory.drafts.remove(contact)
            if (ui.has(screen)) {
                composer.show(Memory.drafts[contact].orEmpty())
                if (result == SendResult.SAVED) latest()
                else ui.say(if (result == null) R.string.error_node else Words.notSent(result))
            } else Memory.listener?.invoke()
        }
    }

    private inner class MessageAdapter : BaseAdapter() {
        override fun getCount() = messages.size
        override fun getItem(position: Int) = messages[position]
        override fun getItemId(position: Int) = messages[position].id
        override fun hasStableIds() = true

        override fun getView(position: Int, old: View?, parent: ViewGroup): View {
            val message = messages[position]
            val view = old ?: ui.layoutInflater.inflate(R.layout.message, parent, false)
            view.tag = message
            val mine = message.state != MessageState.RECEIVED
            val day = view.findViewById<TextView>(R.id.day)
            val newDay = position == 0 || !Words.sameDay(messages[position - 1].received, message.received)
            view.findViewById<View>(R.id.day_line).visibility = if (newDay) View.VISIBLE else View.GONE
            if (newDay) day.text = Words.day(ui, message.received)

            view.findViewById<LinearLayout>(R.id.bubble).apply {
                setBackgroundResource(if (mine) R.drawable.bubble_mine else R.drawable.bubble_theirs)
                layoutParams = (layoutParams as LinearLayout.LayoutParams).apply {
                    gravity = if (mine) Gravity.END else Gravity.START
                    marginStart = if (mine) ui.dp(48) else 0
                    marginEnd = if (mine) 0 else ui.dp(48)
                }
            }
            val ink = ui.getColor(if (mine) R.color.rain_on_outgoing else R.color.rain_on_incoming)
            val content = Words.content(ui, message)
            view.findViewById<TextView>(R.id.text).apply {
                text = content
                setTextAppearance(if (message.unsupported) R.style.Words_Soft else R.style.Words)
                setTextColor(ink)
            }
            val shown = Words.time(message)
            val time = if (Words.sameDay(shown, message.received)) Words.hour(ui, shown) else text(R.string.written_on, Words.dayAndHour(ui, shown))
            val state = Words.state(ui, message)
            view.findViewById<TextView>(R.id.state).apply {
                text = ui.state(Words.stateSign(message.state), state, time)
                gravity = if (mine) Gravity.END else Gravity.START
            }
            view.contentDescription = listOfNotNull(if (newDay) day.text else null,
                if (mine) text(R.string.from_you) else text(R.string.from_them, name), content,
                if (mine || message.currentCode != true) text(R.string.time_and_state, time, state) else time).joinToString("\n")
            return view
        }
    }

    companion object {
        private const val CONTACT = "contact"
        private const val EDGE_TIME = "edge_time"
        private const val EDGE_ID = "edge_id"
        private const val FORWARD = "forward"
        private const val PAGE = 200
        fun args(contact: Long) = Bundle().apply { putLong(CONTACT, contact) }
    }
}

/** The same editor, byte budget and lifetime for a chat or several separate messages. */
internal class Composer(
    private val ui: ScreenActivity, parent: ViewGroup, private val args: Bundle,
    private val ready: () -> Boolean, changed: (String) -> Unit, submit: (String, Int) -> Unit,
) {
    val view: View = ui.layoutInflater.inflate(R.layout.composer, parent, false)
    private val field = view.findViewById<EditText>(R.id.field)
    private val room = view.findViewById<TextView>(R.id.room)
    private val send = view.findViewById<ImageButton>(R.id.send)

    init {
        parent.addView(view)
        showLifetime()
        view.findViewById<View>(R.id.lifetime).setOnClickListener { askLifetime() }
        field.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(text: CharSequence, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(text: CharSequence, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(text: Editable) {
                changed(text.toString())
                update()
            }
        })
        send.setOnClickListener { submit(field.text.toString(), lifetime) }
    }

    fun save() = args.putInt(CURSOR, field.selectionEnd)

    fun show(draft: String) {
        if (field.text.toString() != draft) {
            field.setText(draft)
            field.setSelection(args.getInt(CURSOR, field.length()).coerceIn(0, field.length()))
            args.remove(CURSOR)
        }
        update()
    }

    fun update() {
        val text = field.text.toString()
        val left = MAX_BYTES - text.toByteArray().size
        room.visibility = if (left <= SHOW_ROOM_BELOW) View.VISIBLE else View.GONE
        room.text = if (left >= 0) ui.getString(R.string.room_left, left, MAX_BYTES) else ui.getString(R.string.room_over, -left)
        room.setTextAppearance(if (left >= 0) R.style.Words_Soft else R.style.Words_Problem)
        send.isEnabled = left >= 0 && text.isNotBlank() && ready()
    }

    private var lifetime: Int
        get() = Choices.lifetime(ui)
        set(value) = Choices.setLifetime(ui, value)

    private fun showLifetime() {
        val days = Words.days(ui, lifetime)
        field.hint = ui.getString(R.string.message_hint, days)
        view.findViewById<View>(R.id.lifetime).contentDescription = ui.getString(R.string.lifetime_button, days)
    }

    private fun askLifetime() = ui.ask {
        setTitle(R.string.lifetime_title)
        val names = LIFETIMES.map { Words.days(ui, it) + "\n" + ui.getString(when (it) { 1 -> R.string.lifetime_1; 3 -> R.string.lifetime_3; else -> R.string.lifetime_7 }) }
        setSingleChoiceItems(names.map { it.split("\n").let { (title, detail) -> ui.titled(title, detail) } }.toTypedArray(),
            LIFETIMES.indexOf(lifetime)) { dialog, index ->
            lifetime = LIFETIMES[index]
            showLifetime()
            dialog.dismiss()
        }
        setNegativeButton(R.string.close, null)
    }

    private companion object {
        const val CURSOR = "cursor"
        const val MAX_BYTES = 800
        const val SHOW_ROOM_BELOW = 120
        val LIFETIMES = listOf(1, 3, 7)
    }
}
