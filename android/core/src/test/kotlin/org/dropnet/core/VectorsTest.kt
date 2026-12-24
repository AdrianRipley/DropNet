// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import org.bouncycastle.crypto.hpke.HPKE
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.File

/** The shared vectors of protocol/vectors, read where they are. */
class VectorsTest {
    private val people = sections("identities.txt").associate { it.name to LocalIdentity(unhex(it["ed_seed"]), unhex(it["x_private"])) }
    private val bob = people.getValue("bob")

    /** The sections of a file; fails if a case was added or removed without this test knowing. */
    private fun load(name: String): List<Section> = sections(name).also { assertEquals(name, CASES.getValue(name), it.size) }

    private fun contact(id: ByteArray) = people.filterKeys { it != "carol" }.values.map { it.public }.firstOrNull { it.contactId.contentEquals(id) }

    private fun open(envelope: String, name: String = "bob", vararg more: ByteArray): Opened {
        val me = people.getValue(name)
        val keys = (listOf(me.export().copyOfRange(32, 64)) + more).map(Sealing::keyPair)
        return Sealing.open(Envelope(unhex(envelope)), me.public, keys, ::contact)
    }

    private fun reason(block: () -> Unit): String = try { block(); "opened" } catch (e: Rejected) { e.reason.name }

    @Test fun noFileIsLeftOut() {
        val files = File(System.getProperty("dropnet.vectors")).list()!!.filter { it != "README.md" }.toSet()
        assertEquals(CASES.keys + ELSEWHERE.keys, files)
        for ((name, test) in ELSEWHERE) {
            val source = File("src/test/kotlin/org/dropnet/core/$test.kt").readText()
            assertTrue("$name in $test", "\"$name\"" in source)
        }
    }

    @Test fun officialHpkeVector() {
        val v = load("hpke.txt").single()
        val hpke = HPKE(HPKE.mode_base, HPKE.kem_X25519_SHA256, HPKE.kdf_HKDF_SHA256, HPKE.aead_CHACHA20_POLY1305)
        val sender = hpke.setupBaseS(hpke.deserializePublicKey(unhex(v["recipient_public"])), unhex(v["info"]),
            hpke.deriveKeyPair(unhex(v["ephemeral_ikm"])))
        assertEquals(v["enc"], hex(sender.encapsulation))
        assertEquals(v["ciphertext"], hex(sender.seal(unhex(v["aad"]), unhex(v["plaintext"]))))
        val receiver = hpke.setupBaseR(unhex(v["enc"]), Sealing.keyPair(unhex(v["recipient_private"])), unhex(v["info"]))
        assertEquals(v["plaintext"], hex(receiver.open(unhex(v["aad"]), unhex(v["ciphertext"]))))
        assertEquals(v["recipient_public"], hex(Sealing.publicOf(unhex(v["recipient_private"]))))
    }

    @Test fun identities() {
        for (v in load("identities.txt")) {
            val public = people.getValue(v.name).public
            assertEquals(listOf(v["ed_public"], v["x_public"], v["fingerprint"], v["contact_id"]),
                listOf(public.ed, public.x, public.fingerprint, public.contactId).map(::hex))
            assertEquals(v["code"] to v["safety_number"], public.contactCode() to public.safetyNumber())
            assertEquals(public, PublicIdentity.parse(v["code"]))
        }
    }

    @Test fun envelopes() {
        for (v in load("envelopes.txt")) {
            val envelope = Envelope(unhex(v["envelope"]))
            assertEquals(v.name, listOf(v["id"], v["body_hash"], v["expires"]),
                listOf(hex(envelope.id.bytes), hex(envelope.bodyHash), envelope.expires.toString()))
            val extra = v.find("receive_private")?.let(::unhex)
            val message = open(v["envelope"], "bob", *listOfNotNull(extra).toTypedArray())
            assertEquals(v.name, listOf("1", v["text"], v["token"], v["created"]),
                listOf(message.type.toString(), hex(message.text.toByteArray()), hex(message.token), message.created.toString()))
            val ext = v.pairs.filter { it.first.startsWith("ext_") }.map { it.first.substring(4).toInt() to unhex(it.second) }
            assertEquals(v.name, ext.map { it.first to hex(it.second) }, message.ext.map { it.key to hex(it.value) })
            val offered = message.receiveKey()
            if (v.find("receive_key_counts") == "1") {
                val value = message.ext.getValue(EXT_RECEIVE_KEY)
                assertEquals(v.name, value.number(32, 4) to hex(value.copyOf(32)), offered!!.first to hex(offered.second))
            } else assertNull(v.name, offered)
            assertArrayEquals(people.getValue(v["from"]).public.contactId, message.sender)
            val receipt = Receipt(unhex(v["receipt"]))
            assertEquals(v.name, envelope.id to envelope.expires, receipt.id to receipt.expires)
            assertEquals(v["receipt"], hex(envelope.receipt(unhex(v["secret"])).raw))
            assertEquals(v.name, v["token"] != "0".repeat(32), message.wantsReceipt)
            for (other in listOf("alice", "carol")) assertEquals(v.name, "NOT_MINE", reason { open(v["envelope"], other) })
            if (extra != null) assertEquals(v.name, "NOT_MINE", reason { open(v["envelope"]) })
            // The library lets the ephemeral key be chosen, so the same envelope must come out again.
            val again = Sealing.seal(people.getValue(v["from"]), people.getValue(v["to"]).public, message.text, message.created,
                envelope.expires, unhex(v["secret"]), message.wantsReceipt, ext, extra?.let(Sealing::publicOf), unhex(v["ephemeral_ikm"]))
            assertEquals(v.name, v["envelope"], hex(again.raw))
        }
    }

