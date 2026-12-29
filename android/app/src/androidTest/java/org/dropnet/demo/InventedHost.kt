// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.Manifest
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import org.dropnet.core.AddResult
import org.dropnet.core.Added
import org.dropnet.core.Change
import org.dropnet.core.Chat
import org.dropnet.core.ChatList
import org.dropnet.core.Boundary
import org.dropnet.core.ChatMessage
import org.dropnet.core.Contact
import org.dropnet.core.ContactRules
import org.dropnet.core.ContactState
import org.dropnet.core.Imported
import org.dropnet.core.LinkKind
import org.dropnet.core.LocalIdentity
import org.dropnet.core.MessageState
import org.dropnet.core.NodeApi
import org.dropnet.core.Overview
import org.dropnet.core.PublicIdentity
import org.dropnet.core.SendResult
import org.dropnet.core.Session
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** A node without network, store or encryption: it only behaves towards the screens as [NodeApi] says. */
class InventedNode : NodeApi {
    override var me: PublicIdentity? = LocalIdentity.generate().public
    override var receipts = true
    override var onChange: ((Change) -> Unit)? = null
    val people = ArrayList<Contact>()
    val letters = ArrayList<ChatMessage>()
    val read = HashSet<Long>()
    var encounters = 3
    var heldBack = 0
    var clockSuspect = false
    var full = false
    var imported = Imported(3, 1, 2, true)
    var received: ByteArray? = null
    private var last = 100L

    private fun next() = ++last

    override fun overview() = Overview(128, letters.count { it.state == MessageState.WAITING },
        letters.count { it.state == MessageState.TRAVELLING }, 4096, 131_072, encounters,
        if (encounters == 0) null else System.currentTimeMillis() - 12 * MINUTE, letters.count { it.unread() }, heldBack, clockSuspect)

    override fun chatList() = ChatList(chats(), people.size)

    override fun chats(): List<Chat> = letters.groupBy { it.contact }.map { (contact, all) ->
        Chat(people.first { it.id == contact }, all.maxBy { it.received }, all.count { it.unread() })
    }.sortedByDescending { it.last.received }

    override fun messages(contact: Long, limit: Int, boundary: Boundary?): List<ChatMessage> {
        val rows = letters.filter { it.contact == contact }.sortedWith(compareBy({ it.received }, { it.id }))
        if (boundary == null) return rows.takeLast(limit)
        val edge = boundary.received
        return if (boundary.newer) rows.filter { it.received > edge || it.received == edge && it.id > boundary.id }.take(limit)
        else rows.filter { it.received < edge || it.received == edge && it.id < boundary.id }.takeLast(limit)
    }

    override fun markRead(contact: Long, shown: List<Long>) {
        letters.filter { it.contact == contact && it.id in shown }.mapTo(read) { it.id }
    }

    override fun send(contacts: List<Long>, text: String, days: Int): SendResult {
        if (me == null) return SendResult.NO_IDENTITY
        if (contacts.size !in 1..org.dropnet.core.MAX_RECIPIENTS || contacts.distinct().size != contacts.size)
            return SendResult.INVALID_RECIPIENTS
        if (contacts.any { id -> people.none { it.id == id && it.state == ContactState.VERIFIED } }) return SendResult.NOT_VERIFIED
        if (text.isBlank()) return SendResult.EMPTY
        if (text.toByteArray().size > 800) return SendResult.TOO_LONG
        if (full) return SendResult.FULL
        val now = System.currentTimeMillis()
        for (contact in contacts) letters += ChatMessage(next(), contact, text, now, now, now + days * DAY, MessageState.WAITING, 0)
        return SendResult.SAVED
    }

    override fun cancelPending(contact: Long): Int {
        if (people.none { it.id == contact && it.state == ContactState.KEY_CHANGED }) return 0
        return letters.filter { it.contact == contact && it.travels() }.count { cancel(it.id) }
    }

    override fun cancel(message: Long) = change(message) { it.travels() }.also { if (it) setState(message, MessageState.CANCELLED) }
    override fun delete(message: Long) = change(message) { !it.travels() }.also { if (it) letters.removeAll { m -> m.id == message } }
    private fun change(message: Long, allowed: (ChatMessage) -> Boolean) = letters.firstOrNull { it.id == message }?.let(allowed) == true

    fun setState(message: Long, state: MessageState, takenBy: Int = 0) {
        val index = letters.indexOfFirst { it.id == message }
        val m = letters[index]
        letters[index] = ChatMessage(m.id, m.contact, m.text, m.created, m.received, m.expires, state, takenBy)
    }

    override fun contacts() = people.sortedBy { it.name }

    override fun addContact(name: String, code: String, inPerson: Boolean): Added {
        val key = runCatching { PublicIdentity.parse(code) }.getOrNull() ?: return Added(AddResult.INVALID_CODE, null)
        val outcome = ContactRules.add(people, name, key, me, inPerson)
        val saved = outcome.write?.let { put(it) }
        return Added(outcome.result, saved ?: people.firstOrNull { ContactRules.sameName(it.name, name) })
    }

    private fun put(contact: Contact): Contact {
        val row = if (contact.id != 0L) contact else Contact(next(), contact.name, contact.key, contact.state, contact.pendingKey)
        people.removeAll { it.id == row.id }
        people += row
        return row
    }

