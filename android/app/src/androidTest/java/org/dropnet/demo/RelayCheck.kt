// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.os.Bundle
import android.os.SystemClock
import android.widget.ListView
import android.widget.TextView
import org.dropnet.core.*
import java.io.File
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

/** One disposable installation per scenario. The service and the node live across reconnections. */
internal class RelayCheck(private val test: SelfTestInstrumentation) {
    private lateinit var host: Participation
    private val cache = test.targetContext.cacheDir
    private var offset = 0L // changed only on the node thread, between encounters
    private var ended = 0
    private val unread = ArrayList<Exception>() // what the key store of the system refused, on the node thread

    private fun <T> ask(work: (NodeApi) -> T): T {
        val result = CompletableFuture<Result<T>>()
        test.runOnMainSync { host.ask(work) { result.complete(it) } }
        return result.get(30, TimeUnit.SECONDS).getOrThrow()
    }

    private fun status(value: String) {
        test.sendStatus(1, Bundle().apply { putString("relay", value) })
    }

    fun run(scenario: String) {
        check(test.disposable && scenario in setOf("relay-mail", "relay-cut", "relay-load"))
        val input = File(cache, "relay-input")
        check(input.isFile)
        val reset = CompletableFuture<Boolean>()
        test.runOnMainSync {
            host = Participation.of(test.targetContext) { db, identity, vault ->
                val watched = object : KeyVault by vault {
                    override fun load(name: String) = try { vault.load(name) } catch (e: Exception) { unread += e; throw e }
                }
                Node(db, checkNotNull(identity), watched, { System.currentTimeMillis() + offset },
                    { SystemClock.elapsedRealtime() + offset })
            }
            host.eraseEverything { reset.complete(it) }
        }
        check(reset.get(15, TimeUnit.SECONDS))
        try {
            if (scenario == "relay-load") load(input) else mail(input, scenario == "relay-cut")
        } finally {
            input.delete()
            test.runOnMainSync { host.participate(false, false) }
            ask { Unit }
        }
    }

    private fun start() = test.runOnMainSync { host.participate(true, true) }

    private fun encounter() {
        val until = SystemClock.elapsedRealtime() + 140_000
        while (true) {
            val result = CompletableFuture<String>()
            test.runOnMainSync { host.report { result.complete(it) } }
            val report = result.get(10, TimeUnit.SECONDS)
            val links = report.lines().filter { " ms ble " in it && " mtu=" in it }
            if (links.size > ended) {
                ended++
                check(links.size == ended) { report }
                status(links.last().substringAfter(" ms "))
                return
            }
            check(SystemClock.elapsedRealtime() < until) { report }
            SystemClock.sleep(100)
        }
    }

    private fun mail(input: File, cut: Boolean) {
        val outgoing = listOf("A short", "A long " + "x".repeat(400))
        val incoming = listOf("C short", "C long " + "y".repeat(400))
        val contact = ask { node ->
            val other = checkNotNull(node.addContact("Peer", input.readText(), true).contact)
            check(other.state == ContactState.VERIFIED)
            node.receipts = true
            other.id
        }
        status(ask { it.me!!.contactCode() })
        // C removes the request once it too has verified the contact.
        val until = SystemClock.elapsedRealtime() + 10_000
        while (input.exists()) {
            check(SystemClock.elapsedRealtime() < until) { "waiting for C" }
            SystemClock.sleep(50)
        }
        ask { node ->
            for (text in outgoing) check(node.send(contact, text, 3) == SendResult.SAVED)
        }
        status("sent")
        start()
        encounter()
        ask { node ->
            val sent = node.messages(contact, 10)
            check(sent.size == 2 && sent.all { it.state == MessageState.TRAVELLING })
        }
        encounter()
        ask { node ->
            val sent = node.messages(contact, 10)
            check(sent.size == 2 && sent.all { it.state == MessageState.DELIVERED })
            check(node.overview().let { it.waiting == 0 && it.travelling == 0 && it.carried == 0 })
        }
        status("delivered")
        if (cut) {
            encounter()
            ask { node ->
                check(node.overview().carried == 1)
                check(node.messages(contact, 10).count { it.state == MessageState.RECEIVED } == 1)
            }
            status("partial")
        }
        encounter()
        ask { node ->
            val received = node.messages(contact, 10).filter { it.state == MessageState.RECEIVED }
            check(received.map { it.text }.sorted() == incoming.sorted())
            check(node.overview().carried == 2)
            offset += 3_600_000
            node.maintain()
            check(node.overview().carried == 0 && node.counters()["receipts_released"] == 2L) {
                "receipts not released: ${node.overview()} ${node.counters()}, clock ${System.currentTimeMillis()} " +
                    "+ $offset, messages ${node.messages(contact, 10).map { it.state to it.received }}, keys not read $unread"
            }
        }
        status("released")
        encounter()
        ask { node ->
            check(node.overview().let { it.waiting == 0 && it.travelling == 0 && it.carried == 0 })
            check(node.messages(contact, 10).size == 4)
        }
        test.runOnMainSync { host.participate(false, false) }
        chat(contact, outgoing, incoming)
    }

    // Inspect every row, including those outside the viewport on a small screen.
    private fun chat(contact: Long, outgoing: List<String>, incoming: List<String>) {
        val screen = ScreenDriver(test)
        test.runOnMainSync { Choices.setWelcomed(test.targetContext); Memory.chat = contact }
        try {
            val activity = test.startActivitySync(android.content.Intent(test.targetContext, MainActivity::class.java)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            screen.see(R.string.send)
            var shown = emptyList<Pair<String, String>>()
            screen.until("four message rows") {
                test.runOnMainSync {
                    val list = activity.findViewById<ListView>(R.id.list)
                    shown = (list.headerViewsCount until list.count - list.footerViewsCount).map { index ->
                        val row = list.adapter.getView(index, null, list)
                        row.findViewById<TextView>(R.id.text).text.toString() to
                            row.findViewById<TextView>(R.id.state).text.toString()
                    }
                }
                shown.size == 4
            }
            check(shown.map { it.first }.sorted() == (outgoing + incoming).sorted())
            check(shown.filter { it.first in outgoing }.all { screen.words(R.string.state_delivered) in it.second })
        } finally {
            screen.closeAll()
        }
    }

    private fun load(input: File) {
        ask { node ->
            check(input.inputStream().use { node.import(it) }.stored == 500)
            check(node.overview().carried == 500)
        }
        status("loaded")
        start()
        repeat(7) { index ->
            encounter()
            val count = ask { node ->
                // After four full links and a zero-room link, leave the ten-minute window.
                if (index == 4) offset += 600_001
                node.overview().carried
            }
            status("carried=$count")
        }
        ask { node ->
            check(File(cache, "relay-output").outputStream().use { node.export(it) } == 800)
        }
    }
}
