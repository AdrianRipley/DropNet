// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.app.Activity
import android.app.Instrumentation.ActivityMonitor
import android.app.Instrumentation.ActivityResult
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.system.Os
import org.dropnet.core.ChatMessage
import org.dropnet.core.ContactState
import org.dropnet.core.Imported
import org.dropnet.core.LocalIdentity
import org.dropnet.core.MessageState
import org.dropnet.core.PublicIdentity
import org.dropnet.demo.InventedNode.Companion.DAY
import org.dropnet.demo.InventedNode.Companion.HOUR
import org.dropnet.demo.InventedNode.Companion.MINUTE
import java.io.File

/** The screens on an invented node (see [Host.replacement]). */
object ScreenCheck {
    private lateinit var on: ScreenDriver
    private lateinit var host: InventedHost

    fun run(test: SelfTestInstrumentation) {
        on = ScreenDriver(test)
        val failures = ArrayList<String>()
        try {
            for ((name, part) in listOf(
                "first start" to ::firstStart, "my code" to ::myCode, "scanned in person" to ::scanned, "links" to ::links, "pasted" to ::pasted,
                "every outcome of adding" to ::outcomes, "similar names" to ::similarNames, "verification" to ::verification, "chats" to ::chats,
                "writing" to ::writing, "separate messages" to ::separateMessages, "earlier codes" to ::earlierCodes, "first message" to ::firstMessage, "notification" to ::notification, "back" to ::back,
                "long conversation" to ::longConversation, "not verified" to ::notVerified, "status" to ::status, "network" to ::network,
                "files" to ::files, "slow files" to ::slowFiles, "identity" to ::identity, "shared text" to ::sharedText, "shared file" to ::sharedFile, "erase" to ::erase, "kept state" to ::keptState,
            ).filter { test.part == null || test.part == it.first }.also { check(it.isNotEmpty()) { "no part ${test.part}" } }) try { fresh(); part() } catch (failure: Throwable) {
                val line = failure.stackTrace.firstOrNull { it.className.startsWith(ScreenCheck::class.java.name) }?.lineNumber
                failures += "$name, line $line: ${failure.javaClass.simpleName} ${failure.message}"
                on.keep("failed-$name")
            }
        } finally {
            on.closeAll()
            clean()
            Host.replacement = null
        }
        on.keepText("failures.txt", failures.joinToString("\n\n"))
        check(failures.isEmpty()) { failures.joinToString("\n\n") }
    }

    private fun clean() = on.test.runOnMainSync { Memory.clear(); Memory.busy = false; Choices.clear(on.context) }

    /** Every part begins with a new node and after the first start. */
    private fun fresh() {
        on.closeAll()
        clean()
        on.test.runOnMainSync { host = InventedHost(); Host.replacement = host; Choices.setWelcomed(on.context) }
    }

    private val node get() = host.node
    private fun newCode() = LocalIdentity.generate().public.contactCode()
    private fun person(name: String) = node.people.first { it.name == name }

    private fun populate() = host.live {
        val marta = person("Marta", ContactState.VERIFIED)
        val luca = person("Luca", ContactState.VERIFIED)
        person("Nonna Rosa", ContactState.PENDING)
        val sam = person("Sam", ContactState.KEY_CHANGED)
        letter(sam, "Tomorrow at the market?", 9 * DAY, MessageState.RECEIVED)
        letter(luca, "Ho trovato le tue chiavi, te le porto domenica", 27 * HOUR, MessageState.RECEIVED)
        letter(marta, "Ciao! Qui non prende il telefono, ma i messaggi arrivano lo stesso.", 2 * DAY + HOUR, MessageState.RECEIVED, late = 20 * HOUR)
        letter(marta, "Che bello. Quando torni?", 2 * DAY, MessageState.DELIVERED)
        letter(marta, "Avevo scritto anche lunedì", 2 * DAY - MINUTE, MessageState.EXPIRED)
        letter(marta, "", 26 * HOUR, MessageState.RECEIVED, unsupported = true)
        letter(marta, "Porto io il pane", 25 * HOUR, MessageState.CANCELLED)
        letter(marta, "Sabato, verso le sei. Ci vediamo alla fontana e poi andiamo insieme?", 3 * MINUTE, MessageState.RECEIVED)
        letter(marta, "Perfetto, ci sono", 2 * MINUTE, MessageState.TRAVELLING, 2)
        letter(marta, "Porta anche una torcia", MINUTE, MessageState.WAITING)
    }

    // First start