    override fun verify(contact: Long, shown: PublicIdentity): Boolean {
        val found = people.firstOrNull { it.id == contact && it.shownKey == shown } ?: return false
        put(ContactRules.verify(found))
        return true
    }

    override fun rename(contact: Long, name: String): AddResult {
        val clean = ContactRules.normalize(name) ?: return AddResult.INVALID_NAME
        if (people.any { it.id != contact && ContactRules.sameName(it.name, clean) }) return AddResult.NAME_TAKEN
        people.first { it.id == contact }.let { put(Contact(it.id, clean, it.key, it.state, it.pendingKey)) }
        return AddResult.UNCHANGED
    }

    override fun removeContact(contact: Long) {
        people.removeAll { it.id == contact }
        letters.removeAll { it.contact == contact }
    }

    override fun archive(contact: Long, text: String, created: Long, received: Long, mine: Boolean) = Unit
    override fun counters() = mapOf("encounters" to encounters.toLong())
    override fun export(out: OutputStream): Int { out.write("invented".toByteArray()); return 128 }
    override fun importSteps(input: InputStream) = iterator { received = input.readBytes(); yield(imported) }
    override fun open(initiator: Boolean, neighbour: String, link: LinkKind): Session? = null
    override fun maintain() = Long.MAX_VALUE

    private fun ChatMessage.travels() = state == MessageState.WAITING || state == MessageState.TRAVELLING
    private fun ChatMessage.unread() = state == MessageState.RECEIVED && id !in read

    // Invented life

    fun person(name: String, state: ContactState): Contact = put(Contact(0, name, LocalIdentity.generate().public, state,
        if (state == ContactState.KEY_CHANGED) LocalIdentity.generate().public else null))

    fun letter(contact: Contact, text: String, age: Long, state: MessageState, takenBy: Int = 0, unsupported: Boolean = false, late: Long = 0) {
        val received = System.currentTimeMillis() - age
        letters += ChatMessage(next(), contact.id, text, received - late, received, received + 3 * DAY, state, takenBy, unsupported, unread = state == MessageState.RECEIVED)
    }

    companion object {
        const val MINUTE = 60_000L
        const val HOUR = 60 * MINUTE
        const val DAY = 24 * HOUR
    }
}

/** What [Participation] does in the app, with everything the phone could answer decided by the test. */
class InventedHost(var node: InventedNode = InventedNode()) : Host {
    private val worker = Handler(HandlerThread("invented node").apply { start() }.looper)
    private val main = Handler(Looper.getMainLooper())
    private val listeners = LinkedHashSet<() -> Unit>()

    override var radio = Host.Radio.ON
    override var participating = true
    override var background = false
    override var autostart = false
    override var identityProblem: Host.IdentityProblem? = null
    var missing = emptyList<String>()
    var erased = 0

    override fun import(open: () -> InputStream, done: (Result<Imported>) -> Unit) =
        importFile(worker, main, { node }, open, done)

    override fun <T> ask(work: (NodeApi) -> T, done: (Result<T>) -> Unit) {
        check(Looper.myLooper() == Looper.getMainLooper()) { "the host is asked on the main thread" }
        worker.post { val answer = runCatching { work(node) }; main.post { done(answer) } }
    }

    /** Changes the node on its own thread, as the radio would, and tells the screens unless [quietly]. */
    fun live(quietly: Boolean = false, change: InventedNode.() -> Unit) {
        val done = CountDownLatch(1)
        worker.post { node.change(); done.countDown() }
        check(done.await(5, TimeUnit.SECONDS))
        if (!quietly) changed()
    }

    /** Keeps the node busy as long as [meanwhile] takes. */
    fun busy(meanwhile: () -> Unit) {
        val free = CountDownLatch(1)
        worker.post { free.await() }
        try { meanwhile() } finally { free.countDown() }
    }

    override fun observe(listener: () -> Unit) { listeners += listener }
    override fun unobserve(listener: () -> Unit) { listeners -= listener }

    /** Something changed in the node or in the radio. */
    fun changed() = main.post { listeners.toList().forEach { it() } }

    override fun participate(on: Boolean, background: Boolean) { participating = on; this.background = background; changed() }
    override fun missingPermissions() = missing

    var retries = 0
    override fun retryIdentity(done: (Boolean) -> Unit) {
        retries++
        main.post { done(false) }
    }

    override fun replaceIdentity(done: (Boolean) -> Unit) {
        worker.post {
            check(identityProblem == Host.IdentityProblem.LOST) { "only lost keys may be replaced" }
            node.me = LocalIdentity.generate().public
            main.post { identityProblem = null; changed(); done(true) }
        }
    }

    override fun eraseEverything(done: (Boolean) -> Unit) {
        erased++
        participating = false
        node = InventedNode()
        main.post { done(true) }
    }

    val sampleReport = "DropNet 0.7.0-dev Android 15\nrole=phone mode=OPEN radio=ON\nencounters 3\n+12.4 s connected sent=2 received=1"
    override fun report(done: (String) -> Unit) { main.post { done(sampleReport) } }

    companion object { val BLUETOOTH = listOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT) }
}
