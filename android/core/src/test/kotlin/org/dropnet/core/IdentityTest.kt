// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.security.MessageDigest
import java.util.Base64

class IdentityTest {
    private val alice = testIdentity("alice")

    private fun code(ed: ByteArray, x: ByteArray) =
        PublicIdentity.PREFIX + Base64.getUrlEncoder().withoutPadding().encodeToString(ed + x)

    @Test fun sharedInvalidKeysAreRefused() {
        val rows = vectorLines("invalid_public_keys.txt").map { it.split(" ", limit = 3) }
        assertTrue(rows.size >= 20)
        for ((kind, hex, why) in rows) {
            val code = if (kind == "ed25519") code(unhex(hex), alice.public.x) else code(alice.public.ed, unhex(hex))
            assertThrows("$kind $why", IllegalArgumentException::class.java) { PublicIdentity.parse(code) }
        }
        assertEquals(alice.public, PublicIdentity.parse(code(alice.public.ed, alice.public.x)))
    }

    @Test fun contactCodesAreCanonical() {
        val code = alice.public.contactCode()
        assertTrue(code.startsWith("dropnet:1:") && code.length == 96)
        assertEquals(alice.public, PublicIdentity.parse("  $code\n"))
        assertEquals(13, alice.public.safetyNumber().split(' ').size)
        listOf("", "dropnet:2:" + code.substring(10), code.dropLast(1), code + "A", code.replace(code[20], '+'),
            code.dropLast(1) + "B" /* non-zero trailing bits */).forEach {
            assertThrows(IllegalArgumentException::class.java) { PublicIdentity.parse(it) }
        }
        assertEquals("MZXW6YTBOI", Base32.encode("foobar".toByteArray()))
    }

    @Test fun keysCannotBeChangedFromOutside() {
        val pub = alice.public
        pub.ed[0] = (pub.ed[0] + 1).toByte(); pub.x[0] = 0; pub.fingerprint[0] = 0; pub.contactId[0] = 0
        assertEquals(testIdentity("alice").public, pub)
        assertArrayEquals(testIdentity("alice").public.fingerprint, pub.fingerprint)
    }

    @Test fun identitySurvivesStorage() {
        assertEquals(alice.public, LocalIdentity.import(alice.export()).public)
        assertThrows(IllegalArgumentException::class.java) { LocalIdentity.import(ByteArray(63)) }
        assertNotEquals(LocalIdentity.generate().public, LocalIdentity.generate().public)
    }
}

/** Only for tests: keys derived from a public label. */
internal fun testIdentity(name: String): LocalIdentity {
    fun key(label: String) = MessageDigest.getInstance("SHA-256").digest("DropNet test vector $label".toByteArray())
    return LocalIdentity(key("$name ed"), key("$name x"))
}

internal fun unhex(text: String) = ByteArray(text.length / 2) { text.substring(2 * it, 2 * it + 2).toInt(16).toByte() }

/** Lines of a file in protocol/vectors without comments and empty lines. */
internal fun vectorLines(name: String): List<String> =
    File(System.getProperty("dropnet.vectors"), name).readLines().filter { it.isNotBlank() && !it.startsWith("#") }
