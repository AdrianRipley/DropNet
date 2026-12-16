// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.app.Activity
import android.app.Instrumentation
import android.os.Bundle
import android.os.Looper
import org.dropnet.core.LocalIdentity
import org.dropnet.core.Sealed
import org.dropnet.core.Message
import org.dropnet.core.planOffers
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Invoke with adb shell am instrument -w -r org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation; -r exposes the status field. */
class SelfTestInstrumentation : Instrumentation() {
    override fun onCreate(arguments: Bundle?) { super.onCreate(arguments); start() }
    override fun onStart() {
        val result = Bundle()
        try {
            verifyWorker()
            verifyDisconnectDuringCommit()
            verifyMalformedMigration()
            verifyMixedMigration()
            for (markers in listOf("absent", "empty", "existing")) verifyMigration(markers)
            verifyOffers()
            result.putString("stream", RelaySelfTest.run(targetContext) + "\n")
            result.putString("dropnet_status", "passed")
            finish(Activity.RESULT_OK, result)
        } catch (failure: Throwable) {
            result.putString("stream", "FAIL: ${failure.javaClass.simpleName}: ${failure.message}\n")
            result.putString("dropnet_status", "failed")
            finish(Activity.RESULT_CANCELED, result)
        }
    }

    private fun verifyWorker() {
        val done = CountDownLatch(3)
        val results = mutableListOf<Int>()
        val order = mutableListOf<Int>()
        repeat(3) { index ->
            Participation.submit({
                check(Looper.myLooper() != Looper.getMainLooper())
                order.add(index)
                check(index != 1) // A failed operation must not stop the queue.
                index
            }) {
                if (Looper.myLooper() == Looper.getMainLooper()) results.add(it.getOrDefault(-1))
                done.countDown()
            }
        }
        check(done.await(10, TimeUnit.SECONDS))
        check(order == listOf(0, 1, 2) && results == listOf(0, -1, 2))
    }

    private fun verifyDisconnectDuringCommit() {
        val node = UUID.randomUUID()
        val name = "disconnect-$node.sqlite"
        val message = Message(UUID.randomUUID(), UUID.randomUUID(), node, 0, 1000, "test", hops = 1)
        val admitted = CountDownLatch(1)
        val release = CountDownLatch(1)
        val drained = CountDownLatch(1)
        var connected = true
        var acknowledged = false
        try {
            Participation.submit({
                NodeStore(targetContext, name, node).use { store ->
                    // Keep the outer transaction open while the main looper closes the link.
                    val db = store.writableDatabase
                    db.beginTransaction()
                    try {
                        check(store.accept(message, 10) == NodeStore.Acceptance.DELIVERED)
                        admitted.countDown()
                        check(release.await(10, TimeUnit.SECONDS))
                        db.setTransactionSuccessful()
                    } finally { db.endTransaction() }
                }
            }, active = { connected }) { acknowledged = true }
            check(admitted.await(10, TimeUnit.SECONDS))
            runOnMainSync { connected = false }
            release.countDown()
            Participation.submit({ Unit }) { drained.countDown() }
            check(drained.await(10, TimeUnit.SECONDS))
            check(!acknowledged)
            NodeStore(targetContext, name, node).use { check(it.inbox().single() == message) }
        } finally {
            release.countDown()
            targetContext.deleteDatabase(name)
        }
    }

    private fun verifyMixedMigration() {
        val node = UUID.randomUUID()
        val name = "mixed-$node.sqlite"
        val sender = LocalIdentity.generate()
        val peer = LocalIdentity.generate().public
        val now = System.currentTimeMillis()
        val plain = Message(UUID.randomUUID(), node, peer.routingUuid, now, now + 60000, "legacy")
        val sealed = Sealed.seal(sender, peer, UUID.randomUUID(), now, 60000, 8, "sealed")
        fun open() = NodeStore(targetContext, name, node, maxMessages = 2, identity = sender)
        try {
            open().use { store ->
                check(store.acceptLocal(plain, now) == NodeStore.Acceptance.RELAY)
                store.addContact("Peer", peer)
                store.markVerified("Peer")
                check(store.acceptSealed(sealed, now, local = true) == NodeStore.Acceptance.RELAY)
                store.writableDatabase.execSQL("DELETE FROM local_origin WHERE id=?", arrayOf(plain.id.toString()))
                store.writableDatabase.version = 1
            }
            open().use { store ->
                check(store.queued(now).isEmpty() && store.blockedOwn(now).single() == plain)
                check(store.queuedSealed(now).single() == sealed)
                check(store.acceptLocal(plain.copy(id = UUID.randomUUID(), destination = UUID.randomUUID()), now)
                    == NodeStore.Acceptance.REJECTED)
            }
        } finally { targetContext.deleteDatabase(name) }
    }

