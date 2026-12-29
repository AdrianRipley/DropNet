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
    private var disabling = false
    var receipts = db.query(Sql.META_GET, "receipts") { it.long(0) }.firstOrNull() != 0L
        set(value) {
            // Stop publishing immediately, even if the preference cannot yet be saved.
            if (!value) {
                field = false
                disabling = true
            }
            db.transaction {
                db.exec(Sql.META_SET, "receipts", if (value) 1 else 0)
                if (!field) db.exec(Sql.DUE_CLEAR)
            }
            disabling = false
            field = value
        }

    fun retryDisable() {
        if (disabling) receipts = false
    }

    /** Stored envelopes may be waiting to be opened: after a start, and when a contact has been verified. */
    var unopened = true
        private set

    /** False while the vault fails to give a receive key: what does not open may still be for this user. */
    var complete = identity == null
        private set

    // The permanent key first, then the receive keys still held.
    private var keys = listOfNotNull(identity?.receivePair())
    private var newest: Pair<ByteArray, Long>? = null
    private var rotationHour: Long? = null
    private val refused = LinkedHashSet<Id>()

    // The link opens these only after handing its answers to the transport or ending.
    val awaitingAck = HashSet<Id>()

    /** An envelope that was just stored or refused; a refused one is tried once if it is live. */
    fun consider(envelope: Envelope, stored: Boolean) {
        if (identity == null || !isLive(envelope.expires, clock.hour())) return
        if (!stored) {
            if (!refused.add(envelope.id)) return
            if (refused.size > REFUSED_REMEMBERED) refused.remove(refused.first())
        }
        // A failure here must not be seen on the link: a stored envelope is tried again later.
        val arrived = try { open(envelope, stored, clock.now()) } catch (_: Exception) { unopened = unopened || stored; false }
        if (arrived) changed(Change.ARRIVED)
    }

    /** The hour has changed: an envelope that was too far ahead for a clock that had gone back may be live now. */
    fun again() {
        unopened = true
    }

    /** Opens a batch of the stored envelopes not tried yet. */
    fun resume() {
        if (identity == null) {
            unopened = false
            return
        }
        val hour = clock.hour()
        val batch = db.query(Sql.WITH_STATE, Opening.NOT_TRIED, hour, hour + MAX_AHEAD_HOURS, 64 + awaitingAck.size) {
            Triple(it.bytes(0), if (it.isNull(1)) null else it.bytes(1), it.long(2)) to it.long(3)
        }
        var tried = 0
        for ((item, time) in batch) {
            val (id, raw, expires) = item
            if (awaitingAck.isNotEmpty() && id.size == 16 && Id(id) in awaitingAck) continue
            if (tried == 64) break
            tried++
            val envelope = hold.checked(id, raw, expires) ?: continue
            if (!isLive(expires, clock.hour())) continue
            val arrived = try { open(envelope, true, time) } catch (_: IllegalArgumentException) {
                db.exec(Sql.ENVELOPE_OPENED, Opening.NOT_FOR_US, id)
                false
            }
            if (arrived) changed(Change.ARRIVED)
        }
        // Only now: after a write that failed they are tried again.
        unopened = tried == 64
    }

    /** Contacts changed: envelopes whose sender was unknown are tried again, also those that were refused for lack of room. */
    fun retry(state: Int = Opening.UNKNOWN_SENDER) {
        refused.clear()
        if (db.exec(Sql.SET_STATE, Opening.NOT_TRIED, state) > 0) unopened = true
    }

    /** True if a message is shown for the first time. [time]: when the envelope came here. */
    private fun open(envelope: Envelope, stored: Boolean, time: Long): Boolean {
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
            val state = if (e.reason == Reject.UNKNOWN_SENDER) Opening.UNKNOWN_SENDER else if (complete) Opening.NOT_FOR_US else Opening.NO_KEY
            if (stored) db.exec(Sql.ENVELOPE_OPENED, state, id) else if (state == Opening.NO_KEY) refused -= envelope.id
            return false
        }
        val arrived = db.transaction {
            val state = deliver(envelope, opened, sender!!, time)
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
    private fun deliver(envelope: Envelope, opened: Opened, sender: Known, time: Long): Int? {
        val id = envelope.id.bytes
        val from = sender.contact.key.contactId
        if (db.count(Sql.DELIVERED_HAS, from, envelope.commit) > 0) return Opening.NOT_FOR_US
        if (db.count(Sql.DELIVERED_COUNT) >= Limits.DELIVERED || db.count(Sql.DELIVERED_OF, from) >= Limits.DELIVERED_PER_CONTACT)
            return Opening.WAITS
        val text = opened.type == TEXT
        // As bytes: U+0000 and a leading U+FEFF come back from the database as they went in.
        val row = db.insert(Sql.MESSAGE_INSERT, sender.contact.id, 0, opened.text.toByteArray(), opened.created, time,
            envelope.expires * HOUR_MILLIS, id, null, MessageState.RECEIVED.ordinal, 1, if (text) 0 else 1)
        if (row < 0) return Opening.NOT_FOR_US
        db.insert(Sql.DELIVERED_INSERT, from, envelope.commit, envelope.expires * HOUR_MILLIS + GuardedClock.MAX_LEAD_MILLIS)
        if (text && opened.wantsReceipt && receipts && db.count(Sql.RECEIPT_HAS, id) == 0)
            db.insert(Sql.DUE_INSERT, id, envelope.receipt(opened.token).raw, envelope.expires,
                clock.now() + Limits.receiptDelay(random), sender.contact.id)
        opened.receiveKey()?.let { (last, key) ->
            val held = sender.receiveKey
            if (held == null || last > sender.receiveLast || last == sender.receiveLast && compareBytes(key, held) > 0)
                db.exec(Sql.CONTACT_RECEIVE_KEY, key, last, sender.contact.id)
        }
        return null
    }

    /**
     * Publishes the receipts whose time has come, if receipts are still allowed and the envelope is live and not closed.
     * A clock rollback must never shorten the delay.
     */
    fun release(now: Long) {
        retryDisable()
        var released = 0
        try {
            for ((id, raw) in db.query(Sql.DUE_READY, now) { it.bytes(0) to it.bytes(1) }) {
                // A row that does not hold a receipt just goes.
                val receipt = try { Receipt(raw) } catch (_: IllegalArgumentException) { null }
                val published = db.transaction {
                    db.exec(Sql.DUE_DELETE, id)
                    receipts && receipt != null && receipt.id.bytes.contentEquals(id) &&
                        isLive(receipt.expires, clock.hour()) && hold.learn(receipt, own = true) == STORED
                }
                if (published) released++
            }
        } finally {
            // Each release commits separately. A later failure leaves the earlier ones available.
            stats.add("receipts_released", released)
            if (released > 0) changed(Change.OFFER)
        }
    }

    fun nextRelease(): Long? = db.query(Sql.DUE_NEXT) { if (it.isNull(0)) null else it.long(0) }.first()

    /**
     * Forgets what was delivered once that has been due, 24 hours after its expiry, at two moments at least an hour
     * apart: a clock that jumps ahead for a moment must not bring back a message already shown. In the same step the
     * messages that waited for a place there are tried again.
     */
    fun forget(now: Long) {
        db.transaction {
            db.exec(Sql.DELIVERED_NOT_OVER, now, now, now)
            if (db.exec(Sql.DELIVERED_FORGET, now - HOUR_MILLIS) > 0) retry(Opening.WAITS)
            db.exec(Sql.DELIVERED_OVER, now, now)
        }
    }

    /**
     * Own receive keys (protocol/SPEC.md, section 10): a new pair every 168 hours, normally four. The private part of an
     * old one is deleted only when it has been due at two moments at least an hour apart. Only a pair whose private part
     * is here is announced.
     */
    fun rotate(now: Long) {
        if (identity == null) return
        // A cleanup that fails keeps its marker for the next turn. The keys already here still load, and no new one is made.
        val cleaned = try { discardIncompleteKey(); true } catch (_: Exception) { false }
        val hour = now / HOUR_MILLIS
        rotationHour = hour
        val confirmed = clock.confirmed(now)
        val held = db.query(Sql.KEYS) { Triple(it.bytes(0), it.long(1), if (it.isNull(2)) null else it.long(2)) }
        val kept = held.filter { (public, last, seen) ->
            val due = confirmed / HOUR_MILLIS > last + MAX_AHEAD_HOURS
            if (due && seen != null && confirmed - seen >= HOUR_MILLIS) {
                vault.delete(name(public))
                db.exec(Sql.KEY_DELETE, public)
                return@filter false
            }
            if (due != (seen != null) || seen != null && seen > confirmed)
                db.exec(Sql.KEY_SEEN, if (due) confirmed else null, public)
            true
        }.map { it.first to it.second }
        val waiting = ArrayList<Pair<ByteArray, Long>>()
        val here = kept.mapNotNull { pair ->
            // Null: the private part is gone for good. A failure: it may come back, and what it opens waits for it.
            val private = try { vault.load(name(pair.first)) } catch (_: Exception) { waiting += pair; null }
            try {
                private?.takeIf { it.size == 32 && Sealing.publicOf(it).contentEquals(pair.first) }?.let { pair to Sealing.keyPair(it) }
            } finally { private?.fill(0) }
        }
        // A pair made while the clock was wrong and ahead is kept, but it is not the one announced.
        fun newest(pairs: List<Pair<ByteArray, Long>>) = pairs.filter { it.second - RECEIVE_KEY_HOURS <= hour }.maxByOrNull { it.second }
        keys = keys.take(1) + here.map { it.second }
        newest = newest(here.map { it.first })
        if (waiting.isEmpty() && !complete) retry(Opening.NO_KEY)
        complete = waiting.isEmpty()
        // One that may come back still counts as the pair of its week: another at every failure would take all the places.
        val current = newest(here.map { it.first } + waiting)
        if (cleaned && kept.size < Limits.RECEIVE_KEYS && (current == null || hour - (current.second - RECEIVE_KEY_HOURS) >= Limits.NEW_KEY_HOURS)) {
            val private = X25519PrivateKeyParameters(random).encoded
            try {
                val made = Sealing.publicOf(private) to hour + RECEIVE_KEY_HOURS
                val alias = name(made.first)
                // Record the public key before touching the vault. A completed rotation has no marker.
                db.exec(Sql.META_SET, PENDING_KEY, made.first)
                try {
                    vault.save(alias, private)
                    db.transaction {
                        check(db.insert(Sql.KEY_INSERT, made.first, made.second) >= 0)
                        db.exec(Sql.META_DELETE, PENDING_KEY)
                    }
                } catch (failure: Exception) {
                    runCatching { discardIncompleteKey() }
                    throw failure
                }
                keys = keys + Sealing.keyPair(private)
                newest = made
            } finally { private.fill(0) }
        }
    }

    /** A send can precede delayed maintenance. Leave retries to maintenance if the vault is unavailable. */
    fun announcement(now: Long): List<Pair<Int, ByteArray>> {
        val hour = now / HOUR_MILLIS
        // A key previously in the future can become the newest even while the old one is valid.
        if (rotationHour != hour) {
            try { rotate(now) } catch (_: Exception) { complete = false }
        }
        return newest?.takeIf { (_, last) -> hour in last - RECEIVE_KEY_HOURS..last }
            ?.let { (public, last) -> listOf(EXT_RECEIVE_KEY to public + bytesOf(last, 4)) } ?: emptyList()
    }

    private fun discardIncompleteKey() {
        val pending = db.query(Sql.META_GET, PENDING_KEY) { it.bytes(0) }.singleOrNull() ?: return
        check(pending.size == 32)
        vault.delete(name(pending))
        db.exec(Sql.META_DELETE, PENDING_KEY)
    }

    private fun name(public: ByteArray) = "receive-" + public.joinToString("") { "%02x".format(it) }

    private companion object {
        const val PENDING_KEY = "pending_receive_key"
        const val REFUSED_REMEMBERED = 1_024
    }
}
