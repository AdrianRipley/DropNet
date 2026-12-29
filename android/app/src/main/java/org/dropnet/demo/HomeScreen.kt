// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Intent
import android.graphics.Rect
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import org.dropnet.core.Chat
import org.dropnet.core.Contact
import org.dropnet.core.ContactState
import org.dropnet.core.MAX_RECIPIENTS
import org.dropnet.core.MessageState
import org.dropnet.core.SendResult
import org.dropnet.core.Overview

/** Chats, contacts and network side by side, with the buttons to change between them below or, if there is room, at the side. */
class HomeScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private val tabs = listOf(
        ChatsTab(ui, part("chats")) { select(it) }, ContactsTab(ui, part("contacts")), NetworkTab(ui, part("network")))
    private val wide = ui.resources.configuration.screenWidthDp >= 600
    private val body = FrameLayout(ui)
    private val nav = LinearLayout(ui)
    private var edges = Rect()
    private var tab: Int
        get() = args.getInt("tab")
        set(value) = args.putInt("tab", value)

    private fun part(name: String): Bundle = args.getBundle(name) ?: Bundle().also { args.putBundle(name, it) }

    override fun create(): View {
        nav.setBackgroundColor(ui.getColor(R.color.rain_sheet))
        nav.gravity = Gravity.CENTER
        nav.orientation = if (wide) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
        item(CHATS, R.drawable.ic_chats, R.string.tab_chats)
        item(CONTACTS, R.drawable.ic_contacts, R.string.tab_contacts)
        item(NETWORK, R.drawable.ic_network, R.string.tab_network)
        return LinearLayout(ui).apply {
            orientation = if (wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            val rest = if (wide) LinearLayout.LayoutParams(0, MATCH_PARENT, 1f) else LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f)
            if (wide) addView(nav, LinearLayout.LayoutParams(WRAP_CONTENT, MATCH_PARENT))
            addView(body, rest)
            if (!wide) addView(nav, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
    }

    private fun item(index: Int, icon: Int, label: Int) {
        val item = LinearLayout(ui).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            minimumHeight = ui.dp(64)
            setBackgroundResource(R.drawable.nav_pill)
            setPadding(ui.dp(8), ui.dp(6), ui.dp(8), ui.dp(6))
            addView(ImageView(ui).apply {
                isDuplicateParentStateEnabled = true
                setImageResource(icon)
                imageTintList = ui.getColorStateList(R.color.nav_text)
                setPadding(ui.dp(18), ui.dp(3), ui.dp(18), ui.dp(3))
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
            addView(TextView(ui).apply {
                setTextAppearance(R.style.Words_Soft)
                isDuplicateParentStateEnabled = true
                setTextColor(ui.getColorStateList(R.color.nav_text))
                textSize = 13f
                setText(label)
                maxLines = 1
                gravity = Gravity.CENTER
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = ui.dp(2) })
            setOnClickListener { select(index) }
            accessibilityDelegate = object : View.AccessibilityDelegate() {
                override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                    super.onInitializeAccessibilityNodeInfo(host, info)
                    info.className = Button::class.java.name
                }
            }
        }
        nav.addView(item, if (wide) LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { bottomMargin = ui.dp(8) }
            else LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
    }

    private fun select(index: Int) {
        tab = index
        refresh()
        ui.backChanged()
    }

    override fun refresh() {
        tabs[tab].attach(body, bodyEdges())
        tabs.forEachIndexed { i, screen ->
            screen.view?.visibility = if (i == tab) View.VISIBLE else View.GONE
            nav.getChildAt(i).isSelected = i == tab
        }
        tabs[tab].refresh()
    }

    fun showChats() = select(CHATS)
    override val handlesBack: Boolean get() = tab != CHATS
    override fun back() = showChats()

    fun contains(screen: Screen) = screen in tabs

    override fun result(request: Int, data: Intent?) = tabs[tab].result(request, data)

    override fun inset(edges: Rect) {
        this.edges = Rect(edges)
        if (wide) nav.setPadding(edges.left + ui.dp(4), edges.top, ui.dp(4), edges.bottom)
        else nav.setPadding(edges.left, 0, edges.right, edges.bottom)
        for (screen in tabs) screen.inset(bodyEdges())
    }

    private fun bodyEdges() =
        if (wide) Rect(0, edges.top, edges.right, edges.bottom) else Rect(edges.left, edges.top, edges.right, 0)

    override fun save(): Bundle = super.save().also { for (screen in tabs) screen.save() }

    private companion object { const val CHATS = 0; const val CONTACTS = 1; const val NETWORK = 2 }
}

/** The conversations, the most recent first. */
class ChatsTab(ui: ScreenActivity, args: Bundle, private val select: (Int) -> Unit) : Screen(ui, args) {
    private class Data(val chats: List<Chat>, val contacts: Int, val overview: Overview)

    private val list = WideList(ui)
    private val head = Column(ui)
    private val status = StatusLine(ui)
    private val clock = StatusLine(ui)
    private lateinit var held: TextView
    private lateinit var archive: Column
    private lateinit var guide: Column
    private lateinit var guideTitle: TextView
    private lateinit var guideText: TextView
    private lateinit var begin: Column
    private lateinit var first: Button
    private lateinit var write: Button
    private val adapter = PeopleAdapter(ui)
    override val lowerEdge: View get() = list

    override fun create(): View {
        head.setPadding(ui.dp(20), 0, ui.dp(20), ui.dp(12))
        head.put(status)
        head.put(clock, 8).visibility = View.GONE
        held = head.point(R.drawable.ic_lock, "", R.style.Words_Soft, 8)
        archive = head.put(Column(ui)).apply { visibility = View.GONE }
        checkArchive()
        guide = head.put(Column(ui))
        guide.apply {
            put(ImageView(ui).apply { setImageResource(R.drawable.journey) }, 24)
            guideTitle = words("", R.style.Words_Title, 24)
            guideText = words("")
            begin = put(Column(ui)).apply {
                point(R.drawable.ic_qr, ui.getText(R.string.begin_1))
                point(R.drawable.ic_scan, ui.getText(R.string.begin_2))
                point(R.drawable.ic_edit, ui.getText(R.string.begin_3))
            }
            first = button(R.string.contact_add, icon = R.drawable.ic_add, above = 24) { ui.open(Place.ADD) }
            button(R.string.my_code_show, R.style.Action_Quiet, R.drawable.ic_qr) { ui.open(Place.MY_CODE) }
            button(R.string.how_title, R.style.Action_Quiet, R.drawable.ic_info) { ui.open(Place.HOW) }
        }
        list.id = R.id.list
        list.setPadding(0, 0, 0, ui.dp(88))
        list.addHeaderView(head, null, false)
        list.adapter = adapter
        list.setOnItemClickListener { _, _, position, _ ->
            adapter.at(position - list.headerViewsCount)?.let { ui.showChat(it.contact.id) }
        }
        write = Button(ui, null, 0, R.style.Action).apply {
            setText(R.string.message_new)
            setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.ic_edit, 0, 0, 0)
            elevation = ui.dp(3).toFloat()
            minimumHeight = ui.dp(56)
            setOnClickListener { ui.open(Place.PICK) }
        }
        val body = FrameLayout(ui).apply {
            addView(list)
            addView(WideFrame(ui).apply {
                addView(write, FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.BOTTOM or Gravity.END).apply { setMargins(ui.dp(16)) })
            }, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.BOTTOM))
        }
        return stacked(Bar(ui, ui.getText(R.string.chats_title), false), body)
    }

    override fun inset(edges: Rect) {
        super.inset(edges)
        if (view != null) (write.layoutParams as FrameLayout.LayoutParams).bottomMargin = ui.dp(16) + edges.bottom
    }

    override fun refresh() = load({ node -> node.chatList().let { Data(it.chats, it.contactCount, node.overview()) } }) { data ->
        status.show(Status.of(ui, data.overview))
        Status.clock(ui, data.overview).let { clock.visibility = if (it == null) View.GONE else View.VISIBLE; it?.let(clock::show) }
        held.visibility = if (data.overview.heldBack == 0) View.GONE else View.VISIBLE
        held.text = ui.resources.getQuantityString(R.plurals.held_back, data.overview.heldBack, data.overview.heldBack)
        guide.visibility = if (data.chats.isEmpty()) View.VISIBLE else View.GONE
        val alone = data.contacts == 0
        guideTitle.setText(if (alone) R.string.empty_no_contacts_title else R.string.empty_no_chats_title)
        guideText.setText(R.string.empty_no_chats_text)
        guideText.visibility = if (alone) View.GONE else View.VISIBLE
        begin.visibility = if (alone) View.VISIBLE else View.GONE
        first.setText(if (alone) R.string.contact_add else R.string.message_new)
        first.setOnClickListener { ui.open(if (alone) Place.ADD else Place.PICK) }
        write.visibility = if (data.chats.isEmpty()) View.GONE else View.VISIBLE
        adapter.show(data.chats.map { chat ->
            val time = Words.short(ui, Words.time(chat.last))
            if (chat.contact.state == ContactState.KEY_CHANGED) PersonRow(ui, chat.contact, time, chat.unread)
            else if (chat.last.state == MessageState.RECEIVED && chat.last.currentCode != true)
                PersonRow(chat.contact, preview(chat), Words.state(ui, chat.last), Words.stateSign(chat.last.state), time, chat.unread)
            else if (chat.last.state == MessageState.RECEIVED) PersonRow(chat.contact, preview(chat), "", 0, time, chat.unread)
            else PersonRow(chat.contact, text(R.string.preview_mine, preview(chat)), Words.state(ui, chat.last),
                Words.stateSign(chat.last.state), time, chat.unread)
        })
    }

    private fun checkArchive() {
        val context = ui.applicationContext
        ask({
            val source = context.getDatabasePath("dropnet.sqlite")
            LegacyImport.archive(source).isFile to source.isFile
        }) { (saved, pending) ->
            archive.removeAllViews()
            archive.visibility = if (saved || pending) View.VISIBLE else View.GONE
            if (pending) archive.words(R.string.archive_pending, R.style.Words_Problem)
            if (saved) {
                archive.words(R.string.archive_warning)
                archive.button(R.string.archive_delete, R.style.Action_Danger, R.drawable.ic_trash) {
                    ui.ask {
                        setTitle(R.string.archive_delete)
                        setMessage(R.string.archive_confirm)
                        setPositiveButton(R.string.delete) { _, _ ->
                            ask({ LegacyImport.deleteArchive(context.getDatabasePath("dropnet.sqlite")) }) { removed ->
                                if (!removed) ui.say(R.string.archive_failed)
                                checkArchive()
                            }
                        }
                        setNegativeButton(R.string.leave_it, null)
                    }
                }
            }
        }
    }

    private fun preview(chat: Chat) = Words.content(ui, chat.last).replace('\n', ' ')
}

