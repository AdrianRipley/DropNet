// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.drawable.BitmapDrawable
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import org.dropnet.core.AddResult
import org.dropnet.core.Contact
import org.dropnet.core.ContactRules
import org.dropnet.core.ContactState
import org.dropnet.core.PublicIdentity

private fun ScreenActivity.nameField(name: String) = EditText(this).apply {
    setTextAppearance(R.style.Words)
    id = R.id.name_field
    setText(name)
    setHint(R.string.name_hint)
    setHintTextColor(getColor(R.color.ink_soft))
    inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PERSON_NAME or InputType.TYPE_TEXT_FLAG_CAP_WORDS
    imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
    importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
    filters = arrayOf(InputFilter.LengthFilter(ContactRules.MAX_NAME))
    minimumHeight = dp(48)
}

/** The safety number in its 13 groups, in short lines that two people can compare one after the other. */
@SuppressLint("ViewConstructor")
class SafetyNumber(private val ui: ScreenActivity) : LinearLayout(ui) {
    init {
        orientation = VERTICAL
        setBackgroundResource(R.drawable.panel)
        setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12))
    }

    fun show(key: PublicIdentity) {
        val number = key.safetyNumber()
        if (tag == number) return
        tag = number
        removeAllViews()
        // Every line has the same groups on every phone; only very large letters need shorter lines.
        val perLine = if (resources.configuration.fontScale > 1.4f && resources.configuration.screenWidthDp < 600) 2 else 3
        for (groups in number.split(" ").chunked(perLine)) addView(TextView(ui).apply {
            setTextAppearance(R.style.Words_Number)
            text = groups.joinToString("  ")
            gravity = Gravity.CENTER
            contentDescription = groups.joinToString(", ", transform = Words::spelled)
        }, LayoutParams(MATCH_PARENT, WRAP_CONTENT))
    }
}

