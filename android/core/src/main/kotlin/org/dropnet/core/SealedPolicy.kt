// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.UUID

/**
 * Pure receive-side policies for sealed (v3) messages, kept out of the Android app so they
 * run in JVM tests. Storage (SQLite) stays in the app; these objects only decide.
 * UNAUDITED. Not verified on physical phones.
 */

/**
 * Wall clock guarded by a persisted high-water mark (2026-12-16 review fix).
 *
 * The mark makes a clock rollback unable to reopen the replay window: sealed admission uses
 * max(wall, mark). A single bad forward jump must not block reception forever, so the mark may
 * lead the wall clock by at most [MAX_LEAD_MILLIS]; beyond that it is treated as a glitch and
 * reset to the wall clock (the caller records a diagnostic). Replay records are pruned only
 * [MAX_LEAD_MILLIS] after they expire, so a jump up to that bound cannot erase them early.
 * Trade-off: a forward jump larger than the bound, later corrected, may have pruned records of
 * messages that become live again after the reset (see docs/SECURITY_DESIGN.md).
 */
object SealedClock {
    const val MAX_LEAD_MILLIS = 24L * 3600 * 1000

    /** [now] is the time to use for admission; [mark] is the value to persist. */
    data class Reading(val now: Long, val mark: Long, val glitch: Boolean)

    fun read(storedMark: Long?, wall: Long): Reading = when {
        storedMark == null || wall >= storedMark -> Reading(wall, wall, false)
        storedMark - wall > MAX_LEAD_MILLIS -> Reading(wall, wall, true)
        else -> Reading(storedMark, storedMark, false)
    }

    /** Replay records with `until <= pruneBefore(now)` may be deleted. */
    fun pruneBefore(now: Long): Long = if (now < Long.MIN_VALUE + MAX_LEAD_MILLIS) Long.MIN_VALUE else now - MAX_LEAD_MILLIS
}

/** Replay memory of verified (sender routing ID, message id) pairs; the app backs it with SQLite. */
interface SealedReplayLog {
    fun contains(sender: ByteArray, id: UUID): Boolean
    fun record(sender: ByteArray, id: UUID, until: Long)
}

/** Recipient decision for one sealed copy addressed to this node. */
object SealedReceive {
    sealed class Outcome {
        class Delivered(val opened: Sealed.Opened) : Outcome()
        object Duplicate : Outcome()
        class Rejected(val reason: Sealed.Reason?) : Outcome() // null: unexpected library/data error
    }

    /** Open, then dedup by verified (sender, id); records the pair until expiry + grace. */
    fun receive(frame: SealedFrame, me: LocalIdentity, now: Long, pinned: (ByteArray) -> PublicIdentity?,
                log: SealedReplayLog): Outcome {
        val opened = try { Sealed.open(frame, me, now, pinned) }
            catch (rejected: Sealed.Rejected) { return Outcome.Rejected(rejected.reason) }
            catch (_: RuntimeException) { return Outcome.Rejected(null) }
        val sender = opened.senderRoutingId
        if (log.contains(sender, frame.id)) return Outcome.Duplicate
        log.record(sender, frame.id, frame.expires + Sealed.REPLAY_GRACE_MILLIS)
        return Outcome.Delivered(opened)
    }
}

/** Relay-side sealed admission: content-keyed copies, at most [AbuseLimits.SEALED_COPIES_PER_ID] per clear id. */
object SealedRelayPolicy {
    /**
     * [storedKeys]: relay keys currently queued. False if another [AbuseLimits.SEALED_COPIES_PER_ID]
     * different copies with the same clear id are already stored. An identical copy (same key) is
     * not refused here: the caller's dedup reports it as a duplicate.
     */
    fun mayStore(frame: SealedFrame, storedKeys: Collection<String>): Boolean {
        val key = frame.relayKey()
        val prefix = "s:${frame.id}:"
        return storedKeys.count { it.startsWith(prefix) && it != key } < AbuseLimits.SEALED_COPIES_PER_ID
    }
}

/** Plaintext (v1/v2) rule: once a key is known for a routing ID, no plaintext to or from it. */
object PlaintextPolicy {
    fun mayQueueLocal(destination: UUID, contactRoutes: Set<UUID>) = destination !in contactRoutes
    fun mayDeliver(source: UUID, contactRoutes: Set<UUID>) = source !in contactRoutes
    /** Own queued plaintext whose destination became a contact: never offered, shown as not sent. */
    fun ownBlocked(own: Boolean, destination: UUID, contactRoutes: Set<UUID>) = own && destination in contactRoutes
}

enum class ContactState { PENDING, VERIFIED, KEY_CHANGED }

/** [pendingKey] is the new, not yet verified key of a KEY_CHANGED contact. */
class Contact(val petname: String, val key: PublicIdentity, val state: ContactState, val pendingKey: PublicIdentity?) {
    init { require((state == ContactState.KEY_CHANGED) == (pendingKey != null)) { "pendingKey only when KEY_CHANGED" } }
}

enum class AddResult { ADDED, UNCHANGED, REPLACED, KEY_CHANGED, DUPLICATE_KEY, SELF }

/**
 * Contact state machine. A never-verified (Pending) contact is simply replaced by a new key under
 * the same petname: nothing was pinned yet. Only a Verified (or already Key changed) contact keeps
 * its old pin and moves to / stays in KEY_CHANGED until the user re-verifies.
 */
object ContactRules {
    const val MAX_PETNAME = 40

    /** [write] is the row to insert or replace (null: no change). */
    class Outcome(val result: AddResult, val write: Contact?)

    fun normalize(petname: String): String {
        val name = petname.trim()
        require(name.isNotEmpty() && name.length <= MAX_PETNAME) { "Nome locale: 1..$MAX_PETNAME caratteri" }
        return name
    }

    fun add(contacts: List<Contact>, petname: String, key: PublicIdentity, self: PublicIdentity?): Outcome {
        val name = normalize(petname)
        if (self != null && key == self) return Outcome(AddResult.SELF, null)
        if (contacts.any { it.petname != name && (it.key == key || it.pendingKey == key) }) return Outcome(AddResult.DUPLICATE_KEY, null)
        val existing = contacts.firstOrNull { it.petname == name }
            ?: return Outcome(AddResult.ADDED, Contact(name, key, ContactState.PENDING, null))
        return when {
            existing.key == key && existing.state != ContactState.KEY_CHANGED -> Outcome(AddResult.UNCHANGED, null)
            existing.pendingKey == key -> Outcome(AddResult.UNCHANGED, null)
            existing.state == ContactState.PENDING -> Outcome(AddResult.REPLACED, Contact(name, key, ContactState.PENDING, null))
            // Re-adding the pinned key of a KEY_CHANGED contact does not unblock it: verify explicitly.
            existing.key == key -> Outcome(AddResult.UNCHANGED, null)
            else -> Outcome(AddResult.KEY_CHANGED, Contact(name, existing.key, ContactState.KEY_CHANGED, key))
        }
    }

    /** User confirmed the safety number of the key shown (the pending key if one exists). */
    fun verify(contact: Contact): Contact = Contact(contact.petname, contact.pendingKey ?: contact.key, ContactState.VERIFIED, null)
}
