// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test

class ContactsTest {
    private val alice = testIdentity("alice").public
    private val bob = testIdentity("bob").public
    private val mallory = testIdentity("mallory").public
    private var book = emptyList<Contact>()

    private fun add(name: String, key: PublicIdentity, inPerson: Boolean = false): AddResult {
        val outcome = ContactRules.add(book, name, key, bob, inPerson)
        outcome.write?.let { row -> book = book.filter { it.name != row.name } + row }
        return outcome.result
    }

    @Test fun aCodeReceivedFromFarStaysPendingUntilCompared() {
        assertEquals(AddResult.ADDED, add(" Alice ", alice))
        assertEquals(ContactState.PENDING, book.single().state)
        assertEquals(AddResult.UNCHANGED, add("Alice", alice))
        // Nothing was pinned yet, so a different key simply takes the place of the first one.
        assertEquals(AddResult.REPLACED, add("Alice", mallory))
        assertEquals(mallory, book.single().key)
        assertEquals(ContactState.PENDING, book.single().state)
        book = listOf(ContactRules.verify(book.single()))
        assertEquals(ContactState.VERIFIED, book.single().state)
    }

    @Test fun aCodeScannedInPersonIsVerified() {
        assertEquals(AddResult.ADDED, add("Alice", alice, inPerson = true))
        assertEquals(ContactState.VERIFIED, book.single().state)
        book = emptyList()
        add("Alice", alice)
        assertEquals(AddResult.UNCHANGED, add("Alice", alice, inPerson = true))
        assertEquals(ContactState.VERIFIED, book.single().state)
        book = emptyList()
        add("Alice", mallory)
        assertEquals(AddResult.REPLACED, add("Alice", alice, inPerson = true))
        assertEquals(alice, book.single().key)
        assertEquals(ContactState.VERIFIED, book.single().state)
    }

    @Test fun aNewKeyBlocksAVerifiedContact() {
        add("Alice", alice, inPerson = true)
        // Also in person: the old key was trusted, so the change must be seen and confirmed.
        assertEquals(AddResult.KEY_CHANGED, add("Alice", mallory, inPerson = true))
        assertEquals(ContactState.KEY_CHANGED, book.single().state)
        assertEquals(alice, book.single().key)
        assertEquals(mallory, book.single().pendingKey)
        assertEquals(mallory, book.single().shownKey)
        assertEquals(AddResult.UNCHANGED, add("Alice", mallory, inPerson = true))
        assertEquals(ContactState.KEY_CHANGED, book.single().state)
        book = listOf(ContactRules.verify(book.single()))
        assertEquals(ContactState.VERIFIED, book.single().state)
        assertEquals(mallory, book.single().key)
        assertNull(book.single().pendingKey)
    }

    @Test fun evenThePreviousPinNeedsConfirmation() {
        add("Alice", alice, inPerson = true)
        assertEquals(AddResult.KEY_CHANGED, add("Alice", mallory))
        assertEquals(AddResult.KEY_CHANGED, add("Alice", alice))
        assertEquals(ContactState.KEY_CHANGED, book.single().state)
        assertEquals(alice, book.single().shownKey)
        assertEquals(AddResult.UNCHANGED, add("Alice", alice, inPerson = true))
        assertEquals(ContactState.KEY_CHANGED, book.single().state)
        book = listOf(ContactRules.verify(book.single()))
        assertEquals(ContactState.VERIFIED, book.single().state)
        assertEquals(alice, book.single().key)
        assertNull(book.single().pendingKey)
    }

    @Test fun similarNamesAreOneName() {
        add("Team Ä", alice, inPerson = true)
        for (same in listOf("team ä", " TEAM A\u0308 ", "\uFF34eam ä", "Te\u200Bam Ä", "\u202ETeam Ä", "Team\u200D Ä")) {
            assertTrue(same, ContactRules.sameName("Team Ä", same))
            assertEquals(AddResult.KEY_CHANGED, add(same, mallory))
            assertEquals("Team Ä", book.single().name)
            assertEquals(AddResult.KEY_CHANGED, add(same, alice))
            assertEquals(ContactState.KEY_CHANGED, book.single().state)
            book = listOf(ContactRules.verify(book.single()))
        }
        assertFalse(ContactRules.sameName("Team Ä", "Team A"))
        assertEquals(AddResult.DUPLICATE_KEY, add("Team A", alice))
        assertEquals(AddResult.ADDED, add("Team A", mallory))
        assertEquals(2, book.size)
    }

    @Test fun namesKeepNothingThatNobodySees() {
        assertEquals("AB", ContactRules.normalize(" \u202EA\u200BB\u2069\uFEFF "))
        assertNull(ContactRules.normalize("\u200B\u2060"))
        assertEquals("\uD83D\uDC69\u200D\uD83D\uDD27", ContactRules.normalize("\uD83D\uDC69\u200D\uD83D\uDD27"))
    }

    @Test fun namesAreVisibleSingleLinesOfValidText() {
        for (bad in listOf("\u200D\u200C", "A\u0000B", "A\nB", "A\u2028B", "A\uD800")) {
            assertNull(ContactRules.normalize(bad))
        }
        assertEquals("a\u200Db", ContactRules.normalize("a\u200Db"))
    }

    @Test fun oneKeyOneNameAndNeverOneself() {
        add("Alice", alice)
        assertEquals(AddResult.DUPLICATE_KEY, add("Other", alice))
        assertEquals(AddResult.SELF, add("Me", bob))
        assertEquals(AddResult.INVALID_NAME, add("  ", mallory))
        assertEquals(AddResult.INVALID_NAME, add("x".repeat(ContactRules.MAX_NAME + 1), mallory))
        assertEquals(1, book.size)
        assertThrows(IllegalArgumentException::class.java) { Contact(1, "x", alice, ContactState.KEY_CHANGED, null) }
        assertThrows(IllegalArgumentException::class.java) { Contact(1, "x", alice, ContactState.VERIFIED, mallory) }
    }
}