/** Everybody the user knows here, and the way to add somebody. */
class ContactsTab(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private val list = WideList(ui)
    private val adapter = PeopleAdapter(ui)
    private lateinit var none: TextView
    override val lowerEdge: View get() = list

    override fun create(): View {
        val head = Column(ui)
        head.setPadding(ui.dp(20), 0, ui.dp(20), ui.dp(4))
        head.row(R.drawable.ic_qr, R.string.my_code_title, R.string.my_code_detail) { ui.open(Place.MY_CODE) }
        head.row(R.drawable.ic_add, R.string.contact_add, R.string.contact_add_detail) { ui.open(Place.ADD) }
        head.section(R.string.contacts_section, 20)
        none = head.words(R.string.contacts_none)
        list.id = R.id.list
        list.setPadding(0, 0, 0, ui.dp(16))
        list.addHeaderView(head, null, false)
        list.adapter = adapter
        list.setOnItemClickListener { _, _, position, _ ->
            adapter.at(position - list.headerViewsCount)?.let { ui.open(Place.CONTACT, ContactScreen.args(it.contact.id)) }
        }
        return stacked(Bar(ui, ui.getText(R.string.tab_contacts), false), list)
    }

    override fun refresh() = load({ it.contacts() }) { contacts ->
        none.visibility = if (contacts.isEmpty()) View.VISIBLE else View.GONE
        adapter.show(PersonRow.of(ui, contacts))
    }
}

