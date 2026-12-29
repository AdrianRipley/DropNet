// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Random

/** Whole nodes on a real SQLite that meet in memory: what docs/ARCHITECTURE.md and protocol/SPEC.md ask of a node. */
class NodeTest {
    private val time = Time()
    private val alice = Peer("alice", time)
    private val bob = Peer("bob", time)
    private val carol = Peer("carol", time)
    private val toBob = alice.knows(bob)
    private val toAlice = bob.knows(alice)
    private val minute = 60_000L
    private val moved = Session.Outcome.MOVED to Session.Outcome.MOVED
    private val idle = Session.Outcome.IDLE to Session.Outcome.IDLE

    private fun stranger(name: String) = Peer(name, time, identity = null)
    private fun fresh(count: Int, seed: Long) = items(Random(seed), count) { time.wall / HOUR_MILLIS + 72 }
    private fun file(items: List<ByteArray>) = dropFile(items).inputStream()
    private fun load(peer: Peer, count: Int, seed: Long): List<Pair<Envelope, Receipt>> {
        val made = fresh(count, seed)
        assertEquals(count, peer.node.import(file(made.map { it.first.raw })).stored)
        return made
    }
    private fun only(peer: Peer, contact: Long) = peer.node.messages(contact, 10).single()
    private fun exported(peer: Peer) = ByteArrayOutputStream().also { peer.node.export(it) }.toByteArray()

    private inline fun <reified T : Throwable> failure(block: () -> Unit): T {
        try { block() } catch (e: Throwable) { if (e is T) return e else throw e }
        throw AssertionError("Nothing was thrown")
    }

