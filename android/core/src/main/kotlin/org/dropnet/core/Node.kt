// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.InputStream
import java.io.OutputStream

/**
 * The node of protocol/SPEC.md: store, conversations, contacts and encounters. Without [identity] it only carries
 * envelopes of others. [wall] is the Unix time in milliseconds, [elapsed] a clock that never goes back.
 */
class Node(private val db: Db, private val identity: LocalIdentity?, private val vault: KeyVault,
           private val wall: () -> Long, private val elapsed: () -> Long) : NodeApi {
    override val me: PublicIdentity? = identity?.public
    override fun overview(): Overview = TODO()
    override fun chats(): List<Chat> = TODO()
    override fun messages(contact: Long, limit: Int): List<ChatMessage> = TODO()
    override fun markRead(contact: Long): Unit = TODO()
    override fun send(contact: Long, text: String, days: Int): SendResult = TODO()
    override fun cancel(message: Long): Boolean = TODO()
    override fun delete(message: Long): Boolean = TODO()
    override fun contacts(): List<Contact> = TODO()
    override fun addContact(name: String, code: String, inPerson: Boolean): Added = TODO()
    override fun verify(contact: Long, shown: PublicIdentity): Boolean = TODO()
    override fun rename(contact: Long, name: String): AddResult = TODO()
    override fun removeContact(contact: Long): Unit = TODO()
    override fun archive(contact: Long, text: String, created: Long, received: Long, mine: Boolean): Unit = TODO()
    override var receipts: Boolean = true
    override fun counters(): Map<String, Long> = TODO()
    override fun export(out: OutputStream): Int = TODO()
    override fun importSteps(input: InputStream): Iterator<Imported> = TODO()
    override fun open(initiator: Boolean, neighbour: String, link: LinkKind): Session? = TODO()
    override fun maintain(): Long = TODO()
    override var onChange: ((Change) -> Unit)? = null
}
