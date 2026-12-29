// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import org.dropnet.core.MAX_RECIPIENTS
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

class ScreenPolicyTest {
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
