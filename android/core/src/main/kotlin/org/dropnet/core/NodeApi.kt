// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.io.InputStream
import java.io.OutputStream

/**
 * The node as the screens and the links of the app see it (docs/ARCHITECTURE.md). One thread at a time: the app runs
 * every call on a single worker thread. Times are Unix milliseconds. Lists are snapshots, never live views.
 */
interface NodeApi {
    // Screens

    /** Null when the identity could not be loaded: the node then only carries envelopes of others. */
    val me: PublicIdentity?
    fun overview(): Overview

    /** Contacts and their latest messages. The total includes people with no conversation yet. */
    fun chatList(): ChatList
    fun chats(): List<Chat> = chatList().chats

    /** At most [limit] messages next to the exclusive boundary, always oldest first. */
    fun messages(contact: Long, limit: Int, boundary: Boundary? = null): List<ChatMessage>
    fun markRead(contact: Long, shown: List<Long>)

    /** [days] is 1, 3 or 7. The message is durable and on its way when this returns [SendResult.SAVED]. */
    fun send(contact: Long, text: String, days: Int): SendResult = send(listOf(contact), text, days)

    /** One independent message per distinct verified contact. Either all are saved or none are. */
    fun send(contacts: List<Long>, text: String, days: Int): SendResult

    /** Stop outstanding sends to a blocked contact, preserving its history. Returns the number stopped. */
    fun cancelPending(contact: Long): Int

    /** Stops an own message and asks carriers to drop it. False if it is no longer on its way. */
    fun cancel(message: Long): Boolean

    /** Removes a message from this device only. An own message still on its way must be cancelled first. */
    fun delete(message: Long): Boolean

    fun contacts(): List<Contact>
    fun contact(id: Long): Contact? = contacts().firstOrNull { it.id == id }

    /** A contact with the same name ([ContactRules.sameName]) gets the new code: ask first if it is the same person. */
    fun addContact(name: String, code: String, inPerson: Boolean): Added

    /** [shown] is the key whose safety number the user compared; false if the contact changed meanwhile. */
    fun verify(contact: Long, shown: PublicIdentity): Boolean
    fun rename(contact: Long, name: String): AddResult

    /** Also deletes the conversation. */
    fun removeContact(contact: Long)

    /** Keeps a message of an older version of the app in its conversation, as history: it is not sent. */
    fun archive(contact: Long, text: String, created: Long, received: Long, mine: Boolean)

    /** Whether the recipient's side of this node releases delivery receipts. */
    var receipts: Boolean

    /** Counters for the test report: only names chosen in the code and numbers. */
    fun counters(): Map<String, Long>

    // Files

    /** Writes every envelope and receipt carried here as a `.dropnet` file; returns the number of items. */
    fun export(out: OutputStream): Int

    /**
     * Takes over a file in short steps, so that links are served between them: each `next()` handles at most 16 items
     * and answers with the totals so far; the last answer is the outcome. [input] stays open until then.
     */
    fun importSteps(input: InputStream): Iterator<Imported>

    /** The same in one go, for tests and short files. */
    fun import(input: InputStream): Imported {
        var totals = Imported(0, 0, 0, false)
        for (step in importSteps(input)) totals = step
        return totals
    }

    // Links

    /** Null when this node does not want another encounter now. [neighbour] is a random label, never an address. */
    fun open(initiator: Boolean, neighbour: String, link: LinkKind): Session?

    /** Does what is due (expiry, receipts to release, keys) and returns when to call again. */
    fun maintain(): Long

    /** Called on the worker thread after something that screens or links may care about has changed. */
    var onChange: ((Change) -> Unit)?

    /** Writes what is still only in memory. Call it before closing the database; the node is not used afterwards. */
    fun close() = Unit
}

enum class LinkKind { BLUETOOTH, NETWORK }

/** ARRIVED: a new message for the user. OFFER: something new to give to neighbours. OTHER: numbers or states. */
enum class Change { ARRIVED, OFFER, OTHER }

/** One encounter with one neighbour. Frames are complete frames of protocol 4; the link splits and joins them. */
interface Session {
    fun start()
    fun received(frame: ByteArray)

    /** Call about once a second while the link is up. */
    fun tick()

    /**
     * Next frame to send, or null. Ask only when the previous frame has left: this is how the session sees that the
     * link is alive. Ask again after [start], [received] and [tick].
     */
    fun poll(): ByteArray?

    /** Not null when the link must be closed, after sending what [poll] still gives. */
    val closed: String?

    /** The link is gone. Tells how useful the encounter was, to choose how long to wait before the next one. */
    fun end(): Outcome

    enum class Outcome { MOVED, IDLE, FAILED }
}

class Overview(
    /** Envelopes of others on board. */
    val carried: Int,
    /** Own messages without a storage report, then those with at least one. */
    val waiting: Int,
    val travelling: Int,
    val capacity: Int,
    /** Raw bytes in held envelopes (including our own) and published receipts. */
    val bytes: Long,
    /** Encounters completed in the last hour, and time of the last one. */
    val encounters: Int,
    val lastEncounter: Long?,
    val unread: Int,
    /** Envelopes on board that opened here but whose sender is not a verified contact. */
    val heldBack: Int,
    /** Several neighbours have a clock that differs from this one by more than an hour. */
    val clockSuspect: Boolean,
)

class ChatList(val chats: List<Chat>, val contactCount: Int)
data class Boundary(val received: Long, val id: Long, val newer: Boolean)

class Chat(val contact: Contact, val last: ChatMessage, val unread: Int)

enum class MessageState { RECEIVED, WAITING, TRAVELLING, DELIVERED, EXPIRED, CANCELLED }

class ChatMessage(
    val id: Long,
    val contact: Long,
    val text: String,
    /** When it was written, by the clock of who wrote it. */
    val created: Long,
    /** When it arrived here; for own messages the same as [created]. */
    val received: Long,
    val expires: Long,
    val state: MessageState,
    /** Reports of storage of an own message. */
    val takenBy: Int,
    /** A kind of message this version cannot show; [text] is empty. */
    val unsupported: Boolean = false,
    /** False after a code replacement. Older stores did not record this information. */
    val currentCode: Boolean? = true,
    val unread: Boolean = false,
)

const val MAX_RECIPIENTS = 10

enum class SendResult { SAVED, INVALID_RECIPIENTS, NOT_VERIFIED, NO_IDENTITY, EMPTY, TOO_LONG, FULL, KEY_UNAVAILABLE, SAVE_FAILED }

class Added(val result: AddResult, val contact: Contact?)

/**
 * [refused] counts inspected items that were refused, including expired ones. An unread suffix beyond the inspection
 * limit is not counted. [damaged] tells that an inspected item could not be read.
 */
class Imported(val stored: Int, val known: Int, val refused: Int, val damaged: Boolean)

/** Private keys that must not be in the database: a file wrapped by the Android Keystore, or memory in tests. */
interface KeyVault {
    fun save(name: String, secret: ByteArray)

    /** Null only if the secret is gone for good; a failure that may pass is an exception. */
    fun load(name: String): ByteArray?

    /** Must make the secret unrecoverable as far as the platform allows. */
    fun delete(name: String)
}