    private fun history(rows: Int) {
        bob.db.raw("INSERT INTO message(contact, mine, body, created, received, expires, state, taken, unread, unsupported) " +
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < $rows) " +
            "SELECT $toAlice, 0, x'61', i, i / 3, i, 0, 0, 1, 0 FROM n")
    }

    @Test fun onlyDisplayedIdsCountEvenWhenTheLastArrivalWasInsertedFirst() {
        history(201)
        val page = bob.node.messages(toAlice, 200)
        assertEquals(200, page.size)
        bob.node.markRead(toAlice, page.takeLast(4).map { it.id })
        assertEquals(197, bob.node.overview().unread)
        bob.node.markRead(toAlice, page.map { it.id })
        assertEquals(1, bob.node.overview().unread)
        assertEquals(1L, bob.node.messages(toAlice, 201).single { it.unread }.id)
        bob.db.raw("UPDATE message SET unread = 1, received = 30 - id * 10 WHERE id <= 2")
        val pair = bob.node.messages(toAlice, 201).filter { it.unread }
        assertEquals(listOf(2L, 1L), pair.map { it.id })
        bob.node.markRead(toAlice, pair.map { it.id })
        assertEquals(0, bob.node.overview().unread)
    }

    @Test fun everyArrivalIsReachableInBothDirectionsWithTies() {
        history(10_001)
        val all = ArrayList<Long>()
        var edge: Boundary? = null
        repeat(51) {
            val page = bob.node.messages(toAlice, 200, edge)
            all.addAll(0, page.map { it.id })
            edge = page.first().let { Boundary(it.received, it.id, false) }
        }
        assertEquals((1L..10_001L).toList(), all)
        assertTrue(bob.node.messages(toAlice, 200, edge).isEmpty())
        edge = edge!!.copy(newer = true)
        repeat(50) { index ->
            val page = bob.node.messages(toAlice, 200, edge)
            assertEquals(all.subList(1 + index * 200, 201 + index * 200), page.map { it.id })
            edge = page.last().let { Boundary(it.received, it.id, true) }
        }
        assertTrue(bob.node.messages(toAlice, 200, edge).isEmpty())
    }

    @Test fun aSingleQueryIncludesEmptyContactsAndTheLatestPreviewWithUnreadTotals() {
        history(200)
        bob.knows(carol)
        bob.node.markRead(toAlice, listOf(4L, 6L))
        val log = ArrayList<String>().also { bob.db.seen = it }
        val list = bob.node.chatList()
        assertEquals(listOf(Sql.CHATS), log)
        assertEquals(2, list.contactCount)
        assertEquals(200L, list.chats.single().last.id)
        assertEquals(198, list.chats.single().unread)
        log.clear()
        assertEquals(toAlice, bob.node.contact(toAlice)?.id)
        assertEquals(listOf(Sql.CONTACT_BY_ID), log)
    }

    @Test fun aCleanupThatKeepsFailingDoesNotHideTheKeysAlreadyHere() {
        val peer = Peer("peer", time)
        val orphan = ByteArray(32) { 7 }
        peer.db.exec(Sql.META_SET, "pending_receive_key", orphan)
        var refuse = true
        val vault = object : KeyVault by peer.vault {
            override fun delete(name: String) { if (refuse) throw java.io.IOException("busy") else peer.vault.delete(name) }
        }
        val node = Node(peer.db, peer.identity, vault, { time.wall }, { time.elapsed })
        time.advance(Limits.NEW_KEY_HOURS * HOUR_MILLIS)
        node.inbox.rotate(time.wall)
        assertEquals(1, node.inbox.announcement(time.wall).size)
        assertEquals(1, peer.db.query(Sql.KEYS) { it.bytes(0) }.size)
        assertEquals(1, peer.count("meta", "name = 'pending_receive_key'"))
        refuse = false
        node.inbox.rotate(time.wall)
        assertEquals(2, peer.db.query(Sql.KEYS) { it.bytes(0) }.size)
        assertEquals(0, peer.count("meta", "name = 'pending_receive_key'"))
    }

    @Test fun aRestartAfterEachRotationWriteKeepsOnlyCommittedKeys() {
        class Interrupted : Error()
        // Marker, vault, insertion, marker removal, transaction commit.
        for (cut in 1..5) {
            val peer = Peer("peer", time)
            val initial = peer.vault.secrets.keys.single()
            var writes = 0
            fun wrote() { if (++writes == cut) throw Interrupted() }
            val db = object : Db by peer.db {
                override fun exec(sql: String, vararg args: Any?) = peer.db.exec(sql, *args).also {
                    if (sql == Sql.META_DELETE && args.firstOrNull() == "pending_receive_key") wrote()
                }
                override fun insert(sql: String, vararg args: Any?) = peer.db.insert(sql, *args).also { if (sql == Sql.KEY_INSERT) wrote() }
                override fun <T> transaction(block: () -> T) = peer.db.transaction(block).also {
                    if (writes == 4 || writes == 0 && peer.count("meta", "name = 'pending_receive_key'") == 1) wrote()
                }
            }
            val vault = object : KeyVault by peer.vault {
                override fun save(name: String, secret: ByteArray) { peer.vault.save(name, secret); wrote() }
            }
            val node = Node(db, peer.identity, vault, { time.wall }, { time.elapsed })
            time.advance(Limits.NEW_KEY_HOURS * HOUR_MILLIS)
            failure<Interrupted> { node.inbox.rotate(time.wall) }
            val before = peer.vault.secrets.keys.toSet()
            peer.restart(close = false)
            val committed = peer.db.query(Sql.KEYS) { "receive-" + hex(it.bytes(0)) }.toSet()
            assertEquals(2, committed.size)
            assertTrue(initial in committed)
            assertEquals(committed, peer.vault.secrets.keys)
            if (cut == 5) assertEquals(before, committed)
            assertEquals(0, peer.count("meta", "name = 'pending_receive_key'"))
        }
    }

    // Delivery, receipts, cancellation

    @Test fun maintenanceLeavesAnArrivalToTheLinkUntilItsAck() {
        alice.node.send(toBob, "private", 3)
        val envelope = Envelope(exported(alice).drop(FILE_MAGIC.size + 2).toByteArray())
        val link = bob.node.open(false, "peer", LinkKind.BLUETOOTH) as Link
        assertEquals(STORED, link.admit(envelope))
        link.consider(envelope)
        bob.node.maintain()
        assertEquals(0, bob.count("message"))
        link.end()
        assertEquals(1, bob.count("message"))
    }

    @Test fun failedDisableStopsReleaseAndIsRetried() {
        alice.node.send(toBob, "private", 3)
        meet(alice, bob)
        bob.db.failing = { it == Sql.DUE_CLEAR }
        assertTrue(runCatching { bob.node.receipts = false }.isFailure)
        bob.db.failing = { false }
        time.advance(61 * minute)
        bob.node.maintain()
        bob.restart(close = false)
        assertEquals(0, bob.count("receipt"))
        assertEquals(0, bob.count("due"))
        assertFalse(bob.node.receipts)
    }

    @Test fun reEnablingAfterFailedDisableDoesNotPublishOldConfirmations() {
        alice.node.send(toBob, "private", 3)
        meet(alice, bob)
        bob.db.failing = { it == Sql.META_SET }
        assertTrue(runCatching { bob.node.receipts = false }.isFailure)
        bob.db.failing = { false }
        bob.node.receipts = true
        assertEquals(0, bob.count("due"))
    }

    @Test fun replacingTheVerifiedKeyDropsPendingConfirmationsEvenAfterTextDeletion() {
        alice.node.send(toBob, "private", 3)
        meet(alice, bob)
        assertTrue(bob.node.delete(only(bob, toAlice).id))
        bob.node.addContact(alice.name, carol.code(), false)
        assertEquals(1, bob.count("due"))
        assertTrue(bob.node.verify(toAlice, carol.node.me!!))
        bob.restart()
        assertEquals(0, bob.count("due"))
        assertEquals(1, bob.count("delivered"))
    }

    @Test fun legacyPendingReceiptIsNotAssignedToAReplacementKey() {
        alice.node.send(toBob, "old key", 3)
        meet(alice, bob)
        restoreLegacyQueue()
        // Version one kept both the old text and pending receipt on replacement.
        val replacement = carol.node.me!!
        bob.db.exec(Sql.CONTACT_UPDATE, replacement.ed, replacement.x, ContactState.VERIFIED.ordinal, null, null, toAlice)
        bob.restart(close = false)
        assertEquals(0, bob.count("due"))
        assertEquals(1, bob.count("message"))
        assertEquals(1, bob.count("delivered"))
    }

    @Test fun schemaTwoChecksTheOriginalSenderEvenAfterTextDeletion() {
        val toCarol = bob.knows(carol)
        alice.node.send(toBob, "old key", 3)
        carol.node.send(carol.knows(bob), "keep", 3)
        meet(alice, bob)
        meet(carol, bob)
        for (id in listOf(toAlice, toCarol)) assertTrue(bob.node.delete(only(bob, id).id))
        bob.node.close()
        // Version two kept the queue on verified replacement, with the same contact id.
        val replacement = testIdentity("new").public
        bob.db.exec(Sql.CONTACT_UPDATE, replacement.ed, replacement.x, ContactState.VERIFIED.ordinal, null, null, toAlice)
        bob.db.exec(Sql.DUE_INSERT, ByteArray(16), ByteArray(1), 0, 0, toCarol)
        restoreMessageTable(bob, 2)
        bob.db.failing = { it == Sql.META_SET }
        assertThrows(java.sql.SQLException::class.java) { bob.restart(close = false) }
        bob.db.failing = { false }
        assertEquals(3, bob.count("due"))
        bob.restart(close = false)
        assertEquals(1, bob.count("due"))
        assertEquals(1, bob.count("due", "contact = $toCarol"))
        assertEquals(2, bob.count("delivered"))
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(1, bob.count("receipt"))
    }

    @Test fun upgradeReadsTheSameContactOnlyOncePerPage() {
        repeat(2) { alice.node.send(toBob, "keep $it", 3) }
        meet(alice, bob)
        bob.node.close()
        restoreMessageTable(bob, 2)
        val seen = mutableListOf<String>()
        bob.db.seen = seen
        bob.restart(close = false)
        assertEquals(2, bob.count("due"))
        assertEquals(1, seen.count { it == Sql.CONTACT_BY_ID })
    }

    @Test fun aReceiptInTheSameFileBatchDoesNotLeaveAnotherConfirmationPending() {
        alice.node.send(toBob, "closed", 3)
        val first = exported(alice)
        assertTrue(alice.node.cancel(only(alice, toBob).id))
        val both = first + exported(alice).drop(FILE_MAGIC.size).toByteArray()
        assertEquals(2, bob.node.import(both.inputStream()).stored)
        assertEquals(1, bob.count("message"))
        assertEquals(1, bob.count("receipt"))
        assertEquals(0, bob.count("due"))
    }

    @Test fun receiptFrameRollbackDoesNotChargeTheWindow() {
        val peer = stranger("relay")
        val receipts = fresh(Limits.RECEIPTS_PER_WINDOW, 1).map { it.second }
        var inserts = 0
        peer.db.failing = { it == Sql.RECEIPT_INSERT && ++inserts == 2 }
        assertTrue(runCatching { peer.node.hold.learnAll(receipts.take(2)) }.isFailure)
        peer.db.failing = { false }
        assertEquals(0, peer.count("receipt"))
        assertEquals(Limits.RECEIPTS_PER_WINDOW, receipts.chunked(RECEIPTS_PER_FRAME).sumOf(peer.node.hold::learnAll))
    }

    @Test fun aLaterFailureDoesNotHideTheReceiptAlreadyPublished() {
        alice.node.send(toBob, "one", 3)
        alice.node.send(toBob, "two", 3)
        meet(alice, bob)
        bob.changes.clear()
        time.advance(61 * minute)
        var inserts = 0
        bob.db.failing = { it == Sql.RECEIPT_INSERT && ++inserts == 2 }
        bob.node.maintain()
        assertEquals(1, bob.count("receipt"))
        assertEquals(1, bob.count("due"))
        assertEquals(1L, bob.node.counters()["receipts_released"])
        assertTrue(Change.OFFER in bob.changes)
        bob.db.failing = { false }
        bob.node.maintain()
        assertEquals(2L, bob.node.counters()["receipts_released"])
        assertEquals(0, bob.count("due"))
    }

    @Test fun stoppingConfirmationsIsAtomicAndDoesNotRecallPublishedReceiptsOrPreventCancellation() {
        alice.node.send(toBob, "public", 3)
        meet(alice, bob)
        time.advance(61 * minute)
        bob.node.maintain()
        alice.node.send(toBob, "private", 3)
        meet(alice, bob)
        assertEquals(1, bob.count("due"))
        bob.db.failing = { it == Sql.DUE_CLEAR }
        assertTrue(runCatching { bob.node.receipts = false }.isFailure)
        bob.db.failing = { false }
        bob.restart(close = false)
        assertTrue(bob.node.receipts)
        assertEquals(1, bob.count("due"))
        bob.node.receipts = false
        bob.node.receipts = true
        bob.restart(close = false)
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(1, bob.count("receipt"))
        meet(alice, bob)
        assertEquals(MessageState.TRAVELLING, alice.states(toBob)["private"])
        alice.node.receipts = false
        val privateMessage = alice.node.messages(toBob, 2).single { it.text == "private" }
        assertTrue(alice.node.cancel(privateMessage.id))
        meet(alice, bob)
        assertEquals(2, bob.count("receipt"))
    }

    @Test fun removingOneContactDropsOnlyTheirPendingConfirmationsEvenAfterTextDeletion() {
        val other = bob.knows(carol)
        carol.node.send(carol.knows(bob), "keep", 3)
        alice.node.send(toBob, "discard", 3)
        meet(alice, bob)
        meet(carol, bob)
        assertTrue(bob.node.delete(only(bob, toAlice).id))
        assertTrue(bob.node.delete(only(bob, other).id))
        assertEquals(2, bob.count("due"))
        bob.restart()
        bob.db.failing = { it == Sql.CONTACT_DELETE }
        assertTrue(runCatching { bob.node.removeContact(toAlice) }.isFailure)
        assertEquals(2, bob.count("due"))
        bob.db.failing = { false }
        bob.node.removeContact(toAlice)
        assertEquals(1, bob.count("due"))
        bob.restart(close = false)
        time.advance(61 * minute)
        bob.node.maintain()
        meet(alice, bob)
        meet(carol, bob)
        assertEquals(MessageState.TRAVELLING, only(alice, toBob).state)
        assertEquals(MessageState.DELIVERED, only(carol, carol.knows(bob)).state)
    }

    @Test fun aBackwardClockCorrectionNeverBringsAPendingConfirmationForward() {
        alice.node.send(toBob, "later", 3)
        meet(alice, bob)
        val due = (bob.db.raw("SELECT release_at FROM due").single().single() as Number).toLong()
        bob.shift = -25 * HOUR_MILLIS
        bob.restart()
        bob.node.maintain()
        assertEquals(0, bob.count("receipt"))
        assertEquals(1, bob.count("due"))
        bob.shift = 0
        time.advance(due - time.wall - 1)
        bob.node.maintain()
        assertEquals(0, bob.count("receipt"))
        time.advance(1)
        bob.node.maintain()
        assertEquals(1, bob.count("receipt"))
    }

    @Test fun aReceivedCancellationAlsoRetiresThePrivateConfirmation() {
        alice.node.send(toBob, "cancel", 3)
        meet(alice, bob)
        assertEquals(1, bob.count("due"))
        assertTrue(alice.node.cancel(only(alice, toBob).id))
        meet(alice, bob)
        assertEquals(0, bob.count("due"))
        assertEquals(1, bob.count("receipt"))
        assertEquals(0L, bob.node.counters()["receipts_released"])
    }

    private fun restoreLegacyQueue() {
        bob.node.close()
        bob.db.raw("ALTER TABLE due RENAME TO old_due")
        bob.db.raw("CREATE TABLE due(id BLOB PRIMARY KEY NOT NULL, raw BLOB NOT NULL, expires INTEGER NOT NULL, release_at INTEGER NOT NULL)")
        bob.db.raw("INSERT INTO due SELECT id, raw, expires, release_at FROM old_due")
        bob.db.raw("DROP TABLE old_due")
        restoreMessageTable(bob, 1)
    }

    /** Rebuild the old table using only operations available on the oldest supported SQLite. */
    private fun restoreMessageTable(peer: Peer, version: Int) {
        val columns = "id,contact,mine,body,created,received,expires,envelope,secret,state,taken,unread,unsupported"
        peer.db.raw("ALTER TABLE message RENAME TO old_message")
        peer.db.raw(Sql.SCHEMA.single { it.startsWith("CREATE TABLE message") }.replace(", current_code INTEGER", ""))
        peer.db.raw("INSERT INTO message SELECT $columns FROM old_message")
        peer.db.raw("DROP TABLE old_message")
        peer.db.raw("CREATE INDEX message_contact ON message(contact, received)")
        peer.db.exec(Sql.META_SET, "schema", version)
    }

    @Test fun schemaOneDropsTheEntireQueueWhenConfirmationsAreDisabled() {
        alice.node.send(toBob, "private", 3)
        meet(alice, bob)
        restoreLegacyQueue()
        bob.db.exec(Sql.META_SET, "receipts", 0)
        bob.restart(close = false)
        assertFalse(bob.node.receipts)
        assertEquals(0, bob.count("due"))
        bob.node.receipts = true
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(0, bob.count("receipt"))
    }

    @Test fun schemaOnePreservesAttributableConfirmationsAndDiscardsOrphans() {
        alice.node.send(toBob, "keep", 3)
        alice.node.send(toBob, "orphan", 3)
        meet(alice, bob)
        assertTrue(bob.node.delete(bob.node.messages(toAlice, 2).last().id))
        restoreLegacyQueue()
        bob.db.failing = { it == Sql.META_SET }
        assertTrue(runCatching { bob.restart(close = false) }.isFailure)
        bob.db.failing = { false }
        assertEquals(2, bob.count("due"))
        assertEquals(4, bob.db.raw("PRAGMA table_info(due)").size)
        bob.restart(close = false)
        assertEquals(1, bob.count("due"))
        assertEquals(1, bob.count("due", "contact = $toAlice"))
        assertEquals(2, bob.count("delivered"))
        bob.node.removeContact(toAlice)
        assertEquals(0, bob.count("due"))
    }

    @Test fun aStoredEnvelopeExpiringAfterTheAckIsNotOpened() {
        alice.node.send(toBob, "expired", 1)
        val expires = (alice.db.raw("SELECT expires FROM envelope").single().single() as Number).toLong()
        val met = meet(alice, bob) { side, frame ->
            if (side == 'R' && Frame.decode(frame) is Frame.Ack) bob.shift = expires * HOUR_MILLIS - time.wall
            frame
        }
        assertEquals(listOf(STORED), met.acks('R'))
        assertTrue(bob.texts(toAlice).isEmpty())
        assertEquals(0, bob.count("due"))
        assertEquals(0, bob.count("delivered"))
    }

    @Test fun aLateAckDoesNotChangeTheCopyCountAfterCancellation() {
        alice.node.send(toBob, "cancel", 3)
        val id = only(alice, toBob).id
        meet(alice, bob) { side, frame ->
            if (side == 'R' && Frame.decode(frame) is Frame.Ack) assertTrue(alice.node.cancel(id))
            frame
        }
        assertEquals(MessageState.CANCELLED, only(alice, toBob).state)
        assertEquals(0, only(alice, toBob).takenBy)
        assertEquals(1L, alice.node.counters()["envelopes_taken"])
    }

    @Test fun knownAndUnknownExpiredArrivalsUseDifferentAttemptsOnOverlappingLinks() {
        val samples = load(bob, 1, 21)
        val unknown = fresh(1, 22).single().first
        time.advance(72 * HOUR_MILLIS)
        val one = bob.node.open(true, "same", LinkKind.BLUETOOTH) as Link
        val two = bob.node.open(true, "same", LinkKind.BLUETOOTH) as Link
        assertEquals(KNOWN, one.admit(samples.single().first))
        assertEquals(REFUSED, two.admit(unknown))
        one.end()
        assertEquals(Limits.TRIED_PER_NEIGHBOUR - Limits.ROOM, bob.node.tries.left(time.elapsed, "same"))
        two.end()
        assertEquals(Limits.TRIED_PER_NEIGHBOUR - 1, bob.node.tries.left(time.elapsed, "same"))
    }

    @Test fun missingMaintenanceDoesNotSuppressTheNextWeeklyAnnouncement() {
        repeat(3) {
            time.advance(Limits.NEW_KEY_HOURS * HOUR_MILLIS)
            alice.node.maintain()
        }
        assertEquals(4, alice.count("receive_key"))
        time.advance(2 * Limits.NEW_KEY_HOURS * HOUR_MILLIS)
        // Sending can precede the first delayed maintenance pass.
        alice.node.send(toBob, "new week", 3)
        alice.node.maintain()
        assertEquals(5, alice.count("receive_key"))
        assertTrue(alice.vault.deleted.isEmpty())
        meet(alice, bob)
        val last = (bob.db.raw("SELECT receive_last FROM contact").single().single() as Number).toLong()
        assertEquals(time.wall / HOUR_MILLIS + RECEIVE_KEY_HOURS, last)
        time.advance(HOUR_MILLIS)
        alice.node.maintain()
        assertEquals(3, alice.count("receive_key"))
    }

    @Test fun aTemporaryClockLeadDoesNotCountAsTwoExpiryObservations() {
        time.advance((RECEIVE_KEY_HOURS + MAX_AHEAD_HOURS) * HOUR_MILLIS)
        alice.shift = HOUR_MILLIS
        alice.node.maintain()
        alice.shift = 0
        alice.restart()
        alice.node.maintain()
        time.advance(2 * HOUR_MILLIS)
        alice.node.maintain()
        assertTrue(alice.vault.deleted.isEmpty())
        time.advance(HOUR_MILLIS)
        alice.node.maintain()
        assertEquals(1, alice.vault.deleted.size)
    }

    @Test fun theNewestKeyIsAnnouncedAsSoonAsTheClockCatchesUp() {
        val original = alice.db.query(Sql.KEYS) { it.bytes(0) }.single()
        alice.shift = -72 * HOUR_MILLIS
        alice.node.maintain()
        assertEquals(2, alice.count("receive_key"))
        alice.shift = 0
        alice.node.send(toBob, "clock corrected", 3)
        meet(alice, bob)
        assertArrayEquals(original, bob.db.contact(toAlice)!!.receiveKey)
    }

    @Test fun aFullSetOfFutureKeysNeverHidesTheOldestHeldKeyFromOpening() {
        val original = bob.db.query(Sql.KEYS) { it.bytes(0) }.single()
        // Simulate keys from a clock repeatedly set too far ahead. Future keys must not be announced or deleted.
        repeat(Limits.RECEIVE_KEYS - 1) { index ->
            val private = ByteArray(32).also { Random(90L + index).nextBytes(it) }
            val public = Sealing.publicOf(private)
            bob.vault.save("receive-" + hex(public), private)
            bob.db.insert(Sql.KEY_INSERT, public, time.wall / HOUR_MILLIS + RECEIVE_KEY_HOURS + 1 + index)
        }
        bob.shift = -25 * HOUR_MILLIS
        bob.restart()
        assertTrue(bob.node.inbox.announcement(time.wall + bob.shift).isEmpty())
        assertEquals(SendResult.KEY_UNAVAILABLE, bob.node.send(toAlice, "no announcement", 3))
        assertEquals(0, bob.count("message"))
        assertEquals(0, bob.count("envelope"))
        assertEquals(Limits.RECEIVE_KEYS, bob.vault.secrets.size)
        assertTrue(bob.vault.deleted.isEmpty())
        val wire = Sealing.seal(alice.identity!!, bob.identity!!.public, "old key", time.wall,
            time.wall / HOUR_MILLIS + 72, ByteArray(16) { 1 }, receiveKey = original)
        assertEquals(1, bob.node.import(file(listOf(wire.raw))).stored)
        assertEquals(listOf("old key"), bob.texts(toAlice))
    }

    @Test fun replayMemoryAlsoNeedsTwoConfirmedObservationsAfterRestart() {
        alice.node.send(toBob, "once", 1)
        meet(alice, bob)
        assertTrue(bob.node.delete(only(bob, toAlice).id))
        val until = (bob.db.raw("SELECT until FROM delivered").single().single() as Number).toLong()
        time.advance(until - time.wall - HOUR_MILLIS)
        bob.shift = HOUR_MILLIS
        bob.node.maintain()
        bob.shift = 0
        bob.restart()
        bob.node.maintain()
        time.advance(2 * HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(1, bob.count("delivered"))
        time.advance(HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(0, bob.count("delivered"))
    }

    @Test fun aReceiptClosingARememberedIdFreesItsSlotBeforeRememberingTheVictim() {
        val peer = stranger("full")
        val many = fresh(Limits.RECEIPTS, 91)
        val all = ByteArrayOutputStream().apply {
            write(FILE_MAGIC)
            for ((_, receipt) in many) write(DropFile.item(receipt.raw))
        }
        assertEquals(Limits.RECEIPTS, peer.node.import(all.toByteArray().inputStream()).stored)
        val incoming = fresh(1, 92).single().second
        val victim = peer.db.query(Sql.RECEIPT_LEAST) { hex(it.bytes(0)) }.single()
        peer.db.raw("INSERT INTO envelope SELECT CAST(printf('%016d', rowid) AS BLOB), NULL, expires, 0, '', 0, 1, 0 " +
            "FROM receipt LIMIT ${Limits.OTHER_IDS - 1}")
        peer.db.insert(Sql.ENVELOPE_REMEMBER, incoming.id.bytes, incoming.expires, time.wall, Opening.NOT_FOR_US)
        assertEquals(1, peer.node.import(file(listOf(incoming.raw))).stored)
        peer.restart()
        assertEquals(Limits.OTHER_IDS, peer.count("envelope", "held = 0"))
        assertEquals(1, peer.count("envelope", "id = x'$victim' AND held = 0"))
        assertEquals(1, peer.count("receipt", "id = x'${hex(incoming.id.bytes)}'"))
        assertEquals(0, peer.count("envelope", "id = x'${hex(incoming.id.bytes)}'"))
        val reader = stranger("reader")
        assertEquals(Limits.RECEIPTS, reader.node.import(exported(peer).inputStream()).stored)
        // Knowing this id from a receipt alone gives it no priority, even after a restart.
        val forgotten = many.single { hex(it.second.id.bytes) == victim }.second
        assertEquals(REFUSED, peer.node.hold.learn(forgotten))
        peer.db.exec(Sql.RECEIPT_DELETE, incoming.id.bytes)
        assertEquals(STORED, peer.node.hold.learn(forgotten))
        assertEquals(1, peer.count("receipt", "id = x'$victim' AND had = 0"))
        peer.assertConsistent()
    }

    @Test fun sendingAndVerifyingDoNotRevalidateEveryOtherContact() {
        alice.knows(carol)
        val log = ArrayList<String>().also { alice.db.seen = it }
        assertTrue(alice.node.verify(toBob, bob.node.me!!))
        assertEquals(SendResult.SAVED, alice.node.send(toBob, "hello", 3))
        assertFalse(Sql.CONTACTS in log)
    }

    @Test fun aDamagedDelayedReceiptCannotCloseAnotherEnvelope() {
        alice.node.send(toBob, "hello", 3)
        meet(alice, bob)
        val other = fresh(1, 21).single()
        bob.node.import(file(listOf(other.first.raw)))
        bob.db.raw("UPDATE due SET raw=x'${hex(other.second.raw)}'")
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(0, bob.count("due"))
        assertEquals(0, bob.count("receipt"))
        assertEquals(2, bob.count("envelope"))
    }

    @Test fun cancellingWhileTheClockIsBehindStillStopsTheEnvelope() {
        alice.node.send(toBob, "stop", 3)
        meet(alice, carol)
        alice.shift = -200 * HOUR_MILLIS
        assertTrue(alice.node.cancel(only(alice, toBob).id))
        assertEquals(0, alice.count("envelope"))
        assertEquals(0, alice.count("message", "secret IS NOT NULL"))
        assertArrayEquals(FILE_MAGIC, exported(alice))
        alice.shift = 0
        meet(alice, carol)
        assertEquals(0, carol.count("envelope"))
        meet(alice, bob)
        assertTrue(bob.texts(toAlice).isEmpty())
    }

    @Test fun deletingHistoryBeforeTheExpirySweepCannotLeaveAnOwnEnvelope() {
        alice.node.send(toBob, "delete", 1)
        val id = only(alice, toBob).id
        alice.shift = 200 * HOUR_MILLIS
        assertTrue(alice.node.delete(id))
        alice.shift = 0
        meet(alice, bob)
        assertTrue(bob.texts(toAlice).isEmpty())
    }

    @Test fun removingAContactBeforeTheExpirySweepStopsAllOutgoingMessages() {
        alice.node.send(toBob, "remove", 1)
        alice.shift = 200 * HOUR_MILLIS
        alice.node.removeContact(toBob)
        assertEquals(0, alice.count("envelope"))
    }

    @Test fun aDamagedCancellationTokenCannotCloseAnUnrelatedEnvelope() {
        alice.node.send(toBob, "stop", 3)
        alice.db.raw("UPDATE message SET secret=zeroblob(16)")
        assertTrue(alice.node.cancel(only(alice, toBob).id))
        assertEquals(0, alice.count("receipt"))
        assertEquals(0, alice.count("envelope"))
    }

    @Test fun deliveredMessagesReleaseTheirLocalToken() {
        alice.node.send(toBob, "arrived", 3)
        meet(alice, bob)
        time.advance(61 * minute)
        bob.node.maintain()
        meet(bob, alice)
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)
        assertEquals(0, alice.count("message", "secret IS NOT NULL"))
    }

    @Test fun aDamagedCancellationReferenceCannotEraseAnEnvelopeWeCarryForOthers() {
        alice.node.send(toBob, "stop", 3)
        val carried = load(alice, 1, 21).single().first
        alice.db.raw("UPDATE message SET envelope=x'${hex(carried.id.bytes)}'")
        alice.node.cancel(only(alice, toBob).id)
        assertEquals(1, alice.count("envelope", "own = 0"))
        assertEquals(0, alice.count("receipt"))
    }

    @Test fun anIgnoredMessageInsertRollsBackItsEnvelope() {
        alice.db.raw("CREATE TRIGGER skip BEFORE INSERT ON message BEGIN SELECT RAISE(IGNORE); END")
        assertEquals(SendResult.SAVE_FAILED, alice.node.send(toBob, "not saved", 3))
        assertEquals(0, alice.count("envelope"))
    }

    @Test fun failedKeyRotationDoesNotFillTheVaultWithUntrackedKeys() {
        val initial = bob.vault.secrets.keys.toSet()
        time.advance(Limits.NEW_KEY_HOURS * HOUR_MILLIS)
        bob.db.failing = { it == Sql.KEY_INSERT }
        repeat(3) {
            assertEquals(time.wall + minute, bob.node.maintain())
            time.advance(minute)
        }
        assertEquals(initial, bob.vault.secrets.keys)
        bob.db.failing = { false }
        bob.node.maintain()
        assertEquals(2, bob.count("receive_key"))
        assertEquals(2, bob.vault.secrets.size)
    }

    @Test fun anInvalidStoredReceiveKeyCannotPreventDeliveryToTheVerifiedKey() {
        for (invalid in listOf("x'01'", "zeroblob(32)")) {
            alice.db.raw("UPDATE contact SET receive_key=$invalid, receive_last=${HOUR + 1}")
            assertEquals(SendResult.SAVED, alice.node.send(toBob, "hello", 3))
        }
        meet(alice, bob)
        assertEquals(listOf("hello", "hello"), bob.texts(toAlice))
    }

    @Test fun noDrawMeansNoScanOfAllHeldEnvelopes() {
        val log = ArrayList<String>().also { alice.db.seen = it }
        val link = alice.node.open(true, "peer", LinkKind.BLUETOOTH) as Link
        try {
            assertTrue(link.choose(emptyList(), 64).isEmpty())
            assertTrue(link.choose(listOf(Id(ByteArray(16))), 0).isEmpty())
            assertFalse(Sql.HELD_IDS in log)
        } finally { link.end() }
    }

    @Test fun aFileReaderThatMakesNoProgressCannotBlockTheNode() {
        val input = object : java.io.InputStream() {
            var read = false
            override fun read(): Int = error("unexpected")
            override fun read(data: ByteArray, off: Int, len: Int): Int {
                check(!read) { "retried without progress" }
                read = true
                return 0
            }
        }
        assertTrue(alice.node.import(input).damaged)
    }

    @Test fun aMessageArrivesAndItsReceiptComesBackAfterTheDelay() {
        assertEquals(SendResult.SAVED, alice.node.send(toBob, " hello ", 3))
        assertEquals(MessageState.WAITING, only(alice, toBob).state)
        val first = meet(alice, bob)
        assertEquals(moved, first.outcomes)
        // The initiator closes the link; the responder waits for that.
        assertEquals("done" to null, first.closed)
        assertEquals(listOf("hello"), bob.texts(toAlice))
        assertEquals(MessageState.RECEIVED, only(bob, toAlice).state)
        assertTrue(Change.ARRIVED in bob.changes)
        assertEquals(1, bob.node.overview().unread)
        assertEquals(MessageState.TRAVELLING, only(alice, toBob).state)
        assertEquals(1, only(alice, toBob).takenBy)
        assertEquals(idle, meet(bob, alice).outcomes)

        // The receipt waits 10 to 60 minutes, and the wait survives a restart.
        val release = (bob.db.raw("SELECT release_at FROM due").single()[0] as Number).toLong()
        assertTrue(release - time.wall in 10 * minute..60 * minute)
        time.advance(9 * minute)
        bob.restart()
        val next = bob.node.maintain()
        assertEquals(0, bob.count("receipt"))
        assertTrue(next > time.wall && next <= release)
        time.advance(52 * minute)
        bob.node.maintain()
        assertEquals(listOf(1, 0, 0), listOf(bob.count("receipt"), bob.count("envelope"), bob.count("due")))
        assertEquals(1L, bob.node.counters()["receipts_released"])

        assertEquals(moved, meet(bob, alice).outcomes)
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)
        assertEquals(listOf(1, 0), listOf(alice.count("receipt"), alice.count("envelope")))
        assertEquals(1L, alice.node.counters()["receipts_learned"])
        assertEquals(idle, meet(alice, bob).outcomes)
        listOf(alice, bob).forEach { it.assertConsistent() }
    }

    @Test fun aStrangerCarriesWhatItCannotReadAndANodeWithoutIdentityOnlyCarries() {
        val ghost = stranger("ghost")
        assertNull(ghost.node.me)
        assertEquals(SendResult.NO_IDENTITY, ghost.node.send(ghost.knows(bob), "nobody", 3))
        assertTrue(ghost.vault.secrets.isEmpty())

        alice.node.send(toBob, "by two carriers", 3)
        meet(alice, carol)
        assertEquals(listOf(1, 0, 0), carol.node.overview().let { listOf(it.carried, it.heldBack, it.unread) })
        assertEquals(listOf(0, 1), alice.node.overview().let { listOf(it.carried, it.travelling) })
        meet(carol, ghost)
        assertEquals(1, ghost.node.overview().carried)
        assertEquals(moved, meet(ghost, bob).outcomes)
        assertEquals(listOf("by two carriers"), bob.texts(toAlice))

        time.advance(61 * minute)
        bob.node.maintain()
        meet(bob, ghost)
        meet(ghost, carol)
        assertEquals(listOf(0, 0), listOf(ghost.node.overview().carried, carol.node.overview().carried))
        meet(carol, alice)
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)
        assertTrue(carol.node.chats().isEmpty())
    }

    @Test fun aCancelledMessageIsDroppedByCarriersAndStaysCancelled() {
        alice.node.send(toBob, "stop", 3)
        meet(alice, carol)
        meet(alice, bob)
        val id = only(alice, toBob).id
        assertFalse(alice.node.delete(id))
        assertTrue(alice.node.cancel(id))
        assertFalse(alice.node.cancel(id))
        assertEquals(MessageState.CANCELLED, only(alice, toBob).state)
        assertEquals(listOf(0, 1), listOf(alice.count("envelope"), alice.count("receipt")))
        assertEquals(0, alice.node.overview().travelling)

        assertEquals(moved, meet(alice, carol).outcomes)
        assertEquals(listOf(0, 1), listOf(carol.count("envelope"), carol.count("receipt")))
        time.advance(61 * minute)
        bob.node.maintain()
        meet(bob, alice)
        assertEquals(MessageState.CANCELLED, only(alice, toBob).state)
        assertTrue(alice.node.delete(id))
        assertTrue(alice.texts(toBob).isEmpty())
    }

    @Test fun noReceiptLeavesWhenTheUserTurnedThemOffOrTheEnvelopeIsOver() {
        bob.node.receipts = false
        alice.node.send(toBob, "quiet", 3)
        meet(alice, bob)
        assertEquals(listOf("quiet"), bob.texts(toAlice))
        assertEquals(0, bob.count("due"))

        // Turning confirmations off discards them immediately, including across restart.
        bob.node.receipts = true
        alice.node.send(toBob, "loud", 3)
        alice.node.send(toBob, "short", 1)
        meet(alice, bob)
        assertEquals(2, bob.count("due"))
        bob.node.receipts = false
        assertEquals(0, bob.count("due"))
        bob.restart()
        assertFalse(bob.node.receipts)
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(listOf(0, 0, 3), listOf(bob.count("due"), bob.count("receipt"), bob.count("envelope")))

        // A receipt whose envelope is over is never published.
        bob.node.receipts = true
        alice.node.send(toBob, "one day", 1)
        meet(alice, bob)
        assertEquals(1, bob.count("due"))
        time.advance(31 * HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(listOf(0, 0), listOf(bob.count("due"), bob.count("receipt")))
        assertEquals(0L, bob.node.counters()["receipts_released"])
        assertEquals(MessageState.EXPIRED, alice.states(toBob)["one day"])
    }

    // Durability

    @Test fun whatWasStoredButNotOpenedIsOpenedLater() {
        for ((before, text) in listOf("later", "later still").withIndex()) {
            alice.node.send(toBob, text, 3)
            bob.db.failing = { it == Sql.DELIVERED_INSERT }
            assertEquals(listOf(1), meet(alice, bob).acks('R'))
            // Message, delivered id and due receipt are written together or not at all.
            assertEquals(listOf(before, before, before, before + 1),
                listOf(bob.count("message"), bob.count("delivered"), bob.count("due"), bob.count("envelope")))
            // While the write keeps failing the node does not ask to be called again at once, but a minute later.
            assertEquals(time.wall + minute, bob.node.maintain())
            assertEquals(before, bob.count("message"))
            bob.db.failing = { false }
            time.advance(minute)
            // It takes no restart, and one does no harm.
            if (before == 1) bob.restart()
            bob.node.maintain()
            assertEquals(before + 1, bob.count("message"))
        }
        assertEquals(listOf("later", "later still"), bob.texts(toAlice))
        assertEquals(listOf(2, 2), listOf(bob.count("delivered"), bob.count("due")))
        assertTrue(Change.ARRIVED in bob.changes)
    }

    @Test fun aMessageOpenedLateKeepsTheTimeAtWhichItCame() {
        alice.node.send(toBob, "first", 3)
        bob.db.failing = { it == Sql.DELIVERED_INSERT }
        meet(alice, bob)
        bob.db.failing = { false }
        val arrival = time.wall
        time.advance(minute)
        bob.node.send(toAlice, "second", 3)
        time.advance(minute)
        bob.node.maintain()
        assertEquals(listOf("first", "second"), bob.texts(toAlice))
        assertEquals(arrival, bob.node.messages(toAlice, 10).first().received)
    }

    // Clocks and keys that fail for a while

    @Test fun aClockThatJumpsAheadForAMomentDoesNotShowAMessageAgain() {
        alice.node.send(toBob, "once", 1)
        val file = exported(alice)
        assertEquals(1, bob.node.import(file.inputStream()).stored)
        assertTrue(bob.node.delete(only(bob, toAlice).id))
        bob.shift = 72 * HOUR_MILLIS
        bob.node.maintain()
        bob.shift = 0
        bob.node.maintain()
        bob.node.import(file.inputStream())
        assertTrue(bob.texts(toAlice).isEmpty())
        // When it is due at two moments an hour apart it goes for good.
        time.advance(60 * HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(1, bob.count("delivered"))
        time.advance(HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(0, bob.count("delivered"))
    }

    @Test fun aMessageThatExpiredWhileTheClockWasWrongStaysExpired() {
        alice.node.send(toBob, "short", 1)
        alice.shift = 32 * HOUR_MILLIS
        alice.node.maintain()
        alice.shift = 0
        alice.node.maintain()
        assertEquals(MessageState.EXPIRED, only(alice, toBob).state)
        assertEquals(listOf(0, 0, 0), listOf(alice.node.overview().travelling, alice.count("envelope"), alice.count("message", "secret IS NOT NULL")))
    }

    @Test fun aClockThatGoesBackShowsNothingFromTheFuture() {
        alice.node.send(toBob, "ahead", 3)
        bob.db.failing = { it == Sql.DELIVERED_INSERT }
        meet(alice, bob)
        bob.db.failing = { false }
        bob.shift = -200 * HOUR_MILLIS
        // Nothing is shown, and the node does not ask to be called again at once.
        assertTrue(bob.node.maintain() > time.wall + bob.shift + minute)
        assertTrue(bob.texts(toAlice).isEmpty())
        bob.shift = 0
        bob.node.maintain()
        assertEquals(listOf("ahead"), bob.texts(toAlice))
    }

    @Test fun aReceiveKeyThatIsGoneIsReplacedAndNotAnnounced() {
        bob.vault.secrets.clear()
        bob.restart()
        bob.node.send(toAlice, "question", 3)
        meet(bob, alice)
        alice.node.send(toBob, "answer", 3)
        meet(alice, bob)
        assertEquals(listOf("question", "answer"), bob.texts(toAlice))
        assertEquals(listOf(1, 2), listOf(bob.vault.secrets.size, bob.count("receive_key")))
    }

    @Test fun whatDoesNotOpenWhileTheVaultFailsWaitsForIt() {
        bob.node.send(toAlice, "question", 3)
        meet(bob, alice)
        alice.node.send(toBob, "answer", 3)
        load(alice, 3, 30)
        bob.vault.failing = true
        bob.restart()
        meet(alice, bob)
        // Nobody can say yet for whom these are.
        assertEquals(4, bob.count("envelope", "opened = ${Opening.NO_KEY}"))
        assertEquals(time.wall + minute, bob.node.maintain())
        assertEquals(listOf("question"), bob.texts(toAlice))
        bob.vault.failing = false
        time.advance(minute)
        bob.node.maintain()
        assertEquals(listOf("question", "answer"), bob.texts(toAlice))
        assertEquals(0, bob.count("envelope", "opened = ${Opening.NO_KEY}"))
        assertEquals("a key that comes back needs no other in its place", 1, bob.count("receive_key"))
    }

    @Test fun aVaultThatFailsDoesNotHoldBackReceipts() {
        alice.node.send(toBob, "question", 3)
        meet(alice, bob)
        assertEquals(1, bob.count("due"))
        bob.vault.failing = true
        time.advance(HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(1L, bob.node.counters()["receipts_released"])
        assertEquals(0, bob.count("due"))
    }

    @Test fun aFailedWriteAnswersZeroAndTheNodeStaysUsable() {
        alice.node.send(toBob, "disk", 3)
        carol.db.failing = { it == Sql.ENVELOPE_INSERT }
        val broken = meet(alice, carol)
        assertEquals(listOf(0), broken.acks('R'))
        assertEquals(0, carol.count("envelope"))
        assertEquals(0, only(alice, toBob).takenBy)
        carol.db.failing = { false }
        assertEquals(listOf(1), meet(alice, carol).acks('R'))
        assertEquals(1, only(alice, toBob).takenBy)

        // An own message and its envelope are written together or not at all.
        alice.db.failing = { it == Sql.MESSAGE_INSERT }
        assertEquals(SendResult.SAVE_FAILED, alice.node.send(toBob, "lost", 3))
        assertEquals(listOf(1, 1), listOf(alice.count("envelope"), alice.count("message")))
        alice.db.failing = { false }
        assertEquals(SendResult.SAVED, alice.node.send(toBob, "kept", 3))
        assertEquals(listOf(2, 2), listOf(alice.count("envelope"), alice.count("message")))
        listOf(alice, carol).forEach { it.assertConsistent() }
    }

    @Test fun aNewerOrDamagedDatabaseIsRefusedAndLeftAsItIs() {
        val file = File.createTempFile("dropnet-node", ".db")
        fun start() = JdbcDb(file.path).use { Node(it, null, MemoryVault(), { 0L }, { 0L }) }
        try {
            start()
            start()
            JdbcDb(file.path).use { it.raw("UPDATE meta SET value = ${Schema.VERSION + 1} WHERE name = 'schema'") }
            val newer = file.readBytes()
            assertTrue("later version" in failure<IllegalStateException> { start() }.message!!)
            assertArrayEquals(newer, file.readBytes())

            JdbcDb(file.path).use { it.raw("DELETE FROM meta WHERE name = 'schema'") }
            failure<IllegalStateException> { start() }

            val damaged = ByteArray(8_192) { (it * 7).toByte() }
            file.writeBytes(damaged)
            failure<IllegalStateException> { start() }
            assertArrayEquals(damaged, file.readBytes())
        } finally {
            file.delete()
        }
    }

    @Test fun sharedBytesCountEnvelopesAndPublishedReceiptsOnly() {
        history(201)
        assertEquals(0L, bob.node.overview().bytes)
        alice.node.send(toBob, "test", 3)
        meet(alice, bob)
        assertEquals(1, bob.count("due"))
        assertEquals(ENVELOPE_SIZES.first().toLong(), bob.node.overview().bytes)
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(1, bob.count("receipt"))
        assertEquals(RECEIPT_BYTES.toLong(), bob.node.overview().bytes)
        assertEquals(202, bob.count("message"))
    }

    @Test fun countersAndTheOverviewTellWhatHappenedAndSurviveARestart() {
        alice.node.send(toBob, "count me", 3)
        assertEquals(ENVELOPE_SIZES[0].toLong(), alice.node.overview().bytes)
        meet(alice, bob)
        val counters = bob.node.counters()
        assertEquals(Stats.NAMES.toSet(), counters.keys)
        assertEquals(listOf(1L, 1L, 1L), listOf(counters["encounters_done"], counters["envelopes_stored"], counters["messages_opened"]))
        assertEquals(1L, alice.node.counters()["envelopes_taken"])
        assertEquals(1, bob.node.overview().encounters)
        assertEquals(time.wall, bob.node.overview().lastEncounter)
        assertEquals(Limits.CARRIED, bob.node.overview().capacity)
        bob.restart()
        assertEquals(counters, bob.node.counters())
        assertEquals(time.wall, bob.node.overview().lastEncounter)
        time.advance(61 * minute)
        assertEquals(0, bob.node.overview().encounters)
        bob.node.markRead(toAlice, listOf(only(bob, toAlice).id))
        assertEquals(0, bob.node.overview().unread)
    }

    // Time

    @Test fun whatIsOverIsNeitherGivenNorKept() {
        alice.node.send(toBob, "short", 1)
        meet(alice, carol)
        time.advance(31 * HOUR_MILLIS)
        // Before any sweep: the envelope is still in the table, and stays there.
        assertEquals(idle, meet(carol, bob).outcomes)
        assertEquals(0, bob.count("envelope"))
        carol.node.maintain()
        alice.node.maintain()
        assertEquals(listOf(0, 0), listOf(carol.count("envelope"), alice.count("envelope")))
        assertEquals(1L, carol.node.counters()["envelopes_expired"])
        assertEquals(MessageState.EXPIRED, only(alice, toBob).state)
        assertEquals(0, alice.node.overview().travelling)
        assertTrue(alice.node.delete(only(alice, toBob).id))
    }

    @Test fun aClockThatJumpsNeitherBreaksTheNodeNorRevivesWhatIsOver() {
        alice.node.send(toBob, "one day", 1)
        meet(alice, carol)
        // Nine days ahead nothing is live for both: the encounter ends well and nothing is lost on either side.
        bob.shift = 9 * 24 * HOUR_MILLIS
        val far = meet(carol, bob)
        assertEquals("done", far.closed.first)
        assertEquals(listOf(1, 0), listOf(carol.count("envelope"), bob.count("envelope")))
        // The jump was a mistake: the clock comes back and the node works again.
        bob.shift = 0
        bob.node.maintain()
        meet(carol, bob)
        assertEquals(listOf("one day"), bob.texts(toAlice))

        // Turning the clock back does not give an expired message more time.
        time.advance(31 * HOUR_MILLIS)
        assertEquals(MessageState.EXPIRED, only(alice, toBob).state)
        alice.shift = -20 * HOUR_MILLIS
        assertEquals(MessageState.EXPIRED, only(alice, toBob).state)
        // The time of the next call is on the device's own clock, however far behind it is.
        assertTrue(alice.node.maintain() - (time.wall + alice.shift) in 0..HOUR_MILLIS)
        assertEquals(0, alice.count("envelope"))
    }

    @Test fun twoNeighboursWithAnotherHourMakeTheClockSuspect() {
        val ahead = listOf(stranger("x"), stranger("y")).onEach { it.shift = 3 * HOUR_MILLIS }
        meet(bob, carol)
        meet(ahead[0], carol)
        assertFalse(carol.node.overview().clockSuspect)
        meet(ahead[1], carol)
        assertTrue(carol.node.overview().clockSuspect)
        // Only the encounters of the last 24 hours count.
        time.advance(24 * HOUR_MILLIS)
        assertFalse(carol.node.overview().clockSuspect)
    }

    @Test fun neighboursWhoseEncounterDidNotEndWellDoNotMakeTheClockSuspect() {
        val ahead = listOf(stranger("x"), stranger("y"), stranger("z")).onEach { it.shift = 3 * HOUR_MILLIS }
        load(carol, 3, 60)
        for (peer in ahead) {
            // Both said their hour, then the link broke.
            var frames = 0
            val broken = meet(peer, carol) { _, frame -> frame.takeIf { frames++ < 3 } }
            assertNull(broken.closed.second)
            assertEquals(Session.Outcome.FAILED, broken.outcomes.second)
        }
        assertEquals(3L, carol.node.counters()["encounters_broken"])
        assertFalse(carol.node.overview().clockSuspect)
        assertEquals(0, carol.node.overview().encounters)
        assertNull(carol.node.overview().lastEncounter)
        ahead.take(2).forEach { meet(it, carol) }
        assertTrue(carol.node.overview().clockSuspect)
    }

    @Test fun aLinkThatSaysNothingOrLastsTooLongEndsAndGivesItsRoomBack() {
        val session = carol.node.open(false, "mute", LinkKind.BLUETOOTH)!!
        session.start()
        time.advance(7_000)
        session.tick()
        assertNull(session.closed)
        time.advance(2_000)
        session.tick()
        assertNotNull(session.closed)
        assertEquals(Session.Outcome.FAILED, session.end())
        assertEquals(Limits.TRIED_PER_NEIGHBOUR, carol.node.tries.left(time.elapsed, "mute"))
        assertEquals(1L, carol.node.counters()["encounters_broken"])

        // Seven seconds for every frame: too slow for Bluetooth (90 s in all), fine for a network link (300 s).
        load(carol, 8, 3)
        val slow = { _: Char, frame: ByteArray -> time.advance(7_000); frame }
        assertEquals("time over", meet(carol, stranger("slow"), LinkKind.BLUETOOTH, slow).closed.first)
        assertEquals("done", meet(carol, stranger("slow"), LinkKind.NETWORK, slow).closed.first)
    }

    // Limits

    private fun room(meeting: Meeting) = (Frame.decode(meeting.log.first { it.first == 'R' }.second) as Frame.Hello).room

    @Test fun threeLinksAtOnceOfWhichTwoStartedByNeighboursAndRoomPromisedToEach() {
        val node = carol.node
        fun room(session: Session): Int {
            session.start()
            return (Frame.decode(session.poll()!!) as Frame.Hello).room
        }
        // One place stays for a link started here, however many neighbours call.
        val incoming = List(2) { node.open(false, "n$it", LinkKind.BLUETOOTH)!! }
        assertNull(node.open(false, "n2", LinkKind.BLUETOOTH))
        val own = node.open(true, "n2", LinkKind.BLUETOOTH)!!
        assertNull(node.open(true, "n3", LinkKind.BLUETOOTH))
        assertEquals(Limits.TRIED_PER_NEIGHBOUR - Limits.ROOM, node.tries.left(time.elapsed, "n0"))
        incoming[0].end()
        val next = node.open(false, "n3", LinkKind.BLUETOOTH)!!
        assertNull(node.open(false, "n4", LinkKind.BLUETOOTH))
        (incoming.drop(1) + own + next).forEach { it.end() }
        assertEquals(Limits.TRIED_PER_NEIGHBOUR, node.tries.left(time.elapsed, "n0"))
        // Without neighbours all three may be started here.
        List(3) { node.open(true, "o$it", LinkKind.BLUETOOTH)!! }.forEach { it.end() }
        assertEquals(7L, node.counters()["encounters_broken"])

        // With 72 tries left, three links at once get 64, 8 and nothing.
        for ((via, count) in listOf("u0" to Limits.TRIED_PER_NEIGHBOUR, "u1" to Limits.TRIED_PER_WINDOW - Limits.TRIED_PER_NEIGHBOUR - 72)) repeat(count) {
            node.tries.reserve(via, 1)
            node.tries.use(time.elapsed, via)
        }
        val shared = List(3) { node.open(true, "m$it", LinkKind.BLUETOOTH)!! }
        assertEquals(listOf(64, 8, 0), shared.map(::room))
        shared.forEach { it.end() }
        assertEquals(64, carol.hello().room)
    }

    @Test fun limitsBelongToTheNodeAndReconnectingDoesNotResetThem() {
        val greedy = stranger("greedy")
        fun stored() = carol.node.counters().getValue("envelopes_stored")
        repeat(4) {
            load(greedy, 64, 10L + it)
            assertEquals(List(64) { 1 }, meet(greedy, carol).acks('R'))
        }
        // One neighbour has had its half of the tries of ten minutes: no room is announced to it, whatever it brings.
        load(greedy, 64, 20)
        val again = meet(greedy, carol)
        assertEquals(0 to emptyList<Int>(), room(again) to again.acks('R'))
        assertEquals(256L, stored())
        // Another one finds room. The common part of what is stored in ten minutes is used up: it stores its share.
        val modest = stranger("modest")
        load(modest, 20, 21)
        val shared = meet(modest, carol)
        assertEquals(64 to Limits.NEIGHBOUR_SHARE, room(shared) to shared.acks('R').count { it == 1 })
        assertEquals(264L, stored())

        // Every envelope tried counts, stored or not, until there is no room to announce to anybody.
        val pushy = stranger("pushy")
        load(pushy, 300, 22)
        var rounds = 0
        while (room(meet(pushy, carol)) > 0 && rounds++ < 300) Unit
        val tried = carol.node.counters().let { it.getValue("envelopes_stored") + it.getValue("envelopes_refused") }
        assertTrue("tried $tried", tried in Limits.TRIED_PER_WINDOW - 3..Limits.TRIED_PER_WINDOW)
        assertEquals(0L, carol.node.counters()["envelopes_known"])
        assertEquals(0, carol.hello().room)
        assertTrue(meet(modest, carol).acks('R').isEmpty())
        // The clock of the day does not count for the window, only time that really passed.
        carol.shift = 3 * HOUR_MILLIS
        assertEquals(0, carol.hello().room)
        time.advance(Limits.WINDOW_MILLIS)
        assertEquals(64, carol.hello().room)
        carol.assertConsistent()
    }

    @Test fun anEnvelopeAlreadyKnownIsNotATry() {
        val giver = stranger("giver")
        val taker = stranger("taker")
        val made = load(giver, 30, 23)
        // The same envelopes arrive from a file after the taker said which ones it misses, before the first one comes.
        var given = false
        val meeting = meet(giver, taker) { _, frame ->
            if (frame[0].toInt() == 6 && !given) {
                given = true
                load(taker, 30, 23)
            }
            frame
        }
        assertEquals(List(30) { KNOWN }, meeting.acks('R'))
        assertEquals(made.size.toLong(), taker.node.counters()["envelopes_known"])
        assertEquals(Limits.TRIED_PER_NEIGHBOUR, taker.node.tries.left(time.elapsed, "giver"))
        // One that is new counts.
        load(giver, 5, 24)
        assertEquals(List(5) { STORED }, meet(giver, taker).acks('R'))
        assertEquals(Limits.TRIED_PER_NEIGHBOUR - 5, taker.node.tries.left(time.elapsed, "giver"))
    }

    @Test fun anEnvelopeRefusedForLackOfRoomIsStillTriedOnceAndShownOnce() {
        val greedy = stranger("greedy")
        repeat(3) {
            load(greedy, 64, 30L + it)
            meet(greedy, bob)
        }
        meet(stranger("other").also { load(it, 64, 33) }, bob)
        alice.node.send(toBob, "no room", 3)
        meet(alice, greedy)
        assertEquals(listOf(0), meet(greedy, bob).acks('R').distinct())
        assertEquals(256, bob.count("envelope"))
        assertEquals(listOf("no room"), bob.texts(toAlice))
        assertEquals(listOf(1, 1), listOf(bob.count("delivered"), bob.count("due")))

        // Later there is room: the envelope is stored like any other and the message is not shown again, even deleted.
        assertTrue(bob.node.delete(only(bob, toAlice).id))
        time.advance(11 * minute)
        assertTrue(1 in meet(greedy, bob).acks('R'))
        // Its message was taken before: now it is carried like one for somebody else.
        assertEquals(1, bob.count("envelope", "opened = ${Opening.NOT_FOR_US} AND id = x'${hex(alice.db.raw("SELECT id FROM envelope WHERE own = 1")[0][0] as ByteArray)}'"))
        assertEquals(1, bob.count("due"))
        assertTrue(bob.texts(toAlice).isEmpty())
        bob.assertConsistent()
    }

    @Test fun aFullStoreMakesRoomByTheRuleAndNeverDropsOwnMessages() {
        repeat(3) { alice.node.send(toBob, "mine $it", 7) }
        // One giver fills the store; what it gave has not been here for two hours, so its next ones are refused.
        val filled = alice.node.import(file(fresh(Limits.CARRIED + 2, 1).map { it.first.raw }))
        assertEquals(listOf(Limits.CARRIED - 3, 5), listOf(filled.stored, filled.refused))
        assertEquals(Limits.CARRIED - 3, alice.node.overview().carried)
        // Another neighbour takes places from the one that occupies most; the ids of what went stay known.
        val other = stranger("other")
        val given = load(other, 10, 3)
        assertEquals(List(10) { 1 }, meet(other, alice).acks('R'))
        assertEquals(10L, alice.node.counters()["envelopes_evicted"])
        assertEquals(listOf(Limits.CARRIED - 3, 3, 10), listOf(alice.node.overview().carried, alice.count("envelope", "own = 1"),
            alice.count("envelope", "held = 0")))
        assertTrue(given.all { alice.node.hold.envelope(it.first.id) != null })
        // A failed send must not count an eviction that rolled back.
        alice.db.failing = { it == Sql.MESSAGE_INSERT }
        assertEquals(SendResult.SAVE_FAILED, alice.node.send(toBob, "rollback", 3))
        alice.db.failing = { false }
        assertEquals(10, alice.count("envelope", "held = 0"))
        assertEquals(10L, alice.node.counters()["envelopes_evicted"])
        // An own message always finds a place.
        assertEquals(SendResult.SAVED, alice.node.send(toBob, "one more", 3))
        assertEquals(listOf(Limits.CARRIED - 4, 4), listOf(alice.node.overview().carried, alice.count("envelope", "own = 1 AND held = 1")))
        alice.assertConsistent()
    }

    @Test fun receiptsHaveTheirOwnLimitAndThoseForCarriedEnvelopesComeFirst() {
        val many = fresh(Limits.RECEIPTS, 51)
        assertEquals(Limits.RECEIPTS, carol.node.import(file(many.map { it.second.raw })).stored)
        val (envelope, receipt) = fresh(1, 52).single()
        carol.node.import(file(listOf(envelope.raw)))
        assertEquals(1, carol.node.import(file(listOf(receipt.raw))).stored)
        assertEquals(listOf(Limits.RECEIPTS, 1, 0), listOf(carol.count("receipt"), carol.count("envelope", "held = 0"),
            carol.count("envelope", "held = 1")))
        assertEquals(1, carol.node.import(file(listOf(fresh(1, 53).single().second.raw))).refused)
        carol.assertConsistent()

        // More receipts than one encounter gives: 256 at a time.
        val giver = stranger("giver")
        giver.node.import(file(many.take(600).map { it.second.raw }))
        val taker = stranger("taker")
        assertEquals(moved, meet(giver, taker).outcomes)
        assertEquals(256, taker.count("receipt"))
        repeat(2) { meet(taker, giver) }
        assertEquals(idle, meet(giver, taker).outcomes)
        assertEquals(600, taker.count("receipt"))
        assertEquals(600L, taker.node.counters()["receipts_learned"])
    }

    @Test fun envelopesWrittenHereAreOfferedLikeTheOthers() {
        // Two carriers of the same envelopes; for one of them some were written here. The same chance gives the same offers.
        val made = fresh(300, 21)
        val (plain, writer) = listOf("plain", "writer").map { name ->
            stranger(name).also { assertEquals(300, it.node.import(file(made.map { pair -> pair.first.raw })).stored) }
        }
        writer.db.raw("UPDATE envelope SET own = 1, via = '' WHERE id IN (SELECT id FROM envelope ORDER BY id LIMIT 30)")
        val rounds = List(4) { round ->
            val (one, other) = listOf(plain, writer).map { peer ->
                val taker = stranger("taker$round")
                peer.node.random = Random(round.toLong())
                taker.node.random = Random(100L + round)
                meet(peer, taker).log.filter { it.second[0].toInt() == 6 }
                    .map { hex(Envelope(it.second.copyOfRange(1, it.second.size)).id.bytes) }
            }
            assertEquals(one, other)
            assertEquals(Limits.ROOM, one.size)
            assertNotEquals(one.sorted(), one)
            one
        }
        assertEquals(4, rounds.toSet().size)
        val own = writer.db.raw("SELECT id FROM envelope WHERE own = 1").map { hex(it[0] as ByteArray) }
        assertTrue(rounds.any { it.any(own::contains) })
    }

    @Test fun idsOnlyRememberedTakeNoPlaceInAnEncounter() {
        load(alice, 128, 31)
        alice.db.raw("UPDATE envelope SET raw = NULL, held = 0 WHERE id IN (SELECT id FROM envelope ORDER BY id LIMIT 64)")
        assertEquals(Limits.ROOM, meet(alice, stranger("taker")).acks('R').size)
    }

    @Test fun anEnvelopeThatGoesWhileItWaitsToLeaveIsNotSentAndTheEncounterGoesOn() {
        val made = load(alice, 40, 25)
        var sent = 0
        val meeting = meet(alice, carol) { side, frame ->
            // After the first envelope left, the receipts of all of them arrive here.
            if (side == 'I' && frame[0].toInt() == 6 && sent++ == 0) alice.node.import(file(made.map { it.second.raw }))
            frame
        }
        assertEquals(1, sent)
        assertEquals("done" to null, meeting.closed)
        assertEquals(moved, meeting.outcomes)
        assertEquals(listOf(STORED), meeting.acks('R'))
        assertEquals(1L, alice.node.counters()["envelopes_taken"])
        assertEquals(0, alice.count("envelope", "held = 1"))
        listOf(alice, carol).forEach { it.assertConsistent() }
    }

    @Test fun newReceiptsHaveALimitInTenMinutesAndThoseBeyondAreIgnored() {
        val giver = stranger("giver")
        val taker = stranger("taker")
        giver.node.import(file(fresh(1_300, 54).map { it.second.raw }))
        repeat(6) { meet(giver, taker) }
        assertEquals(Limits.RECEIPTS_PER_WINDOW, taker.count("receipt"))
        assertEquals(Limits.RECEIPTS_PER_WINDOW.toLong(), taker.node.counters()["receipts_learned"])
        // Ignoring them is not an error of the neighbour.
        assertEquals("done", meet(giver, taker).closed.first)
        time.advance(Limits.WINDOW_MILLIS)
        meet(giver, taker)
        assertEquals(Limits.RECEIPTS_PER_WINDOW + 256, taker.count("receipt"))
        // A file is not a link: its receipts have the limit of files only.
        val other = stranger("other")
        assertEquals(1_300, other.node.import(exported(giver).inputStream()).stored)
        taker.assertConsistent()
    }

    // Privacy
    // Privacy

    @Test fun whatANodeLearnsByOpeningNeverShowsOnALink() {
        alice.node.send(toBob, "secret", 3)
        val letter = exported(alice)
        val others = dropFile(fresh(30, 5).map { it.first.raw })
        /** Everything [receiver] says and hears, as recipient or not: first with room, then with its window used up. */
        fun world(receiver: Peer): List<Any> {
            val seen = ArrayList<Any>()
            fun note(meeting: Meeting) {
                seen.add(meeting.log.map { "${it.first} ${hex(it.second)}" })
                seen.add(listOf(meeting.closed, meeting.outcomes, receiver.node.overview().carried, receiver.node.overview().bytes))
            }
            receiver.node.random = Random(11)
            val full = stranger("full").also { it.node.random = Random(12) }
            repeat(4) {
                load(full, 64, 60L + it)
                note(meet(full, receiver))
            }
            val giver = stranger("giver").also { it.node.random = Random(13) }
            giver.node.import(letter.inputStream())
            giver.node.import(others.inputStream())
            val third = stranger("third").also { it.node.random = Random(14) }
            note(meet(giver, receiver))
            note(meet(receiver, third))
            time.advance(11 * minute)
            for ((a, b) in listOf(giver to receiver, receiver to third, third to receiver, receiver to giver)) note(meet(a, b))
            time.advance(-11 * minute)
            return seen
        }
        val recipient = world(bob)
        val bystander = world(carol)
        assertEquals(listOf("secret"), bob.texts(toAlice))
        assertEquals(1, bob.count("due"))
        assertEquals(20, recipient.size)
        assertEquals(bystander, recipient)
    }

    // Contacts

    @Test fun aSenderNotVerifiedIsHeldBackUntilTheUserVerifies() {
        val dave = Peer("dave", time)
        dave.node.send(dave.knows(bob), "who?", 3)
        meet(dave, bob)
        assertEquals(listOf(1, 0), bob.node.overview().let { listOf(it.heldBack, it.unread) })
        val added = bob.node.addContact("dave", dave.code(), false)
        assertEquals(ContactState.PENDING, added.contact!!.state)
        bob.node.maintain()
        assertEquals(1, bob.node.overview().heldBack)
        assertEquals(SendResult.NOT_VERIFIED, bob.node.send(added.contact!!.id, "hello?", 3))

        assertFalse(bob.node.verify(added.contact!!.id, alice.node.me!!))
        assertTrue(bob.node.verify(added.contact!!.id, dave.node.me!!))
        bob.node.maintain()
        assertEquals(listOf("who?"), bob.texts(added.contact!!.id))
        assertEquals(listOf(0, 1), bob.node.overview().let { listOf(it.heldBack, it.unread) })
        assertEquals(1, bob.count("due"))
    }

    @Test fun returningToThePinRequiresTheShownCodeEvenAfterRestart() {
        alice.node.send(toBob, "before", 3)
        alice.node.addContact(bob.name, carol.code(), false)
        val restored = alice.node.addContact(bob.name, bob.code(), false)
        assertEquals(AddResult.KEY_CHANGED, restored.result)
        assertEquals(bob.node.me, restored.contact!!.shownKey)
        alice.restart()
        assertEquals(ContactState.KEY_CHANGED, alice.node.contacts().single().state)
        assertEquals(SendResult.NOT_VERIFIED, alice.node.send(toBob, "blocked", 3))
        assertFalse(alice.node.verify(toBob, carol.node.me!!))
        assertTrue(alice.node.verify(toBob, bob.node.me!!))
        assertEquals(true, only(alice, toBob).currentCode)
        assertEquals(SendResult.SAVED, alice.node.send(toBob, "after", 3))
    }

    @Test fun cancellingABlockedContactsQueueIsExplicitAtomicAndScoped() {
        alice.node.send(toBob, "travelling", 3)
        meet(alice, carol)
        alice.node.send(toBob, "waiting", 3)
        val other = alice.knows(carol)
        alice.node.send(other, "keep", 3)
        assertEquals(0, alice.node.cancelPending(toBob))
        alice.node.addContact(bob.name, testIdentity("replacement").public.contactCode(), false)
        alice.restart()
        fun counts() = alice.node.overview().let { it.waiting to it.travelling }
        assertEquals(2 to 1, counts())
        var writes = 0
        alice.db.failing = { it == Sql.MESSAGE_STATE && ++writes == 2 }
        failure<java.sql.SQLException> { alice.node.cancelPending(toBob) }
        alice.db.failing = { false }
        assertEquals(2 to 1, counts())
        assertEquals(2, alice.node.cancelPending(toBob))
        assertEquals(0, alice.node.cancelPending(toBob))
        assertEquals(1 to 0, counts())
        assertEquals(listOf("travelling", "waiting"), alice.texts(toBob))
        assertTrue(alice.node.messages(toBob, 2).all { it.state == MessageState.CANCELLED })
        assertEquals(2, alice.count("receipt"))
        bob.node.import(exported(alice).inputStream())
        assertTrue(bob.texts(toAlice).isEmpty())
        assertEquals(MessageState.WAITING, only(alice, other).state)
    }

    @Test fun aLateReceiptAfterReplacementIsForThePreviousCode() {
        alice.node.send(toBob, "before", 3)
        alice.node.addContact(bob.name, carol.code(), true)
        assertTrue(alice.node.verify(toBob, carol.node.me!!))
        alice.restart()
        bob.node.import(exported(alice).inputStream())
        assertEquals(listOf("before"), bob.texts(toAlice))
        time.advance(61 * minute)
        bob.node.maintain()
        alice.node.import(exported(bob).inputStream())
        val old = alice.node.chats().single().last
        assertEquals(MessageState.DELIVERED, old.state)
        assertEquals(false, old.currentCode)
        alice.node.send(toBob, "after", 3)
        alice.restart()
        assertEquals(listOf(false, true), alice.node.messages(toBob, 2).map { it.currentCode })
    }

    @Test fun schemaThreePreservesMessagesButDoesNotGuessTheirCode() {
        alice.node.send(toBob, "prior", 3)
        alice.node.close()
        restoreMessageTable(alice, 3)
        alice.db.failing = { it == Sql.META_SET }
        failure<java.sql.SQLException> { alice.restart(close = false) }
        alice.db.failing = { false }
        alice.restart(close = false)
        assertNull(only(alice, toBob).currentCode)
        meet(alice, bob)
        time.advance(61 * minute)
        bob.node.maintain()
        meet(bob, alice)
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)
        assertNull(only(alice, toBob).currentCode)
        assertEquals(listOf("prior"), bob.texts(toAlice))
        assertEquals(SendResult.SAVED, alice.node.send(toBob, "next", 3))
        assertEquals(listOf(null, true), alice.node.messages(toBob, 2).map { it.currentCode })
    }

    @Test fun aContactWhoseKeyChangedNeitherReceivesNorIsShownUntilVerified() {
        alice.node.send(toBob, "before", 3)
        meet(alice, bob)
        assertNotNull(bob.db.raw("SELECT receive_key FROM contact")[0][0])
        val other = Peer("other alice", time)
        assertEquals(AddResult.KEY_CHANGED, bob.node.addContact("alice", other.code(), true).result)
        assertEquals(SendResult.NOT_VERIFIED, bob.node.send(toAlice, "to whom?", 3))
        alice.node.send(toBob, "old key", 3)
        other.node.send(other.knows(bob), "new key", 3)
        meet(alice, bob)
        meet(other, bob)
        assertEquals(listOf("before"), bob.texts(toAlice))
        assertEquals(2, bob.node.overview().heldBack)

        assertTrue(bob.node.verify(toAlice, bob.node.contacts().single().shownKey))
        assertNull(bob.db.raw("SELECT receive_key FROM contact")[0][0])
        bob.node.maintain()
        assertEquals(listOf("before", "new key"), bob.texts(toAlice))
        assertEquals(1, bob.node.overview().heldBack)
        assertEquals(SendResult.SAVED, bob.node.send(toAlice, "to the new key", 3))
        meet(bob, alice)
        meet(bob, other)
        assertTrue(alice.texts(toBob).none { it == "to the new key" })
        assertEquals(listOf("to the new key"), other.texts(1).filter { it != "new key" })
    }

    @Test fun contactsFollowTheSharedRulesAndRemovingOneCancelsWhatIsOnItsWay() {
        val node = alice.node
        assertEquals(AddResult.INVALID_NAME, node.addContact(" ", "bad", true).result)
        assertEquals(AddResult.INVALID_CODE, node.addContact("x", "bad", true).result)
        assertEquals(AddResult.SELF, node.addContact("me", alice.code(), true).result)
        assertEquals(AddResult.DUPLICATE_KEY, node.addContact("bob again", bob.code(), true).result)
        // The same name in another spelling is the same contact, and the spelling saved stays.
        for (name in listOf("bob", " BOB ", "\uFF22ob")) {
            assertEquals(toBob, node.addContact(name, bob.code(), true).let { assertEquals(AddResult.UNCHANGED, it.result); it.contact!!.id })
        }
        assertEquals(listOf("bob"), node.contacts().map { it.name })
        val toCarol = alice.knows(carol, inPerson = false)
        assertEquals(listOf("bob", "carol"), node.contacts().map { it.name })
        for (name in listOf("bob", "Bob", "\uFF22OB")) assertEquals(AddResult.NAME_TAKEN, node.rename(toCarol, name))
        assertEquals(AddResult.INVALID_NAME, node.rename(toCarol, " "))
        assertEquals(listOf("bob", "carol"), node.contacts().map { it.name })
        // Only the spelling of its own name changes.
        assertEquals(AddResult.REPLACED, node.rename(toCarol, "CAROL"))
        assertEquals(AddResult.UNCHANGED, node.rename(99, "nobody"))
        assertEquals(AddResult.REPLACED, node.rename(toCarol, " Carol "))
        assertEquals("Carol", node.contacts().single { it.id == toCarol }.name)

        node.send(toBob, "on its way", 3)
        meet(alice, carol)
        node.removeContact(toBob)
        assertEquals(listOf("Carol"), node.contacts().map { it.name })
        assertEquals(listOf(0, 0, 1), listOf(alice.count("message"), alice.count("envelope"), alice.count("receipt")))
        assertTrue(node.chats().isEmpty())
        meet(alice, carol)
        assertEquals(0, carol.count("envelope"))
    }

    @Test fun onlyLocalCompositionTrimsUnusualWhitespace() {
        val raw = "\u00A0\u2003hello\u2009 "
        alice.node.send(toBob, raw, 3)
        meet(alice, bob)
        val wire = Sealing.seal(alice.identity!!, bob.identity!!.public, raw, time.wall,
            time.wall / HOUR_MILLIS + 72, ByteArray(16) { 1 })
        assertEquals(1, bob.node.import(file(listOf(wire.raw))).stored)
        assertEquals(listOf("hello", raw), bob.texts(toAlice))
    }

    @Test fun oneTextMakesIndependentMessagesAndFileTransfersDoNotReportStorage() {
        val toCarol = alice.knows(carol)
        val fromAlice = carol.knows(alice)
        alice.changes.clear()
        assertEquals(SendResult.SAVED, alice.node.send(listOf(toBob, toCarol), " same ", 3))
        assertEquals(listOf(Change.OFFER), alice.changes)
        assertEquals(2, alice.count("message"))
        assertEquals(2, alice.count("envelope"))
        assertEquals(2, alice.db.raw("SELECT DISTINCT secret FROM message").size)
        val data = exported(alice)
        for (peer in listOf(bob, carol)) peer.node.import(data.inputStream())
        assertEquals(listOf("same"), bob.texts(toAlice))
        assertEquals(listOf("same"), carol.texts(fromAlice))
        assertEquals(2 to 0, alice.node.overview().let { it.waiting to it.travelling })
        time.advance(61 * minute)
        bob.node.maintain()
        alice.node.import(exported(bob).inputStream())
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)
        assertEquals(MessageState.WAITING, only(alice, toCarol).state)
        assertTrue(alice.node.cancel(only(alice, toCarol).id))
        assertEquals(0 to 0, alice.node.overview().let { it.waiting to it.travelling })
    }

    @Test fun manyRecipientsAreAllOrNoneEvenOnALateWriteFailure() {
        val pending = alice.knows(carol, false)
        fun send(ids: List<Long>) = alice.node.send(ids, "test", 3)
        assertEquals(SendResult.NOT_VERIFIED, send(listOf(toBob, pending)))
        assertEquals(SendResult.NOT_VERIFIED, send(listOf(toBob, 99L)))
        assertEquals(SendResult.INVALID_RECIPIENTS, send(emptyList()))
        assertEquals(SendResult.INVALID_RECIPIENTS, send(listOf(toBob, toBob)))
        val ids = listOf(toBob) + (1..10).map {
            alice.node.addContact("recipient $it", testIdentity("recipient $it").public.contactCode(), true).contact!!.id
        }
        assertEquals(SendResult.INVALID_RECIPIENTS, send(ids))
        val ten = ids.take(10)
        var writes = 0
        alice.db.failing = { it == Sql.MESSAGE_INSERT && ++writes == 10 }
        assertEquals(SendResult.SAVE_FAILED, send(ten))
        alice.db.failing = { false }
        assertEquals(10, writes)
        assertEquals(0, alice.count("message"))
        assertTrue(alice.node.hold.inventory().isEmpty())
        assertEquals(SendResult.SAVED, send(ten))
        assertEquals(10, alice.node.overview().waiting)
        assertEquals(10, alice.node.chats().size)
    }

    @Test fun sendingFollowsItsRules() {
        val node = alice.node
        assertEquals(SendResult.EMPTY, node.send(toBob, "  \n", 3))
        assertEquals(SendResult.TOO_LONG, node.send(toBob, "x".repeat(MAX_TEXT_BYTES + 1), 3))
        assertEquals(SendResult.NOT_VERIFIED, node.send(99, "x", 3))
        assertEquals(SendResult.NOT_VERIFIED, node.send(alice.knows(carol, inPerson = false), "x", 3))
        failure<IllegalArgumentException> { node.send(toBob, "x", 2) }
        assertEquals(0, alice.count("envelope"))
        assertEquals(SendResult.SAVED, node.send(toBob, "é".repeat(MAX_TEXT_BYTES / 2), 7))
        repeat(Limits.ON_THE_WAY - 1) { assertEquals(SendResult.SAVED, node.send(toBob, "message $it", 1)) }
        assertEquals(SendResult.FULL, node.send(toBob, "too many", 1))
        val written = node.messages(toBob, 1_000)
        assertEquals(Limits.ON_THE_WAY, written.size)
        // Written in the same instant, they still have their order.
        assertTrue(written.zipWithNext().all { (a, b) -> a.created < b.created })
        assertEquals(ENVELOPE_SIZES[1], (alice.db.raw("SELECT max(length(raw)) FROM envelope")[0][0] as Number).toInt())
        assertTrue(node.cancel(written[5].id))
        val other = alice.knows(Peer("other", time))
        assertEquals(SendResult.FULL, node.send(listOf(toBob, other), "too many", 1))
        assertEquals(SendResult.SAVED, node.send(toBob, "one left", 1))
        // The expiry is spread: not all on the same hour.
        assertTrue(written.drop(1).map { it.expires }.distinct().size > 3)
        assertTrue(written.all { it.expires % HOUR_MILLIS == 0L })
        assertEquals(1, node.chats().single().let { it.last.text == "one left"; it.unread + 1 })
    }

    @Test fun archivedMessagesAreHistoryOnly() {
        val node = bob.node
        node.archive(toAlice, "old in", 1_000, 2_000, false)
        node.archive(toAlice, "old out", 3_000, 9_999, true)
        node.archive(99, "nobody", 1, 1, true)
        val list = node.messages(toAlice, 10)
        assertEquals(listOf("old in", "old out"), list.map { it.text })
        assertEquals(listOf(MessageState.RECEIVED, MessageState.EXPIRED), list.map { it.state })
        assertEquals(listOf(2_000L, 3_000L), list.map { it.received })
        assertEquals(listOf(2, 0, 0, 0), listOf(bob.count("message"), bob.count("envelope"), bob.count("due"), node.overview().unread))
        assertTrue(bob.changes.none { it == Change.ARRIVED })
        assertFalse(node.cancel(list[1].id))
        // What arrives now comes after the history, whatever its sender's clock said.
        alice.node.send(toBob, "new", 3)
        meet(alice, bob)
        assertEquals(listOf("old in", "old out", "new"), bob.texts(toAlice))
        assertTrue(node.delete(list[1].id))
        assertEquals(listOf("old in", "new"), bob.texts(toAlice))
    }

    // Receive keys

    @Test fun receiveKeysAreUsedStayOutOfTheDatabaseAndGoOnlyWhenTwiceDue() {
        alice.node.send(toBob, "first", 3)
        meet(alice, bob)
        bob.node.send(toAlice, "reply", 3)
        meet(bob, alice)
        assertEquals(listOf("reply"), alice.texts(toBob).filter { it != "first" })
        // The reply was sealed to the receive key that came with the first message, not to the permanent key.
        assertArrayEquals(alice.db.raw("SELECT public FROM receive_key")[0][0] as ByteArray,
            bob.db.raw("SELECT receive_key FROM contact")[0][0] as ByteArray)
        val reply = Envelope(bob.db.raw("SELECT raw FROM envelope WHERE own = 1")[0][0] as ByteArray)
        val permanent = Sealing.keyPair(alice.identity!!.export().copyOfRange(32, 64))
        assertEquals(Reject.NOT_MINE, failure<Rejected> { Sealing.open(reply, alice.identity.public, listOf(permanent)) { null } }.reason)

        for (peer in listOf(alice, bob)) {
            val dump = peer.db.raw("SELECT name FROM sqlite_master WHERE type = 'table'").joinToString { table ->
                peer.db.raw("SELECT * FROM ${table[0]}").joinToString { row -> row.joinToString { if (it is ByteArray) hex(it) else "$it" } }
            }
            val secrets = peer.vault.secrets.values + peer.identity!!.export().let { listOf(it.copyOf(32), it.copyOfRange(32, 64)) }
            assertEquals(3, secrets.size)
            assertTrue(secrets.none { hex(it) in dump })
        }

        // A new pair every week, four at most.
        repeat(3) {
            time.advance(Limits.NEW_KEY_HOURS * HOUR_MILLIS - 11 * minute)
            alice.node.maintain()
            assertEquals(1 + it, alice.vault.secrets.size)
            time.advance(11 * minute)
            alice.node.maintain()
            assertEquals(2 + it, alice.vault.secrets.size)
        }
        // The first is due after 335 + 192 hours; it goes when it has been due at two moments an hour apart.
        time.advance(23 * HOUR_MILLIS)
        alice.node.maintain()
        assertTrue(alice.vault.deleted.isEmpty())
        time.advance(HOUR_MILLIS)
        alice.node.maintain()
        assertTrue(alice.vault.deleted.isEmpty())
        time.advance(HOUR_MILLIS)
        alice.node.maintain()
        assertEquals(1, alice.vault.deleted.size)
        assertEquals(listOf(3, 3), listOf(alice.vault.secrets.size, alice.count("receive_key")))

        // A clock that is wrong for a moment deletes nothing, and the key made meanwhile is not the one announced.
        alice.shift = 400 * 24 * HOUR_MILLIS
        alice.node.maintain()
        alice.shift = 0
        repeat(3) {
            alice.node.maintain()
            time.advance(HOUR_MILLIS)
        }
        assertEquals(1, alice.vault.deleted.size)
        alice.node.send(toBob, "after the jump", 3)
        meet(alice, bob)
        assertEquals("after the jump", bob.texts(toAlice).last())
        val announced = bob.db.raw("SELECT receive_last FROM contact")[0][0] as Number
        assertTrue(announced.toLong() - time.wall / HOUR_MILLIS in 0..RECEIVE_KEY_HOURS)
    }

    // Files

    @Test fun filesCarryEnvelopesAndReceiptsLikeOneNeighbour() {
        alice.node.send(toBob, "by file", 3)
        load(alice, 5, 41)
        val out = ByteArrayOutputStream()
        assertEquals(6, alice.node.export(out))
        val first = bob.node.import(out.toByteArray().inputStream())
        assertEquals(listOf(6, 0, 0, false), listOf(first.stored, first.known, first.refused, first.damaged))
        assertEquals(listOf("by file"), bob.texts(toAlice))
        assertEquals(6, bob.node.import(out.toByteArray().inputStream()).known)

        time.advance(61 * minute)
        bob.node.maintain()
        val back = alice.node.import(exported(bob).inputStream())
        assertEquals(listOf(1, 5), listOf(back.stored, back.known))
        assertEquals(MessageState.DELIVERED, only(alice, toBob).state)

        // What is before a damaged end is kept; what is not live is refused; nothing is thrown.
        val cut = carol.node.import((dropFile(fresh(3, 42).map { it.first.raw }) + byteArrayOf(0, 9, 1)).inputStream())
        assertEquals(listOf(3, true), listOf(cut.stored, cut.damaged))
        val stale = items(Random(43), 2) { time.wall / HOUR_MILLIS }.map { it.first.raw } +
            items(Random(44), 2) { time.wall / HOUR_MILLIS + MAX_AHEAD_HOURS + 1 }.map { it.second.raw }
        assertEquals(4, carol.node.import(file(stale)).refused)
        assertTrue(carol.node.import("not a file".toByteArray().inputStream()).damaged)
        carol.assertConsistent()
    }

    @Test fun aFileIsReadSixteenItemsAtATimeAndTheNodeIsFreeBetweenTheSteps() {
        val made = fresh(40, 46)
        val log = ArrayList<String>().also { carol.db.seen = it }
        val steps = carol.node.importSteps(file(made.map { it.first.raw } + made.take(8).map { it.second.raw }))
        val totals = ArrayList<Int>()
        while (steps.hasNext()) {
            log.clear()
            val step = steps.next()
            assertFalse(step.damaged)
            assertTrue(log.count { it == Sql.ENVELOPE_INSERT } + log.count { it == Sql.RECEIPT_INSERT } <= Limits.FILE_STEP)
            totals += step.stored
            // Between two steps nothing of the database is held: the node meets, sends and is consistent.
            alice.node.send(toBob, "between ${totals.size}", 3)
            assertEquals("done", meet(alice, carol).closed.first)
            carol.assertConsistent()
        }
        // The last answer is the outcome: 40 envelopes, of which 8 gave way to their receipts.
        assertEquals(listOf(16, 32, 48), totals)
        assertEquals(listOf(32 + 3, 8), listOf(carol.count("envelope", "held = 1"), carol.count("receipt")))
        // A file that ends with a step has no step more, and its last answer is the outcome all the same.
        val even = bob.node.importSteps(file(made.take(32).map { it.first.raw })).asSequence().toList()
        assertEquals(listOf(16, 32), even.map { it.stored })
        // Whoever stops in the middle leaves what entered, and nothing broken.
        val other = stranger("other")
        assertEquals(16, other.node.importSteps(file(made.map { it.first.raw })).next().stored)
        assertEquals(16, other.count("envelope"))
        other.assertConsistent()
        val rest = other.node.import(file(made.map { it.first.raw }))
        assertEquals(listOf(24, 16, 0), listOf(rest.stored, rest.known, rest.refused))
        // A damaged end is told by the step that meets it.
        val cut = stranger("cut").node.importSteps((dropFile(made.take(20).map { it.first.raw }) + byteArrayOf(0, 9, 1)).inputStream())
        assertEquals(listOf(16 to false, 20 to true), cut.asSequence().map { it.stored to it.damaged }.toList())
    }

    @Test fun aFileGivesNoMoreNewItemsThanItsLimitAndOnlySoManyAreLookedAt() {
        val envelopes = fresh(2_000, 47).map { it.first.raw }
        val receipts = fresh(2_200, 48).map { it.second.raw }
        val known = envelopes.take(60) + receipts.take(40)
        assertEquals(100, carol.node.import(file(known)).stored)
        // 4,100 new items after 100 known ones: the known ones do not count, the four beyond the limit are left out.
        val long = carol.node.import(file(known + envelopes.drop(60) + receipts.drop(40)))
        assertEquals(listOf(Limits.FILE_ITEMS, 100, 4, false), listOf(long.stored, long.known, long.refused, long.damaged))
        assertEquals(listOf(2_000, 2_196), listOf(carol.count("envelope"), carol.count("receipt")))
        carol.assertConsistent()

        // Of a longer file only the first 100,000 items are looked at, whatever they are.
        val other = ByteArray(3 * (Limits.FILE_SEEN - 1)) { if (it % 3 == 1) 1 else 0 }
        val (last, beyond) = fresh(2, 49).map { it.first.raw }
        val seen = bob.node.import((FILE_MAGIC + other + DropFile.item(last) + DropFile.item(beyond)).inputStream())
        assertEquals(listOf(1, 0, 0, false), listOf(seen.stored, seen.known, seen.refused, seen.damaged))
        assertEquals(1, bob.count("envelope", "id = x'${hex(Envelope(last).id.bytes)}'"))
    }

    @Test fun skippedKnownAndRefusedFileItemsAllCountTowardsInspection() {
        val known = load(bob, 1, 50).single().first
        val expired = items(Random(51), 1) { time.wall / HOUR_MILLIS }.single().first
        val (last, beyond) = fresh(2, 52).map { DropFile.item(it.first.raw) }
        val skipped = ByteArray(3 * (Limits.FILE_SEEN - 3)) { if (it % 3 == 1) 1 else 0 }
        val input = (FILE_MAGIC + skipped + DropFile.item(known.raw) + DropFile.item(expired.raw) + last + beyond).inputStream()
        val result = bob.node.import(input)
        assertEquals(listOf(1, 1, 1, false), listOf(result.stored, result.known, result.refused, result.damaged))
        assertEquals(beyond.size, input.available())
    }

    @Test fun aFileIsWrittenWithTheEnvelopesFirstInRandomOrderThenTheReceipts() {
        val made = load(alice, 30, 55)
        alice.node.import(file(fresh(20, 56).map { it.second.raw }))
        alice.node.send(toBob, "mine", 3)
        fun written(): List<Any> {
            val reader = DropFile.Reader(exported(alice).inputStream())
            assertTrue(reader.header())
            return generateSequence { reader.next() }.toList()
        }
        val first = written()
        assertEquals(List(31) { true } + List(20) { false }, first.map { it is Envelope })
        val orders = List(4) { written().filterIsInstance<Envelope>().map { it.id } }
        assertEquals(4, orders.toSet().size)
        assertTrue(orders.all { it.toSet() == orders[0].toSet() })
        // Neither the order of arrival nor the own message first.
        val stored = alice.db.raw("SELECT id FROM envelope ORDER BY rowid").map { Id(it[0] as ByteArray) }
        assertEquals(made.map { it.first.id }, stored.take(30))
        assertTrue(orders.none { it == stored })
        assertTrue(orders.any { it.first() != stored.last() })
    }

    // Damaged rows, deletion, statistics

    @Test fun aDamagedItemIsRemovedAndTheNodeGoesOn() {
        val made = load(carol, 6, 57)
        carol.node.import(file(fresh(3, 58).map { it.second.raw }))
        alice.node.send(toBob, "to open", 3)
        meet(alice, bob)
        fun id(index: Int) = hex(made[index].first.id.bytes)
        carol.db.raw("UPDATE envelope SET raw = x'd400' WHERE id = x'${id(0)}'")
        carol.db.raw("UPDATE envelope SET expires = expires + 1 WHERE id = x'${id(1)}'")
        carol.db.raw("UPDATE receipt SET raw = substr(raw, 1, 20) WHERE rowid = (SELECT min(rowid) FROM receipt)")
        carol.restart()
        val taker = stranger("taker")
        val meeting = meet(carol, taker)
        assertEquals("done", meeting.closed.first)
        assertEquals(listOf(4, 2), listOf(taker.count("envelope"), taker.count("receipt")))
        assertEquals(listOf(4, 2), listOf(carol.count("envelope"), carol.count("receipt")))
        assertEquals(4, carol.node.export(ByteArrayOutputStream()) - 2)
        carol.node.maintain()
        carol.assertConsistent()

        // A stored envelope found damaged when it is to be opened, and a receipt found damaged when it is due.
        bob.db.raw("UPDATE envelope SET opened = ${Opening.NOT_TRIED}, raw = x'00'")
        bob.db.raw("UPDATE due SET raw = x'00'")
        bob.restart()
        time.advance(61 * minute)
        bob.node.maintain()
        assertEquals(listOf(0, 0, 0), listOf(bob.count("envelope"), bob.count("due"), bob.count("receipt")))
        assertEquals(listOf("to open"), bob.texts(toAlice))
        bob.assertConsistent()
    }

    @Test fun whatThePersonDeletesIsOverwrittenAndLeavesTheJournal() {
        val file = File.createTempFile("dropnet-node", ".db")
        try {
            val log = ArrayList<String>()
            val db = JdbcDb(file.path).also { it.seen = log }
            db.raw("PRAGMA journal_mode = WAL")
            val peer = Peer("dana", time, db = db)
            assertEquals(Sql.SECURE_DELETE, log.first { !it.startsWith("SELECT") })
            assertEquals(1, (db.raw("PRAGMA secure_delete")[0][0] as Number).toInt())
            val contact = peer.knows(bob)
            val journal = File(file.path + "-wal")
            fun text(index: Int) = "erase me $index " + "x".repeat(700)
            fun traces(index: Int) = listOf(file, journal).filter { it.exists() && text(index) in String(it.readBytes(), Charsets.ISO_8859_1) }

            peer.node.send(contact, text(0), 3)
            val message = peer.node.messages(contact, 1).single().id
            assertTrue(peer.node.cancel(message))
            assertTrue(journal in traces(0))
            log.clear()
            assertTrue(peer.node.delete(message))
            assertEquals(Sql.CHECKPOINT, log.last())
            assertEquals(emptyList<File>(), traces(0))
            assertEquals(0L, journal.length())

            peer.node.send(contact, text(1), 3)
            peer.node.archive(contact, text(2), time.wall, time.wall, true)
            log.clear()
            peer.node.removeContact(contact)
            assertEquals(Sql.CHECKPOINT, log.last())
            assertEquals(emptyList<File>(), traces(1) + traces(2))
            assertEquals(0L, journal.length())
            db.close()
        } finally {
            listOf("", "-wal", "-shm").forEach { File(file.path + it).delete() }
        }
    }

    @Test fun linksThatComeAndGoWriteNothingAndTheStatisticsAreRightAfterClosing() {
        fun changes() = (carol.db.raw("SELECT total_changes()")[0][0] as Number).toLong()
        fun saved(name: String) = carol.db.raw("SELECT value FROM meta WHERE name = '$name'").firstOrNull()?.get(0)?.let { (it as Number).toLong() } ?: 0L
        carol.node.maintain()
        val before = carol.db.writes to changes()
        repeat(1_000) {
            val session = carol.node.open(it % 2 == 0, "passer$it", LinkKind.NETWORK)!!
            session.start()
            session.poll()
            session.end()
            time.advance(10)
        }
        assertEquals(before, carol.db.writes to changes())
        // What is shown includes what is not written yet.
        assertEquals(1_000L, carol.node.counters()["encounters_broken"])
        assertEquals(0L, saved("encounters_broken"))
        // Maintenance writes at most once a minute.
        time.advance(50_000)
        carol.node.maintain()
        assertEquals(1_000L, saved("encounters_broken"))
        carol.node.open(true, "one more", LinkKind.NETWORK)!!.end()
        time.advance(59_000)
        carol.node.maintain()
        assertEquals(1_000L, saved("encounters_broken"))
        time.advance(1_000)
        carol.node.maintain()
        assertEquals(1_001L, saved("encounters_broken"))

        // A change of content takes the statistics along, and so does closing.
        meet(bob, carol)
        assertEquals(listOf(0L, 1L), listOf(saved("encounters_done"), carol.node.counters()["encounters_done"]))
        assertEquals(0, carol.count("met"))
        load(carol, 1, 59)
        assertEquals(listOf(1L, 1L), listOf(saved("encounters_done"), carol.count("met").toLong()))
        assertEquals(time.wall, saved("last_encounter"))
        meet(bob, carol)
        val shown = carol.node.counters() to carol.node.overview()
        assertEquals(2 to 1, shown.second.encounters to carol.count("met"))
        carol.restart()
        assertEquals(shown.first, carol.node.counters())
        assertEquals(listOf(2, 2), listOf(carol.node.overview().encounters, carol.count("met")))
        assertEquals(shown.second.lastEncounter, carol.node.overview().lastEncounter)
        // Without closing, what was not written is lost and nothing else.
        meet(bob, carol)
        carol.restart(close = false)
        assertEquals(shown.first, carol.node.counters())
        carol.assertConsistent()
    }

    @Test fun theEncountersKeptInMemoryAndInTheDatabaseHaveALimit() {
        val stats = Stats(carol.db)
        repeat(Stats.MET_KEPT + 500) { stats.encounter(time.wall + it, "n$it", it % 2 == 0) }
        stats.mark = time.wall + 10_000
        assertEquals(Stats.MET_KEPT, stats.day(time.wall + 10_000).size)
        stats.flush()
        assertFalse(stats.dirty)
        assertEquals(Stats.MET_KEPT, carol.count("met"))
        repeat(700) { stats.encounter(time.wall + 5_000 + it, "m$it", false) }
        stats.flush()
        assertEquals(Stats.MET_KEPT, carol.count("met"))
        val again = Stats(carol.db).day(time.wall + 10_000)
        assertEquals(stats.day(time.wall + 10_000).map { it.via }, again.map { it.via })
        // After a day they are gone from both.
        stats.mark = time.wall + 10_000 + Stats.DAY_MILLIS
        assertTrue(stats.day(stats.mark!!).isEmpty())
        stats.flush()
        assertEquals(0, carol.count("met"))
    }

    @Test fun aConversationIsInTheOrderOfArrivalForWhatWasReceivedAndOfWritingForWhatWasSent() {
        alice.node.send(toBob, "written first", 3)
        time.advance(minute)
        alice.node.send(toBob, "written second", 3)
        val (first, second) = alice.db.raw("SELECT raw FROM envelope WHERE own = 1 ORDER BY rowid").map { it[0] as ByteArray }
        time.advance(minute)
        bob.node.import(file(listOf(second)))
        time.advance(minute)
        bob.node.send(toAlice, "sent between", 3)
        time.advance(minute)
        bob.node.import(file(listOf(first)))
        assertEquals(listOf("written second", "sent between", "written first"), bob.texts(toAlice))
        assertEquals(listOf("written first", "written second"), alice.texts(toBob))
        bob.restart()
        assertEquals(listOf("written second", "sent between", "written first"), bob.texts(toAlice))
        assertEquals("written first", bob.node.chats().single().last.text)
    }

    @Test fun aTextComesBackFromTheDatabaseAsItWentIn() {
        val text = "\uFEFFzero\u0000inside \uD83D\uDE00"
        assertEquals(SendResult.SAVED, alice.node.send(toBob, text, 3))
        meet(alice, bob)
        bob.node.archive(toAlice, text, time.wall, time.wall, false)
        for (peer in listOf(alice, bob)) {
            peer.restart()
            assertEquals(setOf("blob"), peer.db.raw("SELECT typeof(body) FROM message").map { it[0] }.toSet())
        }
        assertEquals(listOf(text), alice.texts(toBob))
        assertEquals(listOf(text, text), bob.texts(toAlice))
        assertEquals(text, bob.node.chats().single().last.text)
    }

    @Test fun aFullMemoryOfWhatWasDeliveredMakesAMessageWaitUntilThereIsRoom() {
        val sender = hex(alice.identity!!.public.contactId)
        fun fill(from: String, count: Int) = bob.db.raw("INSERT INTO delivered(sender, commitment, until) " +
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < $count) " +
            "SELECT x'$from', CAST(printf('%032d', i) AS BLOB), ${time.wall + 10 * minute} FROM n")
        fill(sender, Limits.DELIVERED_PER_CONTACT - 1)
        alice.node.send(toBob, "last place", 3)
        alice.node.send(toBob, "waits", 3)
        assertEquals(listOf(1, 1), meet(alice, bob).acks('R'))
        // One place was left for this contact: the second message waits in its envelope, without a receipt.
        assertEquals(1, bob.texts(toAlice).size)
        assertEquals(listOf(1, 1, 1), listOf(bob.count("envelope", "opened = ${Opening.WAITS}"), bob.count("due"), bob.node.overview().unread))
        bob.restart()
        bob.node.maintain()
        assertEquals(1, bob.texts(toAlice).size)
        // The first time that something is due it stays: the clock may be wrong.
        time.advance(HOUR_MILLIS)
        bob.node.maintain()
        assertEquals(1, bob.texts(toAlice).size)
        // Forgetting and trying again are one step: if the second part fails, the first has not happened either.
        time.advance(HOUR_MILLIS)
        bob.db.failing = { it == Sql.SET_STATE }
        bob.node.maintain()
        assertEquals(Limits.DELIVERED_PER_CONTACT, bob.count("delivered"))
        bob.db.failing = { false }
        // When the memory has room again it is shown, once.
        time.advance(minute)
        bob.node.maintain()
        assertEquals(setOf("last place", "waits"), bob.texts(toAlice).toSet())
        assertEquals(listOf(0, 2, 2), listOf(bob.count("envelope", "opened = ${Opening.WAITS}"), bob.count("due") + bob.count("receipt"),
            bob.count("delivered")))

        // The limit for all contacts together works the same way.
        val dana = Peer("dana", time)
        val toDana = dana.knows(alice)
        val fromDana = alice.knows(dana)
        dana.db.raw("INSERT INTO delivered(sender, commitment, until) " +
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ${Limits.DELIVERED}) " +
            "SELECT CAST(printf('%016d', i / 5000) AS BLOB), CAST(printf('%032d', i) AS BLOB), ${time.wall + 10 * minute} FROM n")
        alice.node.send(fromDana, "too many", 3)
        meet(alice, dana)
        assertTrue(dana.texts(toDana).isEmpty())
        assertEquals(1, dana.count("envelope", "opened = ${Opening.WAITS}"))
        repeat(2) {
            time.advance(HOUR_MILLIS)
            dana.node.maintain()
        }
        assertEquals(listOf("too many"), dana.texts(toDana))
    }

    // Hostile data

    private fun mutate(frame: ByteArray, random: Random): ByteArray? = when (random.nextInt(6)) {
        0 -> ByteArray(random.nextInt(1_100)).also(random::nextBytes)
        1 -> frame.copyOf().also { if (it.isNotEmpty()) it[random.nextInt(it.size)] = random.nextInt(256).toByte() }
        2 -> frame.copyOf(random.nextInt(frame.size + 1))
        3 -> frame + ByteArray(1 + random.nextInt(600)).also(random::nextBytes)
        4 -> byteArrayOf((1 + random.nextInt(9)).toByte()) + ByteArray(random.nextInt(1_100)).also(random::nextBytes)
        else -> null
    }

    @Test fun aHostileNeighbourNeverBreaksTheNode() {
        val random = Random(20_261_223)
        val giver = stranger("giver")
        alice.node.send(toBob, "after all that", 7)
        var last = emptyList<Pair<Envelope, Receipt>>()
        repeat(240) { round ->
            val made = load(giver, 4, 1_000L + round)
            if (round % 3 == 0) giver.node.import(file(last.map { it.second.raw }))
            last = made
            val (a, b) = if (round % 2 == 0) giver to bob else bob to giver
            val target = random.nextInt(14)
            var seen = 0
            meet(a, b) { _, frame -> if (seen++ == target || random.nextInt(40) == 0) mutate(frame, random) else frame }
            bob.assertConsistent()
            giver.assertConsistent()
            if (round % 10 == 0) listOf(bob, giver).forEach { it.node.maintain() }
            time.advance(11 * minute)
        }
        assertTrue(bob.count("envelope") > 100)

        // Frames that are only noise, from the first one.
        repeat(300) {
            val session = bob.node.open(random.nextBoolean(), "noise", LinkKind.BLUETOOTH)!!
            session.start()
            repeat(1 + random.nextInt(6)) {
                session.received(mutate(ByteArray(random.nextInt(64)), random) ?: ByteArray(0))
                session.poll()
                session.tick()
            }
            session.end()
        }
        // Files that are damaged anywhere.
        val good = exported(giver)
        repeat(200) {
            val bad = good.copyOf(9 + random.nextInt(20_000))
            repeat(3) { bad[random.nextInt(bad.size)] = random.nextInt(256).toByte() }
            bob.node.import(bad.inputStream())
        }
        bob.assertConsistent()
        assertEquals(moved, meet(alice, bob).outcomes)
        assertEquals(listOf("after all that"), bob.texts(toAlice))
    }

    @Test fun theStoreMayChangeWhileALinkIsOpen() {
        load(carol, 40, 31)
        alice.node.send(toBob, "going", 3)
        load(alice, 40, 32)
        var seen = 0
        meet(alice, carol) { _, frame ->
            if (++seen == 5) {
                alice.node.cancel(only(alice, toBob).id)
                load(carol, 10, 33)
                carol.node.maintain()
            }
            frame
        }
        listOf(alice, carol).forEach { it.assertConsistent() }
        meet(alice, carol)
        val id = alice.db.raw("SELECT id FROM receipt").single()[0] as ByteArray
        assertEquals(listOf(1, 0), listOf(carol.count("receipt", "id = x'${hex(id)}'"), carol.count("envelope", "id = x'${hex(id)}'")))
        assertEquals(90, carol.count("envelope"))
    }
}
