// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.text.Normalizer
import java.util.Locale

enum class ContactState { PENDING, VERIFIED, KEY_CHANGED }

/** [pendingKey] is the new, not yet verified key of a KEY_CHANGED contact. [id] is a local row number, 0 before saving. */
class Contact(val id: Long, val name: String, val key: PublicIdentity, val state: ContactState, val pendingKey: PublicIdentity?) {
    init { require((state == ContactState.KEY_CHANGED) == (pendingKey != null)) { "pendingKey only when KEY_CHANGED" } }

    /** The key whose safety number the user has to compare. */
    val shownKey: PublicIdentity get() = pendingKey ?: key
}

/** NAME_TAKEN: only for a new name given to a contact, when another contact has it. */
enum class AddResult { ADDED, UNCHANGED, REPLACED, KEY_CHANGED, DUPLICATE_KEY, SELF, INVALID_CODE, INVALID_NAME, NAME_TAKEN }

/**
 * Contact state machine. A never-verified (pending) contact is simply replaced by a new key under the same name:
 * nothing was pinned yet. Only a verified (or already key changed) contact keeps its old pin and moves to / stays in
 * KEY_CHANGED until the user verifies again, also when the new code was scanned in person. Reading again the code that
 * was verified before unblocks it: that key is still the pinned one.
 */
object ContactRules {
    const val MAX_NAME = 40

    /** [write] is the row to insert or replace (null: no change). */
    class Outcome(val result: AddResult, val write: Contact?)

    /** Characters that nobody sees or that turn the direction of the text. Joiners stay: some scripts need them. */
    private val UNSEEN = Regex("[\\u00AD\\u061C\\u200B\\u200E\\u200F\\u202A-\\u202E\\u2060-\\u206F\\uFEFF]")

    fun normalize(name: String): String? = name.replace(UNSEEN, "").trim().takeIf { clean ->
        clean.length in 1..MAX_NAME && clean.codePoints().noneMatch {
            Character.isISOControl(it) || it in 0xD800..0xDFFF || it == 0x2028 || it == 0x2029
        } && folded(clean).isNotBlank()
    }

    /** Whether people would take two names for the same one: case, compatibility forms and unseen characters do not count. */
    fun sameName(a: String, b: String): Boolean = folded(a) == folded(b)

    private fun folded(name: String): String {
        val seen = StringBuilder()
        name.codePoints().filter { Character.getType(it) != Character.FORMAT.toInt() }.forEach(seen::appendCodePoint)
        return compatible(compatible(seen.trim().toString()).uppercase(Locale.ROOT).lowercase(Locale.ROOT))
    }

    private fun compatible(text: String) = Normalizer.normalize(text, Normalizer.Form.NFKC)

    /** [inPerson]: the code was scanned from the screen of the person, who is present; that verifies a new contact. */
    fun add(contacts: List<Contact>, name: String, key: PublicIdentity, self: PublicIdentity?, inPerson: Boolean): Outcome {
        val clean = normalize(name) ?: return Outcome(AddResult.INVALID_NAME, null)
        if (key == self) return Outcome(AddResult.SELF, null)
        if (contacts.any { !sameName(it.name, clean) && (it.key == key || it.pendingKey == key) }) return Outcome(AddResult.DUPLICATE_KEY, null)
        val state = if (inPerson) ContactState.VERIFIED else ContactState.PENDING
        val existing = contacts.firstOrNull { sameName(it.name, clean) }
            ?: return Outcome(AddResult.ADDED, Contact(0, clean, key, state, null))
        return when {
            existing.state == ContactState.PENDING && existing.key == key ->
                Outcome(AddResult.UNCHANGED, if (inPerson) Contact(existing.id, existing.name, key, state, null) else null)
            existing.state == ContactState.PENDING -> Outcome(AddResult.REPLACED, Contact(existing.id, existing.name, key, state, null))
            existing.key == key && existing.state == ContactState.KEY_CHANGED ->
                Outcome(AddResult.UNCHANGED, Contact(existing.id, existing.name, key, ContactState.VERIFIED, null))
            existing.key == key || existing.pendingKey == key -> Outcome(AddResult.UNCHANGED, null)
            else -> Outcome(AddResult.KEY_CHANGED, Contact(existing.id, existing.name, existing.key, ContactState.KEY_CHANGED, key))
        }
    }

    /** The user confirmed the safety number of [Contact.shownKey]. */
    fun verify(contact: Contact): Contact = Contact(contact.id, contact.name, contact.shownKey, ContactState.VERIFIED, null)
}