    private fun firstStart() {
        on.test.runOnMainSync {
            Choices.clear(on.context)
            host.participating = false
            on.context.getSharedPreferences("screens", 0).edit().putString("welcomed", "invalid").apply()
        }
        on.open()
        on.see(R.string.welcome_title)
        on.reach(on.words(R.string.welcome_2))
        on.look("01-welcome-what")
        check(!host.participating && !Choices.askedNotifications(on.context))
        on.turned { on.see(R.string.welcome_title) }
        on.reach(on.words(R.string.not_now))
        on.see(R.string.permissions_later)
        on.look("03-welcome-permissions")
        on.tap(R.string.not_now)
        on.see(R.string.empty_no_contacts_title)
        check(!host.participating) { "a refusal was taken for a yes" }
        check(Choices.welcomed(on.context))

        on.closeAll()
        on.test.runOnMainSync { Choices.clear(on.context) }
        on.open()
        on.reach(on.words(R.string.only_open))
        on.tap(R.string.only_open)
        on.see(R.string.empty_no_contacts_title)
        check(host.participating && !host.background && !Choices.askedNotifications(on.context))
        on.test.runOnMainSync {
            host.missing = InventedHost.BLUETOOTH
            (on.speaking as MainActivity).onRequestPermissionsResult(1, host.missing.toTypedArray(), intArrayOf(-1, -1))
        }
        on.see(R.string.denied_text)
        on.see(R.string.open_settings)
        on.tap(R.string.not_now)
        on.test.runOnMainSync {
            host.missing = emptyList()
            (on.speaking as MainActivity).onRequestPermissionsResult(2, emptyArray(), intArrayOf())
        }
        on.see(R.string.permission_notifications)
        check(host.participating && !host.background)
        on.tap(R.string.not_now)
        on.closeAll()
        on.test.runOnMainSync { Choices.clear(on.context); host.missing = emptyList(); host.participating = false }
        on.open()
        on.reach(on.words(R.string.also_background))
        on.tap(R.string.also_background)
        on.see(R.string.empty_no_contacts_title)
        check(host.participating && host.background)
        on.look("04-chats-empty")
        on.tap(R.string.how_title)
        on.see(R.string.how_1)
        on.look("05-how-it-works")
        on.reach(on.words(R.string.limits_1))
        on.reach(on.words(R.string.limits_2))
        on.back()
        on.see(R.string.empty_no_contacts_title)
    }

    // Contacts

    private fun myCode() {
        on.open()
        on.tap(R.string.tab_contacts)
        on.tap(R.string.my_code_title)
        on.see(R.string.my_code_picture)
        on.until("a camera can read the code") { on.codeOnScreen() == node.me!!.contactCode() }
        on.look("06-my-code")
        on.seeText(spelledLine(node.me!!))
        on.back()
        on.see(R.string.contacts_none)
        on.look("07-contacts-empty")
        on.back()
        on.see(R.string.empty_no_contacts_title)
    }

    /** The first line of a safety number as a screen reader says it. */
    private fun spelledLine(key: PublicIdentity): String {
        val large = on.speaking.resources.configuration.let { it.fontScale > 1.4f && it.screenWidthDp < 600 }
        return key.safetyNumber().split(" ").take(if (large) 2 else 3).joinToString(", ") { it.toList().joinToString(" ") }
    }

    private fun scanning(text: String, pasted: Boolean = false, action: () -> Unit) {
        val monitor = ActivityMonitor(ScanActivity::class.java.name,
            ActivityResult(Activity.RESULT_OK, Intent().putExtra(ScanActivity.EXTRA_TEXT, text).putExtra(ScanActivity.PASTED, pasted)), true)
        on.test.addMonitor(monitor)
        try { action(); on.until("the camera was opened") { monitor.hits == 1 } } finally { on.test.removeMonitor(monitor) }
    }

    private fun scanned() {
        on.open()
        on.tap(R.string.contact_add)
        on.see(R.string.add_apart)
        on.look("08-add-contact")
        scanning(newCode(), pasted = true) { on.tap(R.string.scan) }
        on.see(R.string.code_received)
        on.tap(R.string.add_other_code)
        scanning(newCode()) { on.tap(R.string.scan) }
        on.see(R.string.code_scanned)
        on.type("Marta")
        on.turned { on.see(R.string.code_scanned); check(on.written() == "Marta") { "the name was lost" } }
        on.look("09-add-contact-name")
        on.tap(R.string.add)
        on.see(R.string.in_person_title, "Marta")
        check(node.people.isEmpty()) { "added before the answer" }
        on.look("10-add-contact-in-person")
        on.tap(R.string.in_person_yes)
        on.see(R.string.chat_empty, "Marta")
        on.see(R.string.send)
        check(person("Marta").state == ContactState.VERIFIED)
        on.look("11-contact-verified")
        // The other half: the other person scans too.
        on.tap(R.string.my_code_show)
        on.see(R.string.my_code_picture)
        on.back()
        on.see(R.string.send)

        on.back()
        on.see(R.string.empty_no_chats_title)
        on.tap(R.string.tab_contacts)
        on.tap(R.string.contact_add)
        scanning(newCode()) { on.tap(R.string.scan) }
        on.type("Luca")
        on.tap(R.string.add)
        on.tap(R.string.in_person_no)
        on.see(R.string.added_pending, "Luca")
        check(person("Luca").state == ContactState.PENDING) { "a code seen elsewhere was taken as verified" }
    }

    private fun link(code: String) = on.open(Intent(Intent.ACTION_VIEW, Uri.parse(code)).setPackage(on.context.packageName))

    private fun links() {
        link(newCode())
        on.see(R.string.code_received)
        check(node.people.isEmpty()) { "a link added a contact by itself" }
        on.type("Anna")
        on.tap(R.string.add)
        on.see(R.string.added_pending, "Anna")
        check(person("Anna").state == ContactState.PENDING) { "a link gave a verified contact" }
        // While the app is already open.
        link("dropnet:1:broken")
        on.see(R.string.added_bad_code)
        on.look("12-add-contact-problem")
        on.back()
        on.gone(R.string.added_bad_code)
        // A link is a code and nothing else.
        link(newCode() + ".")
        on.see(R.string.added_bad_code)
    }