    private fun verifyMalformedMigration() {
        val node = UUID.randomUUID()
        val name = "malformed-$node.sqlite"
        val damaged = Message(UUID.randomUUID(), node, UUID.randomUUID(), 0, 1000, "old")
        val intact = damaged.copy(id = UUID.randomUUID())
        val incoming = damaged.copy(id = UUID.randomUUID())
        try {
            val bytes = NodeStore(targetContext, name, node).use { store ->
                check(store.acceptLocal(damaged, 10) == NodeStore.Acceptance.RELAY)
                check(store.acceptLocal(intact, 10) == NodeStore.Acceptance.RELAY)
                val db = store.writableDatabase
                db.execSQL("DROP TABLE local_origin")
                db.execSQL("UPDATE queue SET body=X'00' WHERE id=?", arrayOf(damaged.id.toString()))
                db.version = 1
                store.usedBytes().toInt()
            }
            // Exercise the byte and count constraints independently.
            for ((capacity, count) in listOf(bytes to 3, 65536 to 2)) {
                NodeStore(targetContext, name, node, capacity, maxMessages = count).use { store ->
                    check(store.queued(10) == listOf(intact))
                    check(store.acceptLocal(incoming, 10) == NodeStore.Acceptance.REJECTED)
                    check(store.usedBytes() == bytes.toLong())
                    store.readableDatabase.rawQuery("SELECT id FROM local_origin", null).use {
                        check(it.count == 1 && it.moveToFirst() && it.getString(0) == intact.id.toString())
                    }
                }
            }
        } finally { targetContext.deleteDatabase(name) }
    }

    private fun verifyMigration(markers: String) {
        val node = UUID.randomUUID()
        val name = "upgrade-$node.sqlite"
        val local = Message(UUID.randomUUID(), node, UUID.randomUUID(), 0, 1000, "old")
        // A relay claiming the local source is still unprotected.
        val relay = local.copy(id = UUID.randomUUID(), hops = 1, expires = 2000)
        val added = local.copy(id = UUID.randomUUID(), text = "new")
        fun open() = NodeStore(targetContext, name, node, maxMessages = 2)
        try {
            open().use { store ->
                check(store.acceptLocal(local, 10) == NodeStore.Acceptance.RELAY)
                check(store.accept(relay, 10) == NodeStore.Acceptance.RELAY)
                val db = store.writableDatabase
                when (markers) {
                    "absent" -> db.execSQL("DROP TABLE local_origin")
                    "empty" -> db.execSQL("DELETE FROM local_origin")
                    "existing" -> db.execSQL("INSERT INTO local_origin VALUES(?)", arrayOf(relay.id.toString()))
                }
                db.version = 1
            }
            open().use { store ->
                check(store.writableDatabase.version == 2)
                val expected = if (markers == "existing") NodeStore.Acceptance.REJECTED else NodeStore.Acceptance.RELAY
                check(store.acceptLocal(added, 10) == expected)
            }
            open().use { store ->
                val second = if (markers == "existing") relay else added
                check(store.queued(10).toSet() == setOf(local, second))
                check(store.acceptLocal(added.copy(id = UUID.randomUUID()), 10) == NodeStore.Acceptance.REJECTED)
            }
        } finally { targetContext.deleteDatabase(name) }
    }

    private fun verifyOffers() {
        val node = UUID.randomUUID()
        val name = "offers-$node.sqlite"
        val peer = UUID.randomUUID()
        val source = UUID.randomUUID()
        val other = UUID.randomUUID()
        try {
            NodeStore(targetContext, name, node).use { store ->
                repeat(65) {
                    val message = Message(UUID.randomUUID(), source, if (it == 64) peer else other,
                        it.toLong(), 1000, "relay", hops = 1)
                    check(store.accept(message, 100) == NodeStore.Acceptance.RELAY)
                }
                val snapshot = store.queued(100)
                check(planOffers(snapshot, peer, emptyList()).first() == snapshot.last())
                val partial = planOffers(snapshot, peer, listOf({ it == snapshot.first().id.toString() }))
                check(partial.first() == snapshot.last() && partial.size == 64)
            }
        } finally { targetContext.deleteDatabase(name) }
    }
}