    @Test fun unsupportedEnvelopes() {
        for (v in load("unsupported_envelopes.txt")) {
            val message = open(v["envelope"])
            assertEquals(v.name, listOf(v["type"], v["token"], ""), listOf(message.type.toString(), hex(message.token), message.text))
            assertEquals(v["id"], hex(Envelope(unhex(v["envelope"])).id.bytes))
        }
    }

    @Test fun invalidEnvelopes() {
        val reasons = load("invalid_envelopes.txt").map { v ->
            // A carrier accepts it all the same.
            Envelope(unhex(v["envelope"]))
            v["reason"].also { assertEquals(v.name, it, reason { open(v["envelope"]) }) }
        }
        assertEquals(Reject.values().map { it.name }.toSet(), reasons.toSet())
    }

    @Test fun invalidCodes() {
        for (v in load("invalid_codes.txt")) {
            val text = String(unhex(v["code"]), Charsets.UTF_8)
            assertThrows(v.name, IllegalArgumentException::class.java) { PublicIdentity.parse(text) }
            val node = Peer("bob", Time()).node
            assertEquals(v.name, AddResult.INVALID_CODE, node.addContact("somebody", text, true).result)
        }
        val code = people.getValue("alice").public.contactCode()
        assertEquals(people.getValue("alice").public, PublicIdentity.parse(" \t$code\r\n"))
    }

    @Test fun keyVerdicts() {
        val checks = mapOf<String, (ByteArray) -> Boolean>("ed25519" to PublicIdentity::validEd25519, "x25519" to PublicIdentity::validX25519)
        val kinds = load("key_verdicts.txt").map { v ->
            val count = v["count"].toInt()
            assertEquals(400, count)
            val keys = List(count) { sha256(ascii("DropNet key test "), bytesOf(it.toLong(), 4)) }
            assertEquals(v.name, bits(unhex(v["valid"]), count).toList(), keys.map(checks.getValue(v.name)))
            v.name
        }
        assertEquals(checks.keys, kinds.toSet())
    }

    /** The stories run on a whole node, in order: what Bob sees and the key to which he would seal an answer. */
    @Test fun deliveries() {
        val alice = people.getValue("alice").public
        for (v in load("deliveries.txt")) {
            val time = Time(wall = v["hour"].toLong() * HOUR_MILLIS)
            val peer = Peer("bob", time, bob)
            val contact = peer.node.addContact("sender", alice.contactCode(), true).contact!!.id
            var before = 0
            var due = 0
            var steps = 0
            for ((field, value) in v.pairs) {
                when (field) {
                    "hour" -> {
                        time.advance(value.toLong() * HOUR_MILLIS - time.wall)
                        peer.node.maintain()
                    }
                    "envelope" -> {
                        before = peer.node.overview().unread
                        due = peer.count("due")
                        val result = peer.node.import(dropFile(listOf(unhex(value))).inputStream())
                        assertFalse(v.name, result.damaged)
                    }
                    "shown" -> {
                        assertEquals("${v.name} $steps", value.toInt(), peer.node.overview().unread - before)
                        if (value == "0") assertEquals("${v.name} $steps", due, peer.count("due"))
                        steps++
                    }
                    "key" -> {
                        val known = peer.db.contacts().single { it.contact.id == contact }
                        assertEquals("${v.name} $steps", value, hex(peer.node.sealKey(known, peer.node.clock.hour())))
                    }
                    else -> fail(field)
                }
            }
            assertTrue(v.name, steps > 0)
            peer.assertConsistent()
        }
    }

