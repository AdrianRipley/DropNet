// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.MAX_RECIPIENTS
import org.dropnet.core.SendResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import java.io.EOFException
import java.io.IOException
import java.nio.file.Files
import org.junit.Test
import org.w3c.dom.Element
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

class ScreenPolicyTest {
    @Test fun onlyCapacityErrorsSuggestFreeingSpace() {
        assertEquals(R.string.send_full, Words.notSent(SendResult.FULL))
        assertEquals(R.string.send_failed, Words.notSent(SendResult.SAVE_FAILED))
        assertEquals(R.string.send_key_unavailable, Words.notSent(SendResult.KEY_UNAVAILABLE))
    }

    @Test fun onlyPersistentDamagePermitsRecovery() {
        var calls = 0
        assertEquals("original", IdentityStore.readTwice { if (calls++ == 0) throw EOFException() else "original" })
        assertEquals(2, calls)
        assertThrows(IOException::class.java) { IdentityStore.readTwice<String> { throw IOException() } }
        assertThrows(EOFException::class.java) {
            var first = true
            IdentityStore.readTwice<String> {
                if (!first) throw EOFException()
                first = false
                throw IOException()
            }
        }
        assertEquals(null, IdentityStore.readTwice<String> { throw EOFException() })
        assertEquals(null, IdentityStore.readTwice<String> { throw javax.crypto.AEADBadTagException() })
    }

    @Test fun anInterruptedEraseAlwaysFinishesBeforeOpeningTheStore() {
        val dir = Files.createTempDirectory("erase").toFile()
        try {
            val marker = File(dir, "pending")
            val source = File(dir, "dropnet.sqlite")
            val target = File(dir, "dropnet4.sqlite")
            val archive = File(dir, "dropnet-old.sqlite")
            val keys = File(dir, "keys")
            val settings = File(dir, "settings")
            for (cut in 0..6) {
                listOf(source, archive, target, keys, settings, marker).forEach { it.writeText("old") }
                var writes = 0
                fun interrupt() { if (writes++ == cut) throw IOException() }
                fun finish() = Erase.finish(marker, { name ->
                    File(dir, name).delete()
                    if (!target.exists()) check(!source.exists() && !archive.exists())
                    interrupt()
                }, {
                    keys.delete()
                    interrupt()
                    settings.delete()
                    interrupt()
                })
                assertThrows(IOException::class.java) { interrupt(); finish(); interrupt() }
                finish()
                assertTrue(dir.list()!!.isEmpty())
                target.writeText("new")
                finish()
                assertEquals("new", target.readText())
            }
        } finally { dir.deleteRecursively() }
    }

    @Test fun noRequestsWhenPausedAndNoOptionalRequestUntilBackgroundIsReady() {
        val radio = listOf("scan", "connect")
        for (background in listOf(false, true)) {
            assertTrue(participationPermissions(false, background, radio, "notify").isEmpty())
            assertTrue(participationPermissions(false, background, emptyList(), "notify").isEmpty())
            assertEquals(radio, participationPermissions(true, background, radio, "notify"))
            assertTrue(participationPermissions(true, background, emptyList(), null).isEmpty())
        }
        assertTrue(participationPermissions(true, false, emptyList(), "notify").isEmpty())
        assertEquals(listOf("notify"), participationPermissions(true, true, emptyList(), "notify"))
    }

    @Test fun theSixLanguagesHaveTheSameKeysAndArguments() {
        val xml = DocumentBuilderFactory.newInstance().newDocumentBuilder()
        val argument = Regex("""%(\d+\$)?[ds]""")
        fun read(locale: String): Map<String, Set<String>> {
            val words = mutableMapOf<String, Set<String>>()
            val folder = File("src/main/res/values" + locale)
            for (file in folder.listFiles()!!.filter { it.name.startsWith("strings") && it.extension == "xml" }) {
                val entries = xml.parse(file).documentElement.childNodes
                for (i in 0 until entries.length) {
                    val entry = entries.item(i) as? Element ?: continue
                    if (entry.getAttribute("translatable") == "false") continue
                    val key = entry.getAttribute("name")
                    val value = entry.textContent
                    assertTrue(key, value.isNotBlank() && key !in words)
                    if (key == "pick_limit") assertTrue(value.contains(MAX_RECIPIENTS.toString()))
                    words[key] = argument.findAll(value).map { it.value }.toSet()
                }
            }
            return words
        }
        val english = read("")
        assertEquals(setOf("%d"), english["waiting_count"])
        assertEquals(setOf("%d"), english["state_travelling_by"])
        assertEquals(setOf("%d"), english["pick_count"])
        for (name in listOf("earlier_code", "unknown_code")) assertEquals(setOf("%s"), english[name])
        for (locale in listOf("-it", "-fr", "-es", "-de", "-pt-rPT")) assertEquals(locale, english, read(locale))
    }
}