    private fun pasted() {
        fun paste(text: String) {
            on.test.runOnMainSync { on.context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("", text)) }
            on.tap(R.string.paste)
        }
        on.open()
        on.tap(R.string.tab_contacts)
        on.tap(R.string.contact_add)
        paste("One is ${newCode()} and the other ${newCode()}")
        on.see(R.string.paste_several)
        check(on.field() == null) { "one of two codes was chosen" }
        val code = newCode()
        paste("$code==")
        on.see(R.string.added_bad_code)
        check(on.field() == null)
        paste("This is my code: $code. Once more: $code.")
        on.see(R.string.code_received)
    }

    private fun outcomes() {
        populate()
        fun add(code: String, name: String) {
            link(code)
            // After a refusal the page before is still there with its name: only the new one has a code and an empty field.
            on.until("a new page for the name") { on.find(on.words(R.string.code_received)) != null && on.field() != null && on.written().isEmpty() }
            on.type(name)
            on.tap(R.string.add)
        }
        link(node.me!!.contactCode())
        on.see(R.string.added_self)
        add(newCode(), "   ")
        on.see(R.string.added_bad_name)
        add(person("Marta").key.contactCode(), "Someone else")
        on.see(R.string.added_duplicate)
        add(person("Marta").key.contactCode(), "Marta")
        on.see(R.string.added_unchanged, "Marta")
        add(person("Nonna Rosa").key.contactCode(), "Nonna Rosa")
        on.see(R.string.added_still_pending, "Nonna Rosa")
        add(person("Sam").pendingKey!!.contactCode(), "Sam")
        on.see(R.string.added_still_changed, "Sam")

        val new = newCode()
        add(new, "Nonna Rosa")
        on.see(R.string.same_name_title, "Nonna Rosa")
        on.tap(R.string.same_name_yes)
        on.see(R.string.added_replaced, "Nonna Rosa")
        check(person("Nonna Rosa").key.contactCode() == new)

        // Another person with the name of a verified contact must not block that contact.
        add(newCode(), "Luca")
        on.see(R.string.same_name_title, "Luca")
        on.look("13-same-name")
        on.tap(R.string.same_name_no)
        check(person("Luca").state == ContactState.VERIFIED)
        on.tap(R.string.add)
        on.tap(R.string.same_name_yes)
        on.see(R.string.added_changed, "Luca")
        check(person("Luca").state == ContactState.KEY_CHANGED)
        on.look("14-contact-key-changed")
        val old = person("Luca").key
        add(old.contactCode(), "Luca")
        on.see(R.string.added_changed, "Luca")
        check(person("Luca").state == ContactState.KEY_CHANGED && person("Luca").shownKey == old)
        check(on.find(on.words(R.string.use_scan)) == null)
        host.live {
            val blocked = people.first { it.key == old }
            letter(blocked, "one", MINUTE, MessageState.WAITING)
            letter(blocked, "two", MINUTE, MessageState.TRAVELLING, 1)
        }
        on.reach(on.words(R.string.stop_previous))
        on.tap(R.string.stop_previous)
        on.until("both previous messages stopped") { node.letters.takeLast(2).all { it.state == MessageState.CANCELLED } }
        check(person("Luca").state == ContactState.KEY_CHANGED)
    }

    /** Upper and lower case and wide letters do not make another name: a text must not go to the wrong one of two. */
    private fun similarNames() {
        host.live { person("Luca", ContactState.VERIFIED); person("Marta", ContactState.VERIFIED) }
        for (name in listOf("luca", "ＬＵＣＡ")) {
            link(newCode())
            on.see(R.string.code_received)
            on.type(name)
            on.tap(R.string.add)
            on.see(R.string.same_name_title, "Luca")
            on.tap(R.string.same_name_no)
            check(node.people.size == 2 && person("Luca").state == ContactState.VERIFIED) { "\"$name\" was added" }
            // The arrow of the page: the button of the system would first close the keyboard, if it is back by then.
            on.tap(R.string.back)
            on.see(R.string.empty_no_chats_title)
        }
        // Scanned from the phone of the person: still one contact, blocked until explicitly confirmed.
        on.open()
        on.tap(R.string.tab_contacts)
        on.tap(R.string.contact_add)
        scanning(newCode()) { on.tap(R.string.scan) }
        on.type("luca")
        on.tap(R.string.add)
        on.tap(R.string.same_name_yes)
        on.see(R.string.in_person_title, "Luca")
        on.tap(R.string.in_person_yes)
        on.see(R.string.added_changed, "Luca")
        check(node.people.size == 2 && person("Luca").state == ContactState.KEY_CHANGED)
        val scanned = person("Luca").shownKey
        on.reach(on.words(R.string.use_scan))
        on.tap(R.string.use_scan)
        on.until("confirmed the scanned code") { person("Luca").state == ContactState.VERIFIED && person("Luca").key == scanned }

        on.back()
        on.see(R.string.my_code_title)
        on.reach("Marta")
        on.tapText("Marta")
        on.tap(R.string.rename)
        for (name in listOf("luca", "ＬＵＣＡ")) {
            on.type(name)
            on.tap(R.string.save)
            on.see(R.string.name_taken)
            // The warning may still be there from the name before.
            on.until("\"$name\" is still written") { on.written() == name }
            check(node.people.any { it.name == "Marta" }) { "renamed to \"$name\"" }
            on.type("Marta")
        }
        on.type("  ")
        on.tap(R.string.save)
        on.see(R.string.added_bad_name)
        // Its own name in another way is not taken.
        on.type("MARTA")
        on.tap(R.string.save)
        on.gone(R.string.save)
        on.seeText("MARTA")
        check(node.people.map { it.name }.toSet() == setOf("Luca", "MARTA"))
    }

    private fun verification() {
        populate()
        on.open()
        on.tap(R.string.tab_contacts)
        on.reach("Nonna Rosa")
        on.look("15-contacts")
        on.tapText("Nonna Rosa")
        on.see(R.string.number_same)
        on.seeText(spelledLine(person("Nonna Rosa").key))
        on.look("16-contact-to-verify")
        on.tap(R.string.number_same)
        on.see(R.string.confirm_yes)
        on.look("17-verify-question")
        // The key changes while the question is open: the answer is about the number that was shown.
        host.live(quietly = true) {
            val old = person("Nonna Rosa", ContactState.PENDING)
            val place = people.indexOfFirst { it.name == "Nonna Rosa" && it.id != old.id }
            val id = people[place].id
            people.removeAll { it.name == "Nonna Rosa" }
            people += org.dropnet.core.Contact(id, "Nonna Rosa", old.key, ContactState.PENDING, null)
        }
        on.tap(R.string.confirm_yes)
        on.until("the new number is shown") { on.find(spelledLine(person("Nonna Rosa").key)) != null }
        check(person("Nonna Rosa").state == ContactState.PENDING) { "verified a key that was never shown" }
        on.tap(R.string.number_same)
        on.tap(R.string.confirm_yes)
        on.see(R.string.message_write)
        on.see(R.string.added_verified, "Nonna Rosa")
        check(person("Nonna Rosa").state == ContactState.VERIFIED)

        on.tap(R.string.rename)
        on.see(R.string.save)
        on.type("Marta")
        on.tap(R.string.save)
        on.see(R.string.name_taken)
        check(on.written() == "Marta") { "the refused name was lost" }
        on.type("Rosa")
        on.look("18-rename")
        on.tap(R.string.save)
        on.seeText("Rosa")
        on.tap(R.string.remove)
        on.see(R.string.remove_title, "Rosa")
        on.see(R.string.remove_text, "Rosa")
        on.tap(R.string.remove)
        on.see(R.string.my_code_title)
        check(node.people.none { it.name == "Rosa" || it.name == "Nonna Rosa" })
    }

    // Messages

    private fun chats() {
        populate()
        host.live { heldBack = 1 }
        on.open()
        on.seeText("Marta")
        on.seeText(on.speaking.resources.getQuantityString(R.plurals.held_back, 1, 1))
        on.look("19-chats")
        // Closed again, then left for another app, before anything could be read.
        host.busy {
            on.tapText("Marta")
            on.see(R.string.contact_details)
            on.back()
        }
        host.live { check(overview().unread == 5) { "what was never on the screen counts as read" } }
        host.busy {
            on.tapText("Marta")
            on.see(R.string.contact_details)
            on.leave()
        }
        repeat(3) { host.live { check(overview().unread == 5) { "what came while the app was away counts as read" } }; on.settle() }
        on.comeBack()
        on.seePart("Porta anche una torcia")
        on.look("20-conversation")
        on.until("the oldest message comes into view") { on.finds("Ciao! Qui") || run { on.scroll(false); false } }
        on.until("the messages count as read") { node.overview().unread == 2 }
        on.look("21-conversation-older")
        val before = on.top("Perfetto, ci sono")
        host.changed()
        on.settle()
        check(on.top("Perfetto, ci sono") == before) { "a change moved what was being read" }
        on.scroll()
        message("Perfetto, ci sono")
        on.see(R.string.meaning_travelling)
        on.seeText(on.speaking.resources.getQuantityString(R.plurals.state_travelling_by, 2, 2))
        on.look("22-message-details")
        on.tap(R.string.close)
        on.gone(R.string.meaning_travelling)
        on.back()
        on.tap(R.string.message_new)
        on.see(R.string.pick_title)
        on.look("23-choose-contact")
    }

    /** Opens the details of the message with this text. */
    private fun message(text: String) = on.until("open the message \"$text\"") {
        on.tapPart(text)
    }

    private fun earlierCodes() {
        host.live {
            val contact = person("Contact", ContactState.VERIFIED)
            val now = System.currentTimeMillis()
            letters += ChatMessage(1, contact.id, "Imported", now, now, now, MessageState.DELIVERED, 1, currentCode = null)
            letters += ChatMessage(2, contact.id, "Prior", now + 1, now + 1, now + 1, MessageState.DELIVERED, 1, currentCode = false)
        }
        on.open()
        val delivered = on.words(R.string.state_delivered)
        on.see(R.string.earlier_code, delivered)
        on.tapText("Contact")
        on.seePart(on.words(R.string.earlier_code, delivered))
        on.seePart(on.words(R.string.unknown_code, delivered))
        message("Prior")
        on.see(R.string.earlier_code, delivered)
        on.see(R.string.meaning_delivered)
    }

    private fun separateMessages() {
        populate()
        on.open()
        on.tap(R.string.message_new)
        on.tap(R.string.pick_many)
        on.see(R.string.pick_count, 0)
        check(on.find("Sam") == null && on.find("Nonna Rosa") == null)
        on.tapText("Luca")
        on.see(R.string.pick_count, 1)
        on.tapText("Marta")
        on.see(R.string.pick_count, 2)
        on.type("Separate copies")
        on.turned { on.see(R.string.pick_count, 2); check(on.written() == "Separate copies") }
        val before = node.letters.size
        on.tap(R.string.send)
        on.see(R.string.pick_count, 2)
        on.tap(R.string.leave_it)
        check(node.letters.size == before)
        on.tap(R.string.send)
        on.see(R.string.leave_it)
        on.tap(R.string.send)
        on.see(R.string.tab_chats)
        val sent = node.letters.drop(before)
        check(sent.size == 2 && sent.map { it.contact }.toSet() == setOf(person("Luca").id, person("Marta").id))
        check(sent.all { it.text == "Separate copies" && it.state == MessageState.WAITING })
    }

    private fun writing() {
        populate()
        on.open()
        on.tapText("Marta")
        on.see(R.string.send)
        val before = node.letters.size
        val text = "Arrivo alle sei è già buio 🔦"
        on.type(text)
        on.look("24-writing")
        if (Build.VERSION.SDK_INT >= 30) on.keyboard { free ->
            on.keep("24-writing-keyboard")
            if (free == null) return@keyboard
            on.until("the field and the last message stay above the keyboard") {
                val field = on.area("Arrivo alle sei")!!
                field.bottom <= free && on.area("Porta anche una torcia")!!.bottom <= field.top
            }
        }
        on.turned { on.until("the text survives turning") { on.written() == text } }
        on.awayAndBack()
        on.until("the text survives the background") { on.written() == text }
        on.tap(R.string.contact_details)
        on.see(R.string.number_title)
        on.backFrom(R.string.number_title)
        on.until("the text survives another screen") { on.written() == text }
        host.live { letter(people.first { it.name == "Marta" }, "Sono già qui", 0, MessageState.RECEIVED) }
        on.seePart("Sono già qui")
        check(on.written() == text) { "a new message took the text away" }

        on.tap(R.string.lifetime_button, Words.days(on.speaking, 3))
        on.see(R.string.lifetime_title)
        on.look("25-lifetime")
        on.tapText(Words.days(on.speaking, 1))
        on.tap(R.string.send)
        on.until("the message is saved") { node.letters.size == before + 2 }
        on.until("the field is empty") { on.written().isEmpty() }
        val sent = node.letters.last()
        check(sent.text == text && sent.expires - sent.created == DAY) { "sent \"${sent.text}\"" }

        message(text)
        on.see(R.string.meaning_waiting)
        on.tap(R.string.message_cancel)
        on.see(R.string.cancel_title)
        on.tap(R.string.message_cancel)
        on.until("the message is cancelled") { node.letters.last().state == MessageState.CANCELLED }
        on.seePart(on.words(R.string.state_cancelled))
        message(text)
        on.see(R.string.meaning_cancelled)
        on.tap(R.string.delete)
        on.see(R.string.delete_title)
        on.tap(R.string.delete)
        on.until("the message is gone") { node.letters.none { it.id == sent.id } && !on.finds(text) }

        // 800 bytes, not characters.
        on.type("è".repeat(395))
        on.see(R.string.room_left, 10, 800)
        on.type("è".repeat(401))
        on.see(R.string.room_over, 2)
        check(!on.enabled(R.string.send)) { "a text that is too long can be sent" }
        on.look("26-too-long")
        on.type("è".repeat(400))
        host.live { full = true }
        on.tap(R.string.send)
        on.until("the text stays when nothing was sent") { on.enabled(R.string.send) && on.written().length == 400 }
        check(node.letters.none { it.text.startsWith("èè") })
    }

    /** Two people at a table: what each step says while it works, and when it does not. */
    private fun firstMessage() {
        host.live { person("Marta", ContactState.VERIFIED); encounters = 0 }
        on.open()
        on.see(R.string.status_on_alone)
        on.see(R.string.empty_no_chats_title)
        on.look("44-no-chats")
        on.tap(R.string.message_new)
        on.tapText("Marta")
        on.see(R.string.chat_empty, "Marta")
        on.look("45-first-conversation")
        on.type("Ci sei?")
        on.tap(R.string.send)
        on.see(R.string.chat_waiting, "Marta")
        on.see(R.string.status_on_alone)
        on.look("46-first-waiting")
        // Something is missing here: that comes first, with the button that puts it right.
        host.radio = Host.Radio.BLUETOOTH_OFF
        host.changed()
        on.see(R.string.status_bluetooth)
        on.see(R.string.turn_on)
        check(on.find(on.words(R.string.chat_waiting, "Marta")) == null) { "two pieces of advice at once" }
        on.look("47-first-waiting-bluetooth-off")
        host.radio = Host.Radio.ON
        val mine = node.letters.last().id
        host.live { setState(mine, MessageState.TRAVELLING, 1); encounters = 1 }
        on.see(R.string.chat_travelling, "Marta")
        on.see(R.string.message_help)
        on.look("48-first-travelling")
        host.radio = Host.Radio.NO_PERMISSION
        host.changed()
        on.see(R.string.status_permission)
        host.participate(false, false)
        on.see(R.string.status_stopped)
        host.radio = Host.Radio.ON
        host.participate(true, false)
        // Once something has arrived there is no more need for advice.
        host.live { letter(people.first(), "Eccomi", 0, MessageState.RECEIVED) }
        on.seePart("Eccomi")
        on.until("the advice is gone") { on.find(on.words(R.string.chat_travelling, "Marta")) == null }
        on.back()
        host.live { encounters = 0 }
        on.tap(R.string.tab_network)
        on.seePart(on.words(R.string.met_none_check))
        on.look("49-network-alone")
        host.radio = Host.Radio.BLUETOOTH_OFF
        host.changed()
        on.until("only what is missing here is told") { on.find(on.words(R.string.status_bluetooth)) != null && !on.finds(on.words(R.string.met_none_check)) }
    }

    /** Whoever looks at the screen when a notification is tapped must not see who has written, nor what. */
    private fun notification() {
        populate()
        on.open()
        on.tapText("Marta")
        on.see(R.string.send)
        on.type("begun")
        // Coming back with the icon changes nothing, with the notification it leads to the list.
        on.awayAndBack()
        on.see(R.string.send)
        message("Perfetto, ci sono")
        on.see(R.string.meaning_travelling)
        on.openNotification()
        on.see(R.string.message_new)
        check(on.field() == null && on.find(on.words(R.string.meaning_travelling)) == null) { "the conversation is still on the screen" }
        on.tapText("Marta")
        on.until("the text that was begun is kept") { on.written() == "begun" }
        on.back()
        on.tap(R.string.tab_network)
        on.see(R.string.take_part)
        on.openNotification()
        on.see(R.string.message_new)
        // Another app cannot choose a conversation.
        on.open(Intent(on.context, MainActivity::class.java).putExtra("org.dropnet.demo.CONTACT", person("Marta").id))
        on.settle()
        check(on.field() == null) { "an intent from outside opened a conversation" }

        // The first start is not skipped.
        on.closeAll()
        on.test.runOnMainSync { Choices.clear(on.context) }
        on.open()
        on.see(R.string.welcome_title)
        on.openNotification()
        on.settle()
        on.see(R.string.welcome_title)
    }

    /**
     * Every "back" leads one step up and the last one leaves the app. With `enableOnBackInvokedCallback` in the manifest
     * Android 13 and later go through the callback of [ScreenActivity.backChanged], otherwise through `onBackPressed`.
     */
    private fun back() {
        populate()
        on.open()
        on.tap(R.string.tab_network)
        on.reach(on.words(R.string.about_title))
        on.tap(R.string.about_title)
        licence(R.string.licence_zxing)
        on.backOnce()
        on.see(R.string.files_title)
        on.backOnce()
        on.see(R.string.message_new)
        on.backOnce()
        on.until("the last \"back\" leaves the app") { on.away() }
    }

    private fun licence(row: Int) {
        val (heading, body) = when (row) {
            R.string.licence_zxing -> "Apache License" to "Version 2.0, January 2004"
            R.string.licence_bouncy -> "Bouncy Castle" to "Permission is hereby granted, free of charge"
            R.string.licence_dropnet -> "GNU GENERAL PUBLIC LICENSE" to "Version 3, 29 June 2007"
            else -> error("Unknown licence")
        }
        // The list itself mentions Apache License and Bouncy Castle. Wait for the loaded file.
        on.see(R.string.licences_title)
        check(!on.finds(body)) { "The licence check also matches the list" }
        on.tap(row)
        on.seePart(body)
        on.seePart(heading)
        on.backOnce()
        on.see(R.string.licences_title)
    }

    private fun longConversation() {
        host.live {
            val marta = person("Marta", ContactState.VERIFIED)
            for (i in 1..450) letter(marta, "Number $i.", (500 - i) * MINUTE, if (i % 2 == 0) MessageState.RECEIVED else MessageState.DELIVERED)
        }
        on.open()
        on.tapText("Marta")
        on.seePart("Number 450.")
        on.until("the last message is read") { node.letters.last().id in node.read }
        host.live(quietly = true) {
            check(letters.first { it.text == "Number 252." }.id !in read)
            check(letters.first { it.text == "Number 2." }.id !in read)
        }
        repeat(4) { on.scroll(false) }
        check(!on.finds("Number 450."))
        val seen = (1..450).first { on.finds("Number $it.") }
        host.live { letter(people.first(), "Just arrived", 0, MessageState.RECEIVED) }
        on.see(R.string.message_arrived)
        host.live(quietly = true) { check(letters.last().id !in read) }
        check(on.finds("Number $seen.")) { "the position was lost" }
        on.tap(R.string.message_arrived)
        on.seePart("Just arrived")
        on.until("the oldest messages can be reached", 60) { on.scroll(false); on.find(on.words(R.string.messages_older)) != null }
        on.tap(R.string.messages_older)
        on.until("older messages are loaded", 60) { on.scroll(false); (60..200).any { on.finds("Number $it.") } }
        on.until("return to newer messages", 60) { on.scroll(); on.find(on.words(R.string.messages_newer)) != null }
        on.tap(R.string.messages_newer)
        // With the arrival, the previous page ends at 251. A read-count refresh must keep the next row in place.
        on.seePart("Number 252.")
        on.settle()
        val top = checkNotNull(on.area("Number 252.")).top
        host.changed()
        on.settle()
        check(on.area("Number 252.")?.top == top) { "a refresh lost the start of the newer page" }
    }

    private fun notVerified() {
        populate()
        for ((name, words) in listOf("Nonna Rosa" to R.string.chat_pending, "Sam" to R.string.chat_changed)) {
            on.open()
            if (words == R.string.chat_changed) {
                on.reach(on.words(R.string.contact_changed))
                check(!on.finds("Tomorrow at the market?"))
            }
            on.tapText(if (name == "Sam") name else on.words(R.string.message_new))
            if (name != "Sam") on.tapText(name)
            on.see(words, name)
            check(on.field() == null) { "there is a field to write to a contact who is not verified" }
            on.look(if (name == "Sam") "28-conversation-key-changed" else "27-conversation-not-verified")
            on.tap(R.string.verify_go)
            on.see(R.string.number_same)
            on.back()
            on.back()
            on.see(R.string.message_new)
        }
    }

    // Network

    private fun status() {
        populate()
        on.open()
        val states = mapOf(Host.Radio.STARTING to R.string.status_starting, Host.Radio.ON_SCAN_ONLY to R.string.status_scan_only,
            Host.Radio.LOCATION_OFF to R.string.status_location, Host.Radio.NO_PERMISSION to R.string.status_permission,
            Host.Radio.UNSUPPORTED to R.string.status_unsupported, Host.Radio.BLUETOOTH_OFF to R.string.status_bluetooth)
        for ((radio, words) in states) { host.radio = radio; host.changed(); on.see(words) }
        on.see(R.string.turn_on)
        on.look("29-bluetooth-off")
        host.radio = Host.Radio.ON
        host.live { clockSuspect = true }
        on.see(R.string.status_clock)
        on.look("30-clock")
        on.test.runOnMainSync { host.participate(false, false) }
        on.see(R.string.status_stopped)
        on.tap(R.string.start)
        on.gone(R.string.status_stopped)
        check(host.participating)
    }

    private fun network() {
        populate()
        host.live { heldBack = 2 }
        on.open()
        on.tap(R.string.tab_network)
        on.see(R.string.take_part)
        on.look("31-network")
        on.turned { on.see(R.string.take_part) }
        on.tap(R.string.background)
        on.until("background is on") { host.background }
        on.tap(R.string.autostart)
        on.until("autostart is on") { host.autostart }
        on.tap(R.string.take_part)
        on.until("the network is stopped") { !host.participating && !on.enabled(R.string.background) }
        on.tap(R.string.take_part)
        on.until("the network is on") { host.participating }
        on.reach(on.speaking.resources.getQuantityString(R.plurals.waiting_count, 1, 1))
        on.reach(on.speaking.resources.getQuantityString(R.plurals.travelling, 1, 1))
        on.reach(on.words(R.string.receipts))
        on.tap(R.string.receipts)
        on.until("receipts are off") { !node.receipts && !on.checked(R.string.receipts) }
        on.tap(R.string.receipts)
        on.until("receipts are on") { node.receipts }
        on.scroll()
        on.look("32-network-below")
        while (on.scroll()) Unit
        on.look("33-network-end")
        on.tap(R.string.report_title)
        on.seeText(host.sampleReport)
        on.reach(on.words(R.string.report_share))
        check(on.enabled(R.string.report_share))
        on.look("34-report")
        on.back()
        on.tap(R.string.about_title)
        on.see(R.string.licences_title)
        on.look("35-about")
        licence(R.string.licence_dropnet)
        licence(R.string.licence_bouncy)
        licence(R.string.licence_zxing)
    }

    private fun picking(action: String, uri: Uri, what: () -> Unit) {
        val monitor = ActivityMonitor(IntentFilter(action).apply { addCategory(Intent.CATEGORY_OPENABLE); addDataType("*/*") },
            ActivityResult(Activity.RESULT_OK, Intent().setData(uri)), true)
        on.test.addMonitor(monitor)
        try { what(); on.until("the system was asked for a file") { monitor.hits == 1 } } finally { on.test.removeMonitor(monitor) }
    }

    private fun document(file: File) = Uri.Builder().scheme("content")
        .authority("${on.context.packageName}.testdocuments").appendPath(file.name).build()

    private fun files() {
        val file = File(on.context.cacheDir, "check.dropnet")
        try {
            file.writeText("from a friend")
            on.open()
            on.tap(R.string.tab_network)
            picking(Intent.ACTION_OPEN_DOCUMENT, Uri.fromFile(file)) { on.tap(R.string.import_row) }
            on.see(R.string.import_failed)
            check(node.received == null)
            on.tap(R.string.ok)
            picking(Intent.ACTION_CREATE_DOCUMENT, Uri.fromFile(file)) { on.tap(R.string.export_row) }
            on.see(R.string.export_failed)
            check(file.readText() == "from a friend")
            on.tap(R.string.ok)
            picking(Intent.ACTION_OPEN_DOCUMENT, document(file)) { on.tap(R.string.import_row) }
            on.see(R.string.import_done)
            check(node.received.contentEquals("from a friend".toByteArray()))
            on.seePart(on.speaking.resources.getQuantityString(R.plurals.import_stored, 3, 3))
            on.seePart(on.words(R.string.import_damaged))
            on.look("36-import-done")
            // The result is still there after turning the phone, until it is closed.
            on.turned { on.see(R.string.import_done) }
            on.tap(R.string.ok)
            on.gone(R.string.import_done)
            // A long file: the first time only a part, then more, at last nothing new.
            for ((done, left) in listOf(Imported(500, 0, 340, false) to R.plurals.import_refused, Imported(330, 500, 10, false) to R.plurals.import_refused,
                Imported(0, 830, 10, false) to R.plurals.import_stuck)) {
                host.live { imported = done }
                picking(Intent.ACTION_OPEN_DOCUMENT, document(file)) { on.tap(R.string.import_row) }
                on.see(R.string.import_done)
                on.seePart(on.speaking.resources.getQuantityString(left, done.refused, done.refused))
                if (done.refused == 340) on.look("43-import-partial")
                on.tap(R.string.ok)
                on.gone(R.string.import_done)
            }
            picking(Intent.ACTION_CREATE_DOCUMENT, document(file)) { on.tap(R.string.export_row) }
            on.see(R.string.export_done)
            check(file.readText() == "invented")
            on.look("37-export-done")
            on.tap(R.string.ok)
            picking(Intent.ACTION_OPEN_DOCUMENT, document(File(on.context.cacheDir, "missing"))) { on.tap(R.string.import_row) }
            on.see(R.string.file_problem)
        } finally { file.delete() }
    }

    /** Another app may keep us waiting for its document; the node must go on meanwhile, and the wait must end. */
    private fun slowFiles() {
        fun pipe(name: String) = File(on.context.cacheDir, name).apply { delete(); Os.mkfifo(path, 384) }
        val slow = pipe("slow.dropnet")
        val source = pipe("source.dropnet")
        val target = pipe("target.dropnet")
        val patience = Files.patience
        try {
            on.open()
            on.tap(R.string.tab_network)
            picking(Intent.ACTION_OPEN_DOCUMENT, document(slow)) { on.tap(R.string.import_row) }
            on.until("the file is being read") { !on.enabled(R.string.export_row) }
            host.live { check(received == null) } // Gives up after five seconds.
            slow.outputStream().use { it.write("late".toByteArray()) }
            on.see(R.string.import_done)
            check(node.received.contentEquals("late".toByteArray()))
            on.tap(R.string.ok)
            on.gone(R.string.import_done)

            Files.patience = 1_000
            picking(Intent.ACTION_OPEN_DOCUMENT, document(source)) { on.tap(R.string.import_row) }
            on.see(R.string.import_failed)
            on.tap(R.string.ok)
            on.gone(R.string.import_failed)
            picking(Intent.ACTION_CREATE_DOCUMENT, document(target)) { on.tap(R.string.export_row) }
            on.see(R.string.export_failed)
            on.tap(R.string.ok)
            // The answer that comes too late changes nothing.
            source.outputStream().use { it.write("too late".toByteArray()) }
            check(target.inputStream().use { it.readBytes() }.decodeToString() == "invented")
            on.settle()
            host.live { check(received.contentEquals("late".toByteArray())) }
            on.until("files can be used again") { on.enabled(R.string.import_row) }
        } finally {
            Files.patience = patience
            for (file in listOf(slow, source, target)) file.delete()
        }
    }

    private fun identity() {
        populate()
        host.live(quietly = true) { me = null }
        host.identityProblem = Host.IdentityProblem.UNREADABLE
        on.open()
        on.see(R.string.status_identity)
        on.tap(R.string.explain)
        on.see(R.string.identity_unreadable_title)
        check(on.find(on.words(R.string.identity_new)) == null) { "keys that may come back could be replaced" }
        on.tap(R.string.identity_retry)
        on.until("the keys are retried without replacement") { host.retries == 1 && node.me == null }
        on.look("38-identity-unreadable")
        on.back()
        host.identityProblem = Host.IdentityProblem.LOST
        on.tap(R.string.explain)
        on.see(R.string.identity_lost_title)
        on.look("39-identity-lost")
        on.back()
        on.tapText("Marta")
        on.see(R.string.send_no_identity)
        check(on.field() == null)
        on.tap(R.string.explain)
        on.tap(R.string.identity_new)
        on.see(R.string.identity_new_title)
        check(host.identityProblem != null) { "replaced without a question" }
        on.tap(R.string.identity_new)
        on.until("the identity is new") { host.identityProblem == null && node.me != null && on.field() != null }
        on.seePart("Porta anche una torcia")
    }

    // From other apps

    private fun sharedText() {
        populate()
        val before = node.letters.size
        fun share(text: String) = on.open(Intent(Intent.ACTION_SEND).setClass(on.context, ShareActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_MULTIPLE_TASK) // As from another app: not on top of our own screens.
            .setType("text/plain").putExtra(Intent.EXTRA_TEXT, text))
        share("Il treno parte alle 9:40 dal binario 3")
        on.see(R.string.pick_shared)
        on.look("40-shared-text")
        on.tapText("Marta")
        on.until("the text is in the field") { on.written() == "Il treno parte alle 9:40 dal binario 3" }
        share("Porta l'ombrello")
        on.see(R.string.pick_shared)
        on.tapText("Marta")
        on.until("both texts are in the field") { on.written() == "Il treno parte alle 9:40 dal binario 3\nPorta l'ombrello" }
        check(node.letters.size == before) { "a shared text was sent by itself" }
    }

    private fun sharedFile() {
        fun share(uri: Uri) = on.open(Intent(Intent.ACTION_SEND).setClass(on.context, ShareActivity::class.java)
            .setType("application/octet-stream").putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        share(Uri.fromFile(File(on.context.filesDir, "private")))
        on.see(R.string.import_nothing)
        on.closeAll()
        if (Build.VERSION.SDK_INT < 29) return
        val resolver = on.context.contentResolver
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI,
            ContentValues().apply { put(MediaStore.MediaColumns.DISPLAY_NAME, "check-${System.nanoTime()}.dropnet") })!!
        try {
            resolver.openOutputStream(uri)!!.use { it.write("by mail".toByteArray()) }
            share(uri)
            on.see(R.string.import_question)
            on.settle()
            check(node.received == null) { "imported without a question" }
            on.look("41-shared-file")
            on.tap(R.string.import_button)
            on.see(R.string.import_done)
            check(node.received.contentEquals("by mail".toByteArray()))
            on.tap(R.string.ok)
        } finally { resolver.delete(uri, null, null) }
    }

    private fun erase() {
        populate()
        on.open()
        on.tapText("Marta")
        on.see(R.string.send)
        on.type("unsent")
        on.back()
        on.tap(R.string.tab_network)
        on.tap(R.string.erase_title)
        on.see(R.string.erase_understood)
        check(!on.enabled(R.string.erase_button)) { "erasing without a confirmation" }
        on.look("42-erase")
        on.tap(R.string.erase_understood)
        on.until("the button can be used") { on.enabled(R.string.erase_button) }
        on.tap(R.string.erase_button)
        on.see(R.string.welcome_title)
        check(host.erased == 1 && Memory.drafts.isEmpty()) { "an unsent text was kept" }
        on.reach(on.words(R.string.not_now))
        on.tap(R.string.not_now)
        on.see(R.string.empty_no_contacts_title)
    }

    /** Whatever an activity had kept from the installation before does not come back. */
    private fun keptState() {
        populate()
        on.open()
        on.tapText("Marta")
        on.see(R.string.send)
        on.type("unsent")
        on.madeAgain()
        on.until("the conversation is still open") { on.written() == "unsent" }
        on.test.runOnMainSync { for (other in 1_000L until 1_200L) Memory.drafts[other] = "x".repeat(4_000) }
        check(on.savedBytes() < 300_000) { "the system would not keep so much" }
        on.test.runOnMainSync { Memory.clear(); Choices.clear(on.context) }
        on.madeAgain()
        on.see(R.string.welcome_title)
        check(Memory.drafts.isEmpty()) { "an unsent text came back" }
    }
}