/** One contact: whether the key is the right one, and what can be done about it. */
class ContactScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private val who = args.getLong(CONTACT)
    private var contact: Contact? = null
    private lateinit var bar: Bar
    private lateinit var page: WideScroll
    private lateinit var note: TextView
    private lateinit var state: TextView
    private lateinit var stop: Button
    private lateinit var useScan: Button
    private lateinit var write: Button
    private lateinit var explanation: TextView
    private lateinit var how: TextView
    private lateinit var number: SafetyNumber
    private lateinit var answers: Column
    override val lowerEdge: View get() = page

    override fun create(): View {
        bar = Bar(ui, "", true)
        page = ui.page {
            note = words("", above = 8).apply {
                setBackgroundResource(R.drawable.pill)
                setTextColor(ui.getColor(R.color.on_tint))
                setPadding(ui.dp(16), ui.dp(12), ui.dp(16), ui.dp(12))
                visibility = View.GONE
            }
            state = words("", R.style.Words_State, 12)
            write = button(R.string.message_write, icon = R.drawable.ic_edit, above = 16) { ui.showChat(who) }
            row(R.drawable.ic_qr, R.string.my_code_show, R.string.my_code_show_why) { ui.open(Place.MY_CODE) }

            section(R.string.number_title)
            explanation = words("")
            stop = button(R.string.stop_previous, R.style.Action_Danger) { stopPrevious() }
            useScan = button(R.string.use_scan, icon = R.drawable.ic_scan) { verifyScan() }
            how = words("")
            number = put(SafetyNumber(ui), 16)
            answers = put(Column(ui)).apply {
                button(R.string.number_same, icon = R.drawable.ic_check, above = 16) { confirm() }
                button(R.string.number_different, R.style.Action_Quiet) { different() }
            }

            space(20)
            row(R.drawable.ic_edit, R.string.rename) { rename() }
            row(R.drawable.ic_trash, R.string.remove, color = R.color.danger) { remove() }
        }
        return stacked(bar, page)
    }

    override fun refresh() = load({ node -> node.contact(who) }, ::show)

    private fun show(found: Contact?) {
        val person = found ?: return ui.close(this)
        val old = contact
        contact = person
        if (old != null && old.shownKey != person.shownKey) ui.say(R.string.number_new)
        bar.title.text = person.name
        val verified = person.state == ContactState.VERIFIED
        val changed = person.state == ContactState.KEY_CHANGED
        stop.visibility = if (changed) View.VISIBLE else View.GONE
        useScan.visibility = if (changed && args.getString(SCAN) == person.shownKey.contactCode()) View.VISIBLE else View.GONE
        note.visibility = args.getString(ADDED)?.let {
            note.text = Words.added(ui, AddResult.valueOf(it), person)
            View.VISIBLE
        } ?: View.GONE
        state.text = ui.state(Words.contactSign(person.state), text(Words.contactState(person.state)))
        state.contentDescription = text(Words.contactState(person.state))
        state.setTextColor(ui.getColorStateList(if (person.state == ContactState.KEY_CHANGED) R.color.danger else R.color.accent))
        write.visibility = if (verified) View.VISIBLE else View.GONE
        explanation.text = text(when (person.state) {
            ContactState.VERIFIED -> R.string.number_verified
            ContactState.PENDING -> R.string.number_pending
            ContactState.KEY_CHANGED -> R.string.number_changed
        }, person.name)
        how.visibility = if (verified) View.GONE else View.VISIBLE
        how.text = text(R.string.number_how, person.name)
        number.show(person.shownKey)
        answers.visibility = if (verified) View.GONE else View.VISIBLE
    }

    private fun stopPrevious() {
        ask({ it.cancelPending(who) }) { count ->
            ui.say(if (count > 0) R.string.previous_stopped else R.string.cancel_too_late)
            refresh()
        }
    }

    private fun verifyScan() {
        val shown = contact ?: return
        if (shown.shownKey.contactCode() == args.getString(SCAN)) verify(shown)
    }

    private fun verify(shown: Contact) {
        ask({ it.verify(who, shown.shownKey) }) { done ->
            if (done) {
                args.putString(ADDED, AddResult.ADDED.name)
                args.remove(SCAN)
                page.scrollTo(0, 0)
            }
            ui.say(if (done) R.string.confirm_done else R.string.number_new)
            refresh()
        }
    }

    /** The answer counts for the number that is on the screen, whatever happened to the contact meanwhile. */
    private fun confirm() {
        val shown = contact ?: return
        ui.ask {
            setTitle(text(R.string.confirm_title, shown.name))
            setMessage(R.string.confirm_text)
            setPositiveButton(R.string.confirm_yes) { _, _ -> verify(shown) }
            setNegativeButton(R.string.not_yet, null)
        }
    }

    private fun different() = ui.ask {
        setTitle(R.string.number_different)
        setMessage(R.string.number_different_text)
        setPositiveButton(R.string.ok, null)
    }

    private fun rename() {
        val person = contact ?: return
        val field = ui.nameField(person.name)
        field.setSelection(field.length())
        val content = Column(ui).apply { setPadding(ui.dp(20), 0, ui.dp(20), 0) }
        content.put(field)
        val problem = content.words("", R.style.Words_Problem).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE
            visibility = View.GONE
        }
        val question = ui.ask {
            setTitle(R.string.rename)
            setMessage(R.string.name_local)
            setView(content)
            setPositiveButton(R.string.save, null)
            setNegativeButton(R.string.not_now, null)
        }
        // Set here and not above: a refused name stays in the field, to be corrected.
        question.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val wanted = field.text.toString() // As it was when "Save" was pressed, whatever is typed meanwhile.
            ask({ it.rename(who, wanted) }) { result ->
                if (result == AddResult.NAME_TAKEN || result == AddResult.INVALID_NAME) {
                    problem.text = Words.added(ui, result, null)
                    problem.visibility = View.VISIBLE
                } else question.dismiss()
                refresh()
            }
        }
    }

    private fun remove() {
        val person = contact ?: return
        ui.ask {
            setTitle(text(R.string.remove_title, person.name))
            setMessage(text(R.string.remove_text, person.name))
            setPositiveButton(R.string.remove) { _, _ ->
                Memory.drafts.remove(who)
                ask({ it.removeContact(who) }) { refresh() }
            }
            setNegativeButton(R.string.leave_it, null)
        }
    }

    companion object {
        private const val CONTACT = "contact"
        private const val ADDED = "added"
        private const val SCAN = "confirmedScan"
        fun args(contact: Long, added: AddResult? = null, scan: String? = null) = Bundle().apply {
            putLong(CONTACT, contact)
            scan?.let { putString(SCAN, it) }
            added?.let { putString(ADDED, it.name) }
        }
    }
}