    @Test fun frames() {
        for (v in load("frames.txt")) assertEquals(v.name, v.find("same_as") ?: v["frame"], hex(Frame.decode(unhex(v["frame"])).encode()))
        for (v in load("invalid_frames.txt"))
            assertThrows(v.name, IllegalArgumentException::class.java) { Frame.decode(unhex(v["frame"])) }
    }

    @Test fun files() {
        for (v in load("files.txt")) {
            val items = ArrayList<Any>()
            val reader = DropFile.Reader(ByteArrayInputStream(unhex(v["file"])))
            val damaged = !reader.header() || try {
                while (true) items += (reader.next() ?: break).takeIf { it !== DropFile.OTHER } ?: continue
                false
            } catch (_: IllegalArgumentException) { true }
            val ids = items.joinToString(" ") { hex(((it as? Envelope)?.id ?: (it as Receipt).id).bytes) }
            assertEquals(v.name, v["items"] to v["damaged"], ids to if (damaged) "1" else "0")
            if (v.name == "envelopes and receipts")
                assertEquals(v["file"], hex(FILE_MAGIC + items.map { DropFile.item((it as? Envelope)?.raw ?: (it as Receipt).raw) }.reduce(ByteArray::plus)))
        }
    }

    /** Envelope number [n] of protocol/vectors/README.md with its receipt. */
    private fun pseudo(n: Int): Pair<Envelope, Receipt> {
        val number = bytesOf(n.toLong(), 4)
        val token = sha256(ascii("token"), number).copyOf(16)
        val body = (0 until 15).map { sha256(ascii("body"), number, bytesOf(it.toLong(), 4)) }.reduce(ByteArray::plus).copyOf(480)
        val expires = if (n < 10_000) HOUR + 72 else HOUR + n / 10_000
        return Envelope(byteArrayOf(ENVELOPE.toByte()) + commitOf(token) + bytesOf(expires, 4) + body).let { it to it.receipt(token) }
    }

    private fun replay(v: Section): Map<String, Encounter> {
        val engines = listOf("I" to "initiator", "R" to "responder").associate { (side, label) ->
            fun numbers(state: String) = v["${label}_$state"].split(" ").filter { it.isNotEmpty() }.map { pseudo(it.toInt()) }
            val node = MemoryCarrier(v["${label}_space"].toInt())
            numbers("carries").forEach { node.add(it.first) }
            numbers("receipts").forEach { node.close(it.second) }
            numbers("remembers").forEach { node.remember(it.first) }
            side to Encounter(node, side == "I", v["${label}_hour"].toLong(), v["${label}_room"].toInt(), unhex(v["${label}_nonce"]),
                Pace(listed = v["${label}_listed"].toInt())).also { it.start(0) }
        }
        for ((side, frame) in v.pairs) {
            val from = engines[side] ?: continue
            assertEquals(v.name, frame, from.poll(0)?.let(::hex))
            engines.getValue(if (side == "I") "R" else "I").receive(unhex(frame), 0)
        }
        return engines
    }

    @Test fun encounters() {
        for (v in load("encounters.txt")) {
            val engines = replay(v)
            assertEquals(v.name, "done", engines.getValue("I").closed)
            assertTrue(v.name, engines.getValue("R").complete)
            assertTrue(v.name, engines.values.none { it.ready })
        }
    }

    @Test fun invalidEncounters() {
        for (v in load("invalid_encounters.txt")) {
            val victim = replay(v).getValue(v["to"])
            assertNull(v.name, victim.closed)
            victim.receive(unhex(v["wrong"]), 0)
            assertTrue(v.name, victim.closed!!.startsWith("error"))
            assertTrue(v.name, victim.outbox.isEmpty())
        }
    }

    private companion object {
        /** Number of cases in each file read here. */
        val CASES = mapOf("hpke.txt" to 1, "identities.txt" to 3, "envelopes.txt" to 28, "unsupported_envelopes.txt" to 3,
            "invalid_envelopes.txt" to 41, "frames.txt" to 18, "invalid_frames.txt" to 32, "files.txt" to 11, "encounters.txt" to 16,
            "invalid_encounters.txt" to 17, "invalid_codes.txt" to 15, "key_verdicts.txt" to 2, "deliveries.txt" to 10)

        /** Files read by the tests of other classes. */
        val ELSEWHERE = mapOf("invalid_public_keys.txt" to "IdentityTest", "values.txt" to "GattFramesTest",
            "invalid_values.txt" to "GattFramesTest")
    }
}