/** Chooses who gets a new message; a text that came from another app waits in the field, it is never sent by itself. */
class PickScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private val list = WideList(ui)
    private val adapter = PeopleAdapter(ui)
    private lateinit var none: Column
    private lateinit var many: Button
    override val lowerEdge: View get() = list

    override fun create(): View {
        val shared = args.getString(TEXT)
        val head = Column(ui)
        head.setPadding(ui.dp(20), 0, ui.dp(20), ui.dp(4))
        if (shared != null) {
            head.words(R.string.pick_shared)
            head.words(shared, R.style.Words, 12).apply {
                maxLines = 4
                ellipsize = android.text.TextUtils.TruncateAt.END
                setBackgroundResource(R.drawable.panel)
                setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12))
            }
            head.space(12)
        }
        many = head.button(R.string.pick_many, R.style.Action_Quiet, R.drawable.ic_edit) {
            shared?.let { Memory.addToDraft(Memory.MANY, it) }
            ui.replace(this, Place.MANY)
        }
        many.visibility = View.GONE
        none = head.put(Column(ui)).apply {
            words(R.string.contacts_none)
            button(R.string.contact_add, icon = R.drawable.ic_add, above = 20) { ui.open(Place.ADD) }
        }
        list.id = R.id.list
        list.setPadding(0, 0, 0, ui.dp(16))
        list.addHeaderView(head, null, false)
        list.adapter = adapter
        list.setOnItemClickListener { _, _, position, _ ->
            adapter.at(position - list.headerViewsCount)?.let {
                shared?.let { text -> Memory.addToDraft(it.contact.id, text) }
                ui.showChat(it.contact.id)
            }
        }
        return stacked(Bar(ui, ui.getText(R.string.pick_title), true), list)
    }

    override fun refresh() = load({ it.contacts() }) { contacts ->
        none.visibility = if (contacts.isEmpty()) View.VISIBLE else View.GONE
        many.visibility = if (contacts.count { it.state == ContactState.VERIFIED } >= 2) View.VISIBLE else View.GONE
        adapter.show(PersonRow.of(ui, contacts.sortedBy { it.state != ContactState.VERIFIED }))
    }

    companion object {
        private const val TEXT = "text"
        fun args(text: String) = Bundle().apply { putString(TEXT, text) }
    }
}