/** Only copied text. Never follow a URI or send the clipboard contents to another app. */
internal fun Context.pasteCode(take: (String) -> Unit, error: (Int) -> Unit) {
    val clip = getSystemService(ClipboardManager::class.java).primaryClip
    val text = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.toString()
    if (text.isNullOrBlank()) return error(R.string.paste_empty)
    val codes = Words.codes(text)
    if (codes.size > 1) return error(R.string.paste_several)
    val code = codes.firstOrNull() ?: text.trim(' ', '\t', '\r', '\n')
    if (code.length != PublicIdentity.PREFIX.length + 86) return error(R.string.added_bad_code)
    take(code)
}

/** A new contact: first the code, from the camera, the clipboard or a link, then the name. */
class AddScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var first: Column
    private lateinit var second: Column
    private lateinit var origin: TextView
    private lateinit var name: EditText
    private lateinit var save: Button
    private lateinit var problem: TextView
    private var saving = false
    override val lowerEdge: View get() = page

    /** Null until there is one that can be read. */
    private var code: String?
        get() = args.getString(CODE)
        set(value) = args.putString(CODE, value)

    /** The camera of this phone read it just now. Only then the question whether the person is here makes sense. */
    private var scanned: Boolean
        get() = args.getBoolean(SCANNED)
        set(value) = args.putBoolean(SCANNED, value)

    override fun create(): View {
        page = ui.page {
            problem = words("", R.style.Words_Problem).apply {
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE
                visibility = View.GONE
            }
            first = put(Column(ui)).apply {
                section(R.string.add_together, 16)
                words(R.string.add_together_text)
                if (ui.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY))
                    button(R.string.scan, icon = R.drawable.ic_scan, above = 16) { scan() }
                else words(R.string.scan_no_camera, R.style.Words_Soft)
                section(R.string.add_apart, 36)
                words(R.string.add_apart_text)
                button(R.string.paste, R.style.Action_Quiet, R.drawable.ic_paste, 16) { paste() }
            }
            second = put(Column(ui)).apply {
                origin = point(R.drawable.ic_check, "")
                section(R.string.name_label)
                name = put(ui.nameField(""), 4)
                words(R.string.name_local, R.style.Words_Soft, 4)
                save = button(R.string.add, above = 24) { save(false) }
                button(R.string.add_other_code, R.style.Action_Quiet) { code = null; say(null); refresh() }
            }
        }
        if (args.getBoolean(SCAN_FIRST)) { args.remove(SCAN_FIRST); page.post(::scan) }
        args.getString(GIVEN)?.let { args.remove(GIVEN); take(it, false) }
        return stacked(Bar(ui, ui.getText(R.string.contact_add), true), page)
    }

    override fun refresh() {
        first.visibility = if (code == null) View.VISIBLE else View.GONE
        second.visibility = if (code == null) View.GONE else View.VISIBLE
        origin.setText(if (scanned) R.string.code_scanned else R.string.code_received)
        save.isEnabled = !saving
        shown()
    }

    private fun scan() = ui.start(Intent(ui, ScanActivity::class.java), SCAN)

    override fun result(request: Int, data: Intent?) {
        if (request != SCAN || data == null) return
        data.getStringExtra(ScanActivity.EXTRA_TEXT)?.let { take(it, !data.getBooleanExtra(ScanActivity.PASTED, false)) }
    }

    private fun paste() = ui.pasteCode({ take(it, false) }, { say(text(it)) })

    /** Keeps the code only if the whole text is one: a problem with it is told now, not after the name was written. */
    private fun take(text: String, live: Boolean) {
        val found = text.trim(' ', '\t', '\r', '\n')
        ask({ node ->
            val key = runCatching { PublicIdentity.parse(found) }.getOrNull()
            if (key == null) AddResult.INVALID_CODE else if (key == node.me) AddResult.SELF else null
        }) { wrong ->
            code = if (wrong == null) found else null
            scanned = live && wrong == null
            say(wrong?.let { Words.added(ui, it, null) })
            refresh()
            if (wrong == null) name.requestFocus()
        }
    }

    private fun say(text: String?) {
        problem.text = text.orEmpty()
        problem.visibility = if (text == null) View.GONE else View.VISIBLE
        if (text != null) page.smoothScrollTo(0, 0)
    }

    /** [samePerson]: the user knows that a contact with this name gets another code. */
    private fun save(samePerson: Boolean) {
        val code = code ?: return
        val called = ContactRules.normalize(name.text.toString()) ?: return say(text(R.string.added_bad_name))
        say(null)
        ask({ node ->
            val key = PublicIdentity.parse(code)
            node.contacts().firstOrNull { ContactRules.sameName(it.name, called) }?.takeIf { it.key != key && it.pendingKey != key }
        }) { other ->
            if (this.code != code || ContactRules.normalize(name.text.toString()) != called || !ui.shows(this)) return@ask
            when {
                other != null && !samePerson -> askSamePerson(other.name)
                // The contact keeps the name it has, also if the new one was written in another way.
                scanned -> askInPerson(called, other?.name ?: called)
                else -> add(called, false)
            }
        }
    }

    /** Two people with the same name are common; a new code must not block the wrong one. [known]: the name as it is among the contacts. */
    private fun askSamePerson(known: String) = ui.ask {
        setTitle(text(R.string.same_name_title, known))
        setMessage(text(R.string.same_name_text, known))
        setPositiveButton(R.string.same_name_yes) { _, _ -> save(true) }
        setNegativeButton(R.string.same_name_no) { _, _ -> name.requestFocus() }
    }

    private fun askInPerson(called: String, shown: String) = ui.ask {
        setTitle(text(R.string.in_person_title, shown))
        setMessage(R.string.in_person_text)
        setPositiveButton(R.string.in_person_yes) { _, _ -> add(called, true) }
        setNegativeButton(R.string.in_person_no) { _, _ -> add(called, false) }
    }

    private fun add(called: String, inPerson: Boolean) {
        val code = code ?: return
        if (saving) return
        saving = true
        refresh()
        ui.host.ask({ it.addContact(called, code, inPerson) }) { result ->
            saving = false
            if (!ui.has(this)) return@ask
            refresh()
            val added = result.getOrElse { return@ask ui.say(R.string.error_node) }
            val contact = added.contact
            when (added.result) {
                AddResult.ADDED, AddResult.UNCHANGED, AddResult.REPLACED, AddResult.KEY_CHANGED ->
                    when {
                        contact == null -> ui.close(this)
                        inPerson && contact.state == ContactState.VERIFIED && added.result == AddResult.ADDED ->
                            ui.replace(this, Place.CHAT, ChatScreen.args(contact.id))
                        else -> ui.replace(this, Place.CONTACT, ContactScreen.args(contact.id, added.result,
                            if (inPerson && contact.state == ContactState.KEY_CHANGED) code else null))
                    }
                AddResult.DUPLICATE_KEY, AddResult.SELF, AddResult.INVALID_CODE, AddResult.INVALID_NAME, AddResult.NAME_TAKEN ->
                    say(Words.added(ui, added.result, null))
            }
        }
    }

    companion object {
        private const val SCAN = 10
        private const val CODE = "code"
        private const val SCANNED = "scanned"
        private const val SCAN_FIRST = "scan"
        private const val GIVEN = "given"
        fun scanning() = Bundle().apply { putBoolean(SCAN_FIRST, true) }

        /** A code from outside, for example a link: never more than "received in another way". */
        fun given(text: String) = Bundle().apply {
            // A link may wait under the welcome screen in the saved state. Keep an invalid link invalid.
            putString(GIVEN, text.takeIf { it.length == PublicIdentity.PREFIX.length + 86 }.orEmpty())
        }
    }
}

