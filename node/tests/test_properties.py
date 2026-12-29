# SPDX-License-Identifier: GPL-3.0-or-later
"""Seeded streams. DROPNET_FUZZ repeats a longer prefix of each stream."""
import io
import os
import random
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path

from dropnet_node import frames as f, policy
from dropnet_node.encounter import Encounter, WINDOW
from dropnet_node.envelope import Envelope, LocalIdentity, PublicIdentity, Receipt
from dropnet_node.node import Node, _file_item
from memory import HOUR, MemoryNode, run
from test_encounter import items


class Properties(unittest.TestCase):
    rounds = max(1, int(os.environ.get('DROPNET_FUZZ', 1)))

    def setUp(self):
        self.rng = random.Random(0xD404)

    def mutate(self, raw):
        rng = self.rng
        i = rng.randrange(len(raw))
        return rng.choice((raw[:i], raw + rng.randbytes(rng.randrange(16)), rng.randbytes(rng.randrange(1026)),
                           raw[:i] + bytes([raw[i] ^ (1 << rng.randrange(8))]) + raw[i+1:]))

    def test_wire_and_contact_parsers(self):
        rng = self.rng
        env, receipt = items(rng, 1)[0]
        code = LocalIdentity(rng.randbytes(32), rng.randbytes(32)).public.code()
        corpus = [x.encode() for x in (f.Hello(bytes(8), HOUR, 1, 4, bytes(8)), f.Sketch((1, 2)), f.Diff(b'\0'),
                                       f.List(f.END, (1, 2)), f.Missing(f.END, b'\x80'), f.Data(env),
                                       f.Ack(env.id, f.KNOWN), f.Receipts((receipt,)), f.Done())]
        # Rejecting every input must fail even if all the mutations happen to be invalid.
        for raw in corpus:
            self.assertEqual(raw, f.decode(raw).encode())
        self.assertEqual(code, PublicIdentity.parse(code).code())
        for _ in range(500 * self.rounds):
            raw = self.mutate(rng.choice(corpus))
            try:
                frame = f.decode(raw)
            except ValueError:
                pass
            else:
                expected = raw[:2] + b'\0' + raw[3:26] if isinstance(frame, f.Hello) else raw
                self.assertEqual(expected, frame.encode())
            for kind, original in ((Envelope, env), (Receipt, receipt)):
                data = self.mutate(original.raw)
                try:
                    parsed = kind(data)
                except ValueError:
                    self.assertFalse(len(data) in (f.ENVELOPE_SIZES if kind is Envelope else (f.RECEIPT_BYTES,))
                                     and data[:1] == original.raw[:1])
                else:
                    self.assertEqual(data, parsed.raw)
                    self.assertEqual(16, len(parsed.id))
            candidate = self.mutate(code.encode()).decode('latin1')
            try:
                identity = PublicIdentity.parse(candidate)
            except ValueError:
                continue
            self.assertEqual(candidate.strip(' \t\r\n'), identity.code())

    def test_structured_plaintexts_after_decryption(self):
        from dropnet_node import envelope as e
        from dropnet_node._crypto import SUITE, X25519PublicKey

        rng = self.rng
        sender, recipient = (LocalIdentity(rng.randbytes(32), rng.randbytes(32)) for _ in range(2))
        for i in range(240 * self.rounds):
            case = i % 8
            text = 'x' * rng.randint(*(1, 200) if (i // 8) % 2 else (400, 780))
            ext = {4: rng.randbytes(rng.randrange(16)), 5: rng.randbytes(rng.randrange(16))}

            def encrypt(plain, key, info):
                # The sender changes the signed plaintext before sealing it. Every input
                # must reach the decoder, even those with invalid lengths or padding.
                data = bytearray(plain)
                end = 40 + data[39]
                if case == 1:
                    data[39] = 1  # truncated extension header
                elif case == 2:
                    data[41] = rng.randrange(data[39], 256)
                elif case == 3:
                    data[42 + data[41]] = data[40]  # duplicate tag
                elif case == 4:
                    data[end] = rng.randrange(4, 256)
                elif case == 5:
                    data[end + 2 + rng.randrange(len(text))] = rng.randrange(0x80, 0xc0)
                elif case == 6:
                    data[rng.randrange(end + 2 + len(text) + 64, len(data))] = rng.randrange(1, 256)
                elif case == 7:
                    data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
                return SUITE.encrypt(bytes(data), X25519PublicKey.from_public_bytes(key), info=info)

            env = e.seal(sender, recipient.public, text, HOUR * policy.HOUR, HOUR + 72,
                         rng.randbytes(16), ext=ext, encrypt=encrypt)
            try:
                message = e.open_envelope(env, recipient.public, [recipient.x_private], lambda _: sender.public)
            except e.Rejected as error:
                self.assertNotEqual(case, 0)
                if case < 7:
                    self.assertEqual(error.reason, 'PADDING' if case == 6 else 'MALFORMED')
                self.assertNotEqual(error.reason, 'NOT_MINE')
            else:
                self.assertEqual(case, 0)
                self.assertEqual((text, ext), (message.text, message.ext))

    def test_short_reads_match_complete_file_parser(self):
        rng = self.rng

        class Short(io.BytesIO):
            def read(self, n):
                return super().read(rng.randint(1, n))

        def parse(source):
            entries = []
            try:
                for item in source:
                    if item:
                        entries.append(item.raw)
            except ValueError:
                return entries, True
            return entries, False

        def stream(source):
            while True:
                try:
                    yield _file_item(source)
                except EOFError:
                    return

        for _ in range(120 * self.rounds):
            env, receipt = items(rng, 1)[0]
            tail = f.write_file((env, receipt))[8:]
            data = tail + b'\0\1x' + self.mutate(tail)
            self.assertEqual(parse(f.read_file(f.FILE_MAGIC + data)), parse(stream(Short(data))))

    def test_gatt_stream_with_wraparound_and_invalid_lengths(self):
        split, join = f.Splitter(), f.Joiner()
        for _ in range(300 * self.rounds):
            data = self.rng.randbytes(self.rng.randint(1, 1024))
            values = split.split(data, self.rng.randint(2, 512))
            for value in values[:-1]:
                self.assertIsNone(join.add(value))
            self.assertEqual(data, join.add(values[-1]))
        for data, size in ((b'', 20), (bytes(1025), 512), (b'x', 0), (b'x', 513)):
            with self.subTest(length=len(data), size=size), self.assertRaises(ValueError):
                split.split(data, size)

    def test_gatt_full_frame_cannot_have_a_continuation(self):
        for size in (2, 20, 512):
            values = f.Splitter().split(bytes(1024), size)
            join = f.Joiner()
            for v in values[:-1]:
                self.assertIsNone(join.add(v))
            last = values[-1]
            with self.assertRaises(ValueError):
                join.add(bytes([last[0] & 127]) + last[1:])

    def test_encounters_conserve_room_and_match_acks(self):
        rng = self.rng
        for _ in range(48 * self.rounds):
            left, right = (MemoryNode(rng.randrange(17), rng.randrange(12)) for _ in range(2))
            for env, receipt in items(rng, 30):
                for node in (left, right):
                    action = rng.randrange(5)
                    if action == 0:
                        node.close(receipt)
                    elif action <= 2:
                        node.add(env)
            a = Encounter(left, True, HOUR, nonce=rng.randbytes(8))
            b = Encounter(right, False, HOUR, nonce=rng.randbytes(8))
            trace = run(a, b, rng=rng)
            self.assertTrue(a.complete and b.complete)
            for name, sender, target in (('I', left, right), ('R', right, left)):
                pending, stored, count = set(), [], 0
                for origin, raw in trace:
                    frame = f.decode(raw)
                    if origin == name and isinstance(frame, f.Data):
                        count += 1
                        self.assertNotIn(frame.envelope.id, pending)
                        pending.add(frame.envelope.id)
                        self.assertLessEqual(len(pending), WINDOW)
                    if origin != name and isinstance(frame, f.Ack):
                        pending.remove(frame.id)
                        if frame.status == f.STORED:
                            stored.append(frame.id)
                self.assertFalse(pending)
                self.assertLessEqual(count, target.room_left)
                self.assertEqual(stored, sender.taken_ids)

    def test_reservations_and_sliding_quotas(self):
        rng = self.rng
        budget = policy.Budget(replace(policy.PHONE, room=8, peer_tries=12, tries=20, stored=6, share=2, ceiling=9))
        reserved, attempts, stored = Counter(), [], []
        now = 0
        for _ in range(1500 * self.rounds):
            now += rng.choice((0, 1, 30000, policy.WINDOW))
            peer = rng.randrange(5)
            if reserved[peer] and rng.randrange(3):
                if rng.randrange(2):
                    budget.consume(now, peer)
                    attempts.append((now, peer))
                    reserved[peer] -= 1
                else:
                    budget.release(peer, reserved.pop(peer))
            else:
                attempts = [(t, p) for t, p in attempts if now - t < policy.WINDOW]
                free = 20 - len(attempts) - sum(reserved.values())
                own = 12 - sum(p == peer for t, p in attempts) - reserved[peer]
                wanted = max(x for x in (0, 4, 8) if x <= min(free, own))
                self.assertEqual(wanted, budget.reserve(now, peer))
                reserved[peer] += wanted
            self.assertEqual(sum(reserved.values()), budget.reserved)
            self.assertEqual(reserved + Counter(p for t, p in attempts), budget.charged)
            stored = [(t, p) for t, p in stored if now - t < policy.WINDOW]
            allowed = len(stored) < 6 or (len(stored) < 9 and sum(p == peer for t, p in stored) < 2)
            self.assertEqual(allowed, budget.can_store(now, peer))
            if allowed:
                budget.record(now, peer)
                stored.append((now, peer))

    def test_store_victims_and_occupancy(self):
        rng = self.rng
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        limits = replace(policy.PHONE, envelopes=5, remembered=7, receipts=3)
        now = HOUR * policy.HOUR
        node = Node(Path(folder.name) / 'data', carrier=True, limits=limits, wall=lambda: now)
        self.addCleanup(node.close)
        store = node._store
        held = {}
        with store.transaction():
            for _ in range(300 * self.rounds):
                now += rng.choice((0, 1, 2 * policy.HOUR))
                if held and rng.randrange(4) == 0:
                    key = rng.choice(list(held))
                    self.assertEqual(f.STORED, store.learn(held.pop(key)[2]))
                else:
                    env, receipt = items(rng, 1)[0]
                    via = rng.choice((None, 'a', 'b', 'c'))
                    if len(held) == limits.envelopes:
                        groups = Counter(label for label, _, _ in held.values() if label is not None)
                        largest = max(groups.values(), default=0)
                        for key, (label, arrival, _) in held.items():
                            if label is None:
                                continue
                            if largest > groups[via] + 1:
                                eligible = groups[label] == largest
                            else:
                                eligible = groups[label] >= groups[via] and now - arrival >= 2 * policy.HOUR
                            if eligible:
                                del held[key]
                                break
                    room = len(held) < limits.envelopes
                    self.assertEqual(room, store.carry(env, via, now, 'own' if via is None else 'other'))
                    if room:
                        held[env.id] = via, now, receipt
                self.assertEqual(set(held), {row[0] for row in node._db.execute('SELECT id FROM envelope')})
                self.assertEqual(Counter(label for label, _, _ in held.values() if label is not None),
                                 dict(node._db.execute('SELECT label,n FROM occupancy')))
                self.assertLessEqual(store.scalar('SELECT count(*) FROM remembered'), limits.remembered)
                self.assertLessEqual(store.scalar('SELECT count(*) FROM receipt'), limits.receipts)
