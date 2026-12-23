// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import org.dropnet.core.AddResult
import org.dropnet.core.CompactCodec
import org.dropnet.core.DataCodec
import org.dropnet.core.FragmentCodec
import org.dropnet.core.LocalIdentity
import org.dropnet.core.Message
import org.dropnet.core.Reassembler
import org.dropnet.core.Sealed
import org.dropnet.core.SealedFrame
import java.util.UUID

/** Native SQLite + real codec test. No Bluetooth packets or radio claims. */
object RelaySelfTest {
    fun run(context: Context): String {
        val prefix = "selftest-${UUID.randomUUID()}"
        val ids = List(3) { UUID.randomUUID() }
        val names = List(3) { "$prefix-$it.sqlite" }
        val stores = names.mapIndexed { index, name -> NodeStore(context, name, ids[index]) }.toMutableList()
        try {
            val now = System.currentTimeMillis()
            val message = Message(UUID.randomUUID(), ids[0], ids[2], now - 1000, now + 60000, "DropNet synthetic relay")
            check(stores[0].acceptLocal(message, now) == NodeStore.Acceptance.RELAY)
            val sent = message.forwarded(now)
            val fragments = FragmentCodec.fragment(DataCodec.encode(sent), 1, 20)
            val assembler = Reassembler()
            var complete: ByteArray? = null
            for (fragment in fragments.reversed()) {
                assembler.accept("A", fragment, 0)?.let { complete = it.bytes }
            }
            check(complete != null)
            check(stores[1].accept(DataCodec.decodeForReceive(complete!!, now), now) == NodeStore.Acceptance.RELAY)
            stores[0].close() // A is unavailable for the second contact.
            stores[1].close()
            stores[1] = NodeStore(context, names[1], ids[1])
            val relayed = stores[1].queued(now).single().forwarded(now)
            check(stores[2].accept(DataCodec.decodeForReceive(DataCodec.encode(relayed), now), now) == NodeStore.Acceptance.DELIVERED)
            check(stores[2].inbox().single().id == message.id)
            val summaries = CompactCodec.planFrames(stores[2].inventory(now), 7L, 128)
            check(summaries.isNotEmpty())
            check(CompactCodec.decodeSummary(summaries.first()).contains(message.id.toString()))
            stores[2].close()
            stores[2] = NodeStore(context, names[2], ids[2])
            check(stores[2].accept(relayed, now) == NodeStore.Acceptance.DUPLICATE)
            check(stores[2].inbox().size == 1)
            check(runCatching { DataCodec.decode(byteArrayOf(1, 2)) }.isFailure)
            sealed(context, prefix, now)
            return "PASS: A → B; A offline; SQLite di B riaperto; B → C; una consegna; deduplica dopo riavvio; riepilogo e frammenti verificati; " +
                "v3 cifrato: relay opaco, consegna verificata, replay, mittente sconosciuto, testo in chiaro bloccato. Test sintetico, senza radio Bluetooth."
        } finally {
            stores.forEach { runCatching { it.close() } }
            // Only this run's explicitly disposable synthetic databases.
            names.forEach { context.deleteDatabase(it) }
        }
    }