/** What the other person scans, and the number they may ask for. */
class MyCodeScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var content: Column
    private lateinit var none: Column
    private lateinit var picture: ImageView
    private lateinit var number: SafetyNumber
    private var code = ""
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            none = put(Column(ui)).apply {
                words(R.string.send_no_identity)
                button(R.string.explain) { ui.open(Place.IDENTITY) }
                visibility = View.GONE
            }
            content = put(Column(ui)).apply {
                // Always dark on white: many cameras do not read a light code on a dark ground.
                picture = ImageView(ui).apply {
                    setBackgroundResource(R.drawable.paper)
                    contentDescription = ui.getString(R.string.my_code_picture)
                    scaleType = ImageView.ScaleType.CENTER
                }
                addView(picture, LinearLayout.LayoutParams(side(), side()).apply { gravity = Gravity.CENTER_HORIZONTAL; topMargin = ui.dp(4) })
                words(R.string.my_code_text, above = 16)
                if (ui.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY))
                    button(R.string.scan_other, icon = R.drawable.ic_scan, above = 20) { ui.open(Place.ADD, AddScreen.scanning()) }
                button(R.string.my_code_share, R.style.Action_Quiet, R.drawable.ic_share) { ui.shareText(text(R.string.my_code_message, code)) }
                button(R.string.my_code_copy, R.style.Action_Quiet, R.drawable.ic_copy) { ui.copy(code) }
                section(R.string.my_number_title)
                words(R.string.my_number_text)
                number = put(SafetyNumber(ui), 16)
            }
        }
        return stacked(Bar(ui, ui.getText(R.string.my_code_title), true), page)
    }

    /** As large as fits without scrolling, in every orientation. */
    private fun side(): Int = ui.resources.configuration.let { ui.dp(minOf(it.screenWidthDp - 40, it.screenHeightDp - 120, 360).coerceAtLeast(180)) }

    override fun refresh() = load({ node -> node.me?.let { it to it.contactCode() } }) { mine ->
        content.visibility = if (mine == null) View.GONE else View.VISIBLE
        none.visibility = if (mine == null) View.VISIBLE else View.GONE
        if (mine != null && code != mine.second) {
            code = mine.second
            number.show(mine.first)
            val size = side() - ui.dp(16)
            Aside.run({ Qr.bitmap(mine.second, size) }) { bitmap: Bitmap? ->
                picture.setImageDrawable(bitmap?.let { BitmapDrawable(ui.resources, it) })
            }
        }
    }
}