/** Pick individually verified contacts. Confirm the final list before committing any messages. */
class ManyScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private val list = WideList(ui)
    private val adapter = PeopleAdapter(ui)
    private val footer = WideFrame(ui)
    private lateinit var count: TextView
    private lateinit var composer: Composer
    private var contacts = emptyList<Contact>()
    private val selected = args.getLongArray("selected")?.toMutableSet() ?: mutableSetOf<Long>()
    override val lowerEdge: View get() = footer

    override fun create(): View {
        val head = Column(ui).apply {
            setPadding(ui.dp(20), 0, ui.dp(20), ui.dp(8))
            words(R.string.pick_limit)
        }
        list.id = R.id.list
        list.addHeaderView(head, null, false)
        list.adapter = adapter
        list.setOnItemClickListener { _, _, position, _ ->
            val id = adapter.at(position - list.headerViewsCount)?.contact?.id ?: return@setOnItemClickListener
            if (!selected.remove(id)) {
                if (selected.size == MAX_RECIPIENTS) return@setOnItemClickListener ui.say(R.string.pick_limit)
                selected.add(id)
            }
            showSelection()
        }
        val bottom = Column(ui)
        count = bottom.words("", R.style.Words_Soft).apply {
            setPadding(ui.dp(20), ui.dp(4), ui.dp(20), 0)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        composer = Composer(ui, bottom, args, { selected.isNotEmpty() && Memory.MANY !in Memory.sending },
            { Memory.drafts[Memory.MANY] = it }, ::confirm)
        footer.addView(bottom)
        return stacked(Bar(ui, ui.getText(R.string.pick_many), true), list, footer)
    }

    override fun refresh() = load({ it.contacts().filter { c -> c.state == ContactState.VERIFIED } }) {
        contacts = it
        selected.retainAll(it.map { c -> c.id }.toSet())
        composer.show(Memory.drafts[Memory.MANY].orEmpty())
        showSelection()
    }

    private fun showSelection() {
        count.text = text(R.string.pick_count, selected.size)
        composer.update()
        adapter.show(contacts.map {
            if (it.id in selected) PersonRow(it, "", text(R.string.selected), R.drawable.ic_check, "", 0)
            else PersonRow(ui, it)
        })
    }

    override fun save(): Bundle {
        args.putLongArray("selected", selected.toLongArray())
        if (view != null) composer.save()
        return super.save()
    }

    private fun confirm(written: String, days: Int) {
        val people = contacts.filter { it.id in selected }
        ui.ask {
            setTitle(text(R.string.pick_count, people.size))
            setMessage(people.joinToString("\n") { it.name })
            setPositiveButton(R.string.send) { _, _ -> send(people, written, days) }
            setNegativeButton(R.string.leave_it, null)
        }
    }

    private fun send(people: List<Contact>, written: String, days: Int) {
        if (!Memory.sending.add(Memory.MANY)) return
        composer.update()
        ui.host.ask({ node ->
            val current = node.contacts().associateBy { it.id }
            if (people.any { current[it.id]?.key != it.key }) SendResult.NOT_VERIFIED
            else node.send(people.map { it.id }, written.trim(), days)
        }) { answer ->
            Memory.sending.remove(Memory.MANY)
            val result = answer.getOrNull()
            if (result == SendResult.SAVED && Memory.drafts[Memory.MANY] == written) Memory.drafts.remove(Memory.MANY)
            if (!ui.has(this)) Memory.listener?.invoke()
            else if (result == SendResult.SAVED) ui.close(this)
            else {
                ui.say(if (result == null) R.string.error_node else Words.notSent(result))
                refresh()
            }
        }
    }
}