    /** Sealed v3 path through real SQLite stores; in-memory test identities (not the Keystore one). */
    private fun sealed(context: Context, prefix: String, now: Long) {
        val alice = LocalIdentity.generate()
        val bob = LocalIdentity.generate()
        val mallory = LocalIdentity.generate()
        val names = List(3) { "$prefix-sealed-$it.sqlite" }
        val a = NodeStore(context, names[0], UUID.randomUUID(), identity = alice)
        val relay = NodeStore(context, names[1], UUID.randomUUID())
        val b = NodeStore(context, names[2], UUID.randomUUID(), identity = bob)
        try {
            check(a.addContact("Bob", bob.public) == AddResult.ADDED)
            check(b.addContact("Alice", alice.public) == AddResult.ADDED)
            val frame = Sealed.seal(alice, bob.public, now, 60000, 8, "ciao cifrato")
            check(a.acceptSealed(frame, now, local = true) == NodeStore.Acceptance.RELAY)
            val hop1 = SealedFrame.decode(a.queuedSealed(now).single().forwarded(now).encode())
            check(relay.acceptSealed(hop1, now) == NodeStore.Acceptance.RELAY) // opaque relay, no identity
            val hop2 = relay.queuedSealed(now).single().forwarded(now)
            // Pending (unverified) sender: dropped, counted, no inbox row.
            check(b.acceptSealed(hop2, now) == NodeStore.Acceptance.REJECTED)
            check(b.sealedInbox().isEmpty() && b.diagnostics()["sealed_unknown_sender"] == 1L)
            // Not decrypted again while nothing changes, and offered again once the contact is verified.
            check(b.knows(hop2.relayKey()) && hop2.relayKey() in b.inventory(now))
            b.markVerified("Alice")
            check(!b.knows(hop2.relayKey()))
            check(b.acceptSealed(hop2, now) == NodeStore.Acceptance.DELIVERED)
            check(b.sealedInbox().single().text == "ciao cifrato")
            check(b.knows(hop2.relayKey()) && !b.knows("s:${UUID.randomUUID()}"))
            check(b.acceptSealed(hop2, now) == NodeStore.Acceptance.DUPLICATE) // replay of (sender, id)
            // Mallory is not a contact: dropped.
            val spam = Sealed.seal(mallory, bob.public, now, 60000, 8, "spam").forwarded(now)
            check(b.acceptSealed(spam, now) == NodeStore.Acceptance.REJECTED && b.sealedInbox().size == 1)
            // Plaintext claiming Alice's routing ID never reaches the conversation; no plaintext to Bob.
            val forged = Message(UUID.randomUUID(), alice.public.routingUuid, b.nodeId, now - 1, now + 60000, "falso", 1, 8)
            check(b.accept(forged, now) == NodeStore.Acceptance.REJECTED && b.inbox().isEmpty())
            check(a.acceptLocal(Message(UUID.randomUUID(), a.nodeId, bob.public.routingUuid, now, now + 60000, "x"), now) ==
                NodeStore.Acceptance.REJECTED)
            // Key change blocks the contact until re-verified.
            check(b.addContact("Alice", mallory.public) == AddResult.KEY_CHANGED)
            val again = Sealed.seal(alice, bob.public, now, 60000, 8, "dopo").forwarded(now)
            check(b.acceptSealed(again, now) == NodeStore.Acceptance.REJECTED)
            // The user's own list: saved once, counted per neighbour that took it, cancellable; relayed copies are not listed.
            check(a.sendSealed("Bob", "non verificato", now) == NodeStore.SendResult.NO_VERIFIED_CONTACT)
            a.markVerified("Bob")
            check(a.sendSealed("Bob", "x".repeat(Sealed.MAX_TEXT_BYTES + 1), now) == NodeStore.SendResult.TOO_LONG)
            check(relay.sendSealed("Bob", "x", now) == NodeStore.SendResult.NO_IDENTITY)
            check(a.sendSealed("Bob", "dalla schermata", now) == NodeStore.SendResult.SAVED)
            val own = a.ownMessages(now).single()
            check(own.text == "dalla schermata" && own.petname == "Bob" && own.waiting && own.handedTo == 0)
            val offered = a.offers(includeSealed = true, now = now).single { it.key == own.key }
            check(offered.own && a.stillOffered(offered))
            a.ownHandedOver(own.key)
            check(a.ownMessages(now).single().handedTo == 1)
            check(!a.ownMessages(own.expires).single().waiting)
            val before = a.networkSummary(now)
            a.cancelOwn(own.key)
            check(!a.stillOffered(offered))
            check(a.ownMessages(now).isEmpty() && a.networkSummary(now).ownWaiting == before.ownWaiting - 1)
            check(relay.networkSummary(now).let { it.carriedForOthers == 1 && it.ownWaiting == 0 && it.usedBytes > 0 })
            b.deleteSealedReceived(b.sealedInbox().single().seq)
            check(b.sealedInbox().isEmpty())
        } finally {
            listOf(a, relay, b).forEach { runCatching { it.close() } }
            names.forEach { context.deleteDatabase(it) }
        }
    }
}