/** The keys of this installation cannot be used. */
class IdentityScreen(ui: ScreenActivity, args: Bundle) : Screen(ui, args) {
    private lateinit var page: WideScroll
    private lateinit var title: TextView
    private lateinit var text: TextView
    private lateinit var retry: Button
    private lateinit var replace: Button
    override val lowerEdge: View get() = page

    override fun create(): View {
        page = ui.page {
            title = words("", R.style.Words_Title, 8).also(::heading)
            text = words("", above = 12)
            retry = button(R.string.identity_retry, above = 16) {
                retry.isEnabled = false
                replace.isEnabled = false
                ui.host.retryIdentity { ok ->
                    if (ui.has(this@IdentityScreen)) {
                        retry.isEnabled = true
                        replace.isEnabled = true
                        if (!ok) ui.say(R.string.error_node)
                        refresh()
                    }
                }
            }
            replace = button(R.string.identity_new, icon = R.drawable.ic_lock, above = 24) { confirm() }
        }
        return stacked(Bar(ui, ui.getText(R.string.identity_title), true), page)
    }

    override fun refresh() {
        val problem = ui.host.identityProblem ?: return ui.close(this)
        val lost = problem == Host.IdentityProblem.LOST
        title.setText(if (lost) R.string.identity_lost_title else R.string.identity_unreadable_title)
        text.setText(if (lost) R.string.identity_lost_text else R.string.identity_unreadable_text)
        replace.visibility = if (lost) View.VISIBLE else View.GONE
        shown()
    }

    private fun confirm() = ui.ask {
        setTitle(R.string.identity_new_title)
        setMessage(R.string.identity_new_text)
        setPositiveButton(R.string.identity_new) { _, _ ->
            retry.isEnabled = false
            replace.isEnabled = false
            ui.host.replaceIdentity { ok ->
                if (!ui.isDestroyed) ui.say(if (ok) R.string.identity_new_done else R.string.identity_new_failed)
                if (ui.has(this@IdentityScreen)) {
                    retry.isEnabled = true
                    replace.isEnabled = true
                    refresh()
                }
            }
        }
        setNegativeButton(R.string.not_now, null)
    }
}
