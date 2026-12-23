// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.AsymmetricCipherKeyPair
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import java.security.SecureRandom

/**
 * The private side of the node: opening envelopes, messages of this user, receipts that wait and the weekly receive
 * keys. Nothing here changes what the node carries, except a receipt at the moment of its release.
 */
internal class Inbox(private val db: Db, private val identity: LocalIdentity?, private val vault: KeyVault, private val clock: Clock,
                     private val hold: Hold, private val stats: Stats, private val random: SecureRandom,
                     private val changed: (Change) -> Unit) {
    var receipts = db.query(Sql.META_GET, "receipts") { it.long(0) }.firstOrNull() != 0L
        set(value) {
            db.exec(Sql.META_SET, "receipts", if (value) 1 else 0)
            field = value
        }

    /** Stored envelopes may be waiting to be opened: after a start, and when a contact has been verified. */
    var unopened = true
        private set

    // The permanent key first, then the receive keys still held.
    private var keys = listOfNotNull(identity?.let { Sealing.keyPair(it.export().copyOfRange(32, 64)) })
    private var newest: Pair<ByteArray, Long>? = null
    private val refused = LinkedHashSet<Id>()

    /** An envelope that was just stored or refused; a refused one is tried once if it is live. */
    fun consider(envelope: Envelope, stored: Boolean) {
        if (identity == null) return
        if (!stored) {
            if (!isLive(envelope.expires, clock.hour()) || !refused.add(envelope.id)) return
            if (refused.size > REFUSED_REMEMBERED) refused.remove(refused.first())
        }
        // A failure here must not be seen on the link: a stored envelope is tried again later.
        val arrived = try { open(envelope, stored) } catch (_: Exception) { unopened = unopened || stored; false }
        if (arrived) changed(Change.ARRIVED)
    }

    /** Opens a batch of the stored envelopes not tried yet. */
    fun resume() {
        if (identity == null) {
            unopened = false
            return
        }
        val batch = db.query(Sql.WITH_STATE, Opening.NOT_TRIED) { Triple(it.bytes(0), if (it.isNull(1)) null else it.bytes(1), it.long(2)) }
        unopened = batch.size == 64
        for ((id, raw, expires) in batch) {
            val envelope = hold.checked(id, raw, expires) ?: continue
            val arrived = try { open(envelope, true) } catch (_: IllegalArgumentException) {
                db.exec(Sql.ENVELOPE_OPENED, Opening.NOT_FOR_US, id)
                false
            }
            if (arrived) changed(Change.ARRIVED)
        }
    }

    /** Contacts changed: envelopes whose sender was unknown are tried again, also those that were refused for lack of room. */
    fun retry(state: Int = Opening.UNKNOWN_SENDER) {
        refused.clear()
        if (db.exec(Sql.SET_STATE, Opening.NOT_TRIED, state) > 0) unopened = true
    }

    /** True if a message is shown for the first time. */
    private fun open(envelope: Envelope, stored: Boolean): Boolean {
        val me = identity ?: return false
        val id = envelope.id.bytes
        var sender: Known? = null
        val opened = try {
            Sealing.open(envelope, me.public, keys) { from ->
                // A contact whose key changed is not a verified contact until the user verifies it again.
                sender = db.contacts().firstOrNull { it.contact.state == ContactState.VERIFIED && it.contact.key.contactId.contentEquals(from) }
                sender?.contact?.key
            }
        } catch (e: Rejected) {
            if (stored) db.exec(Sql.ENVELOPE_OPENED, if (e.reason == Reject.UNKNOWN_SENDER) Opening.UNKNOWN_SENDER else Opening.NOT_FOR_US, id)
            return false
        }
        val arrived = db.transaction {
            val state = deliver(envelope, opened, sender!!)
            if (stored) db.exec(Sql.ENVELOPE_OPENED, state ?: Opening.DELIVERED, id)
            state == null
        }
        if (arrived) stats.add("messages_opened")
        return arrived
    }

    /**
     * The message, its `delivered` row and its due receipt, inside one transaction. Null if the message is new, otherwise
     * the opening state of an envelope that shows nothing. A message is taken once for each pair of sender and
     * commitment (SPEC 4): another envelope with a pair already seen is like one for somebody else.
     */
    private fun deliver(envelope: Envelope, opened: Opened, sender: Known): Int? {
        val id = envelope.id.bytes
        val from = sender.contact.key.contactId
        if (db.count(Sql.DELIVERED_HAS, from, envelope.commit) > 0) return Opening.NOT_FOR_US
        if (db.count(Sql.DELIVERED_COUNT) >= Limits.DELIVERED || db.count(Sql.DELIVERED_OF, from) >= Limits.DELIVERED_PER_CONTACT)
            return Opening.WAITS
        val now = clock.now()
        val text = opened.type == TEXT
        // As bytes: U+0000 and a leading U+FEFF come back from the database as they went in.
        val row = db.insert(Sql.MESSAGE_INSERT, sender.contact.id, 0, opened.text.toByteArray(), opened.created, now,
            envelope.expires * HOUR_MILLIS, id, null, MessageState.RECEIVED.ordinal, 1, if (text) 0 else 1)
        if (row < 0) return Opening.NOT_FOR_US
        db.insert(Sql.DELIVERED_INSERT, from, envelope.commit, envelope.expires * HOUR_MILLIS + GuardedClock.MAX_LEAD_MILLIS)
        if (text && opened.wantsReceipt && receipts)
            db.insert(Sql.DUE_INSERT, id, envelope.receipt(opened.token).raw, envelope.expires, now + Limits.receiptDelay(random))
        opened.receiveKey()?.let { (last, key) ->
            val held = sender.receiveKey
            if (held == null || last > sender.receiveLast || last == sender.receiveLast && compareBytes(key, held) > 0)
                db.exec(Sql.CONTACT_RECEIVE_KEY, key, last, sender.contact.id)
        }
        return null
    }

    /**
     * Publishes the receipts whose time has come, if receipts are still allowed and the envelope is live and not closed.
     * A time further away than any delay comes from a clock that was wrong: such a receipt goes out at once.
     */
    fun release(now: Long) {
        var released = 0
        for ((id, raw) in db.query(Sql.DUE_READY, now, now + 2 * HOUR_MILLIS) { it.bytes(0) to it.bytes(1) }) {
            // A row that does not hold a receipt just goes.
            val receipt = try { Receipt(raw) } catch (_: IllegalArgumentException) { null }
            db.transaction {
                db.exec(Sql.DUE_DELETE, id)
                if (receipts && receipt != null && hold.learn(receipt, own = true) == STORED) released++
            }
        }
        stats.add("receipts_released", released)
        if (released > 0) changed(Change.OFFER)
    }

    fun nextRelease(): Long? = db.query(Sql.DUE_NEXT) { if (it.isNull(0)) null else it.long(0) }.first()

    /** Forgets what was delivered 24 hours after its expiry; messages that waited for a place there are tried again. */
    fun forget(now: Long) {
        if (db.exec(Sql.DELIVERED_EXPIRE, now) > 0) retry(Opening.WAITS)
    }

    /**
     * Own receive keys (protocol/SPEC.md, section 10): a new pair every 168 hours, at most four. The private part of an
     * old one is deleted only when it has been due at two moments at least an hour apart.
     */
    fun rotate(now: Long) {
        if (identity == null) return
        val hour = now / HOUR_MILLIS
        val held = db.query(Sql.KEYS) { Triple(it.bytes(0), it.long(1), if (it.isNull(2)) null else it.long(2)) }
        val kept = held.filter { (public, last, seen) ->
            val due = hour > last + MAX_AHEAD_HOURS
            if (due && seen != null && now - seen >= HOUR_MILLIS) {
                vault.delete(name(public))
                db.exec(Sql.KEY_DELETE, public)
                return@filter false
            }
            if (due != (seen != null)) db.exec(Sql.KEY_SEEN, if (due) now else null, public)
            true
        }.map { it.first to it.second }.toMutableList()
        // A pair made while the clock was wrong and ahead is kept, but it is not the one announced.
        var current = kept.filter { it.second - RECEIVE_KEY_HOURS <= hour }.maxByOrNull { it.second }
        if (kept.size < Limits.RECEIVE_KEYS && (current == null || hour - (current.second - RECEIVE_KEY_HOURS) >= Limits.NEW_KEY_HOURS)) {
            val private = X25519PrivateKeyParameters(random).encoded
            current = Sealing.publicOf(private) to hour + RECEIVE_KEY_HOURS
            vault.save(name(current.first), private)
            db.insert(Sql.KEY_INSERT, current.first, current.second)
            kept += current
        }
        keys = keys.take(1) + kept.mapNotNull { (public, _) -> vault.load(name(public))?.takeIf { it.size == 32 }?.let(Sealing::keyPair) }
        newest = current
    }

    /** The extension that announces the newest own receive key, if one is valid at [hour]. */
    fun announcement(hour: Long): List<Pair<Int, ByteArray>> = newest?.takeIf { (_, last) -> hour in last - RECEIVE_KEY_HOURS..last }
        ?.let { (public, last) -> listOf(EXT_RECEIVE_KEY to public + bytesOf(last, 4)) } ?: emptyList()

    private fun name(public: ByteArray) = "receive-" + public.joinToString("") { "%02x".format(it) }

    private companion object {
        const val REFUSED_REMEMBERED = 1_024
    }
}