/** [detail] is the last message, [state] what became of it or how sure the contact is, with its [sign]. */
class PersonRow(val contact: Contact, val detail: String, val state: String, val sign: Int, val time: String, val unread: Int) {
    constructor(ui: ScreenActivity, contact: Contact, time: String = "", unread: Int = 0) :
        this(contact, "", ui.getString(Words.contactState(contact.state)), Words.contactSign(contact.state), time, unread)

    companion object {
        fun of(ui: ScreenActivity, contacts: List<Contact>) = contacts.map { PersonRow(ui, it) }
    }
}

class PeopleAdapter(private val ui: ScreenActivity) : BaseAdapter() {
    private var rows = emptyList<PersonRow>()

    fun show(new: List<PersonRow>) { rows = new; notifyDataSetChanged() }
    fun at(position: Int): PersonRow? = rows.getOrNull(position)

    override fun getCount() = rows.size
    override fun getItem(position: Int) = rows[position]
    override fun getItemId(position: Int) = rows[position].contact.id
    override fun hasStableIds() = true

    override fun getView(position: Int, old: View?, parent: ViewGroup): View {
        val row = rows[position]
        val view = old ?: ui.layoutInflater.inflate(R.layout.row, parent, false)
        fun words(id: Int, text: String) = view.findViewById<TextView>(id).apply {
            this.text = text
            visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        }
        words(R.id.avatar, Words.initial(row.contact.name))
        words(R.id.name, row.contact.name)
        words(R.id.time, row.time)
        words(R.id.detail, row.detail)
        words(R.id.state, row.state).apply {
            val changed = row.contact.state == ContactState.KEY_CHANGED
            setTextColor(ui.getColorStateList(if (changed) R.color.alert_text else R.color.state_sign))
            if (row.sign != 0) text = ui.state(row.sign, row.state)
            contentDescription = row.state
        }
        words(R.id.unread, if (row.unread == 0) "" else ui.getString(R.string.number, row.unread)).contentDescription =
            ui.resources.getQuantityString(R.plurals.unread, row.unread, row.unread)
        return view
    }
}

private fun ViewGroup.MarginLayoutParams.setMargins(all: Int) = setMargins(all, all, all, all)
