# SPDX-License-Identifier: GPL-3.0-or-later
import random
import unittest

from dropnet_node.encounter import Encounter, Limits
from dropnet_node.envelope import MAX_AHEAD_HOURS
from dropnet_node.frames import CUT, END, Data, Done, List, Missing, Receipts, decode

from memory import HOUR, MemoryNode, fake_envelope, run


def kinds(log, side=None):
    return [type(decode(f)).__name__ for s, f in log if side in (None, s)]


def items(rng, count, expires=lambda: HOUR + 72):
    out = []
    for _ in range(count):
        token = rng.randbytes(16)
        envelope = fake_envelope(rng, token, expires())
        out.append((envelope, envelope.receipt(token)))
    return out


def carrying(count, seed=0, **options):
    node = MemoryNode(**options)
    for envelope, _ in items(random.Random(seed), count):
        node.add(envelope)
    return node


def meet(a, b, seed=0, limits=Limits(), hours=(HOUR, HOUR)):
    rng = random.Random(seed)
    i = Encounter(a, True, hours[0], limits=limits, nonce=rng.randbytes(8))
    r = Encounter(b, False, hours[1], limits=limits, nonce=rng.randbytes(8))
    return i, r, run(i, r, rng=rng)


class EncounterTest(unittest.TestCase):
    def test_ack_cannot_claim_queued_data_before_poll(self):
        from dropnet_node.frames import Ack, STORED
        a = carrying(5)
        i = Encounter(a, True, HOUR, nonce=bytes(8))
        r = Encounter(MemoryNode(), False, HOUR, nonce=bytes([1]) * 8)
        i.start(0)
        r.start(0)
        for _ in range(20):
            if i.outbox and i.outbox[0][0] == 6:
                key = decode(i.outbox[0]).envelope.id
                i.receive(Ack(key, STORED).encode(), 0)
                self.assertEqual('error: ACK', i.closed)
                self.assertEqual([], a.taken_ids)
                return
            if i.ready:
                r.receive(i.poll(0), 0)
            if r.ready:
                i.receive(r.poll(0), 0)
        self.fail('no queued DATA')

    def test_transfer_releases_comparison_storage(self):
        i, r, _ = meet(carrying(20), carrying(30, 1))
        for engine in (i, r):
            self.assertTrue(engine.complete)
            for name in ('_inventory', '_entries', '_listed', '_to_list'):
                self.assertFalse(getattr(engine, name, None), name)

    def test_empty_and_equal_nodes_only_greet(self):
        shared = items(random.Random(1), 40)
        for content in ([], shared):
            a, b = MemoryNode(), MemoryNode()
            for envelope, _ in content:
                a.add(envelope)
                b.add(envelope)
            i, r, log = meet(a, b)
            self.assertEqual(['Done', 'Done', 'Hello', 'Hello'], sorted(kinds(log)))
            self.assertEqual('done', i.closed)
            self.assertTrue(r.complete)

    def test_random_inventories_converge(self):
        for seed in range(200):
            rng = random.Random(seed)
            a, b = MemoryNode(room=256), MemoryNode(room=256)
            hours = HOUR, HOUR + rng.choice((0, 0, 0, 1, -1, 30))
            common = range(max(hours) + 1, min(hours) + MAX_AHEAD_HOURS + 1)
            scale = rng.choice((1, 5, 40, 400))
            expires = (lambda: HOUR + 72) if seed % 2 else (lambda: rng.randrange(HOUR - 2, HOUR + 232))
            for envelope, receipt in items(rng, rng.randrange(scale + 1), expires):
                for node in (a, b):
                    state = rng.choice(('none', 'none', 'carried', 'carried', 'closed', 'remembered'))
                    if state == 'carried':
                        node.add(envelope)
                    elif state == 'closed':
                        node.close(receipt)
                    elif state == 'remembered':
                        node.remember(envelope)
            before = [n.inventory() for n in (a, b)]
            live = {k for n in before for k, (_, e) in n.items() if e in common}
            receipts = (set(a.receipts) | set(b.receipts)) & live
            carried = (set(a.envelopes) | set(b.envelopes)) & live - receipts
            i, r, log = meet(a, b, seed, hours=hours)
            self.assertEqual('done', i.closed, seed)
            self.assertTrue(r.complete, seed)
            self.assertFalse(i.ready or r.ready)
            for node, old in zip((a, b), before):
                self.assertEqual(receipts, set(node.receipts) & live, seed)
                self.assertTrue(carried <= set(node.inventory()), seed)
                self.assertFalse(receipts & set(node.envelopes), seed)
                self.assertEqual({k: v for k, v in old.items() if k not in live},
                                 {k: v for k, v in node.inventory().items() if k not in live}, seed)
            sent = [decode(f).envelope.id for _, f in log if f[0] == 6]
            self.assertEqual(len(sent), len(set(sent)), 'an envelope crossed the link twice')
            self.assertFalse(receipts & set(sent), 'an envelope with a known receipt was sent')

    def test_one_novelty_among_many_is_cheap(self):
        rng = random.Random(3)
        a, b = MemoryNode(), MemoryNode()
        for envelope, _ in items(rng, 2000):
            a.add(envelope)
            b.add(envelope)
        new = items(rng, 1)[0][0]
        b.add(new)
        _, _, log = meet(a, b)
        self.assertIn(new.id, a.envelopes)
        self.assertLess(sum(len(f) for _, f in log) - 502, 800)

    def test_a_cut_list_goes_on_at_the_next_encounters(self):
        for swapped in (False, True):
            rng = random.Random(9)
            a, b = MemoryNode(), MemoryNode()
            for node, count in ((a, 20), (b, 40)):
                for n, (envelope, receipt) in enumerate(items(rng, count)):
                    node.close(receipt) if n % 3 == 0 else node.add(envelope)
            everything = set(a.inventory()) | set(b.inventory())
            for encounter in range(40):
                i, r, log = meet(*((b, a) if swapped else (a, b)), encounter, Limits(listed=7))
                self.assertEqual('done', i.closed)
                lists = [decode(f) for _, f in log if f[0] == 4]
                self.assertTrue(all(len(x.tokens) <= 7 for x in lists))
                if encounter == 0:
                    self.assertEqual([CUT], [x.end for x in lists])
                    self.assertNotEqual(set(a.inventory()), set(b.inventory()))
            self.assertEqual((everything, everything), (set(a.inventory()), set(b.inventory())))
            self.assertEqual(set(a.receipts), set(b.receipts))

    def test_limits_of_room_refusals_and_receipts(self):
        a, b = carrying(30, 4, room=5), carrying(30, 5, space=0)
        for _, receipt in items(random.Random(6), 300):
            b.close(receipt)
        i, r, log = meet(a, b)
        self.assertEqual('done', i.closed)
        self.assertEqual(5, sum(f[0] == 6 for s, f in log if s == 'R'))
        self.assertEqual((5, True), (i.received, r.received < 64))
        self.assertTrue(4 <= r.received <= 7, r.received)
        self.assertEqual(256, sum(len(decode(f).receipts) for s, f in log if f[0] == 8))
        self.assertEqual(256, len(a.receipts))
        self.assertLess(max(n for n, (s, f) in enumerate(log) if s == 'R' and f[0] == 8),
                        min(n for n, (s, f) in enumerate(log) if s == 'R' and f[0] == 6))

    def test_an_exaggerated_room_counts_as_256(self):
        a, b = carrying(300), MemoryNode(room=65_535)
        meet(a, b)
        self.assertEqual(256, len(b.envelopes))

    def test_only_what_was_stored_counts_as_taken(self):
        a, b = carrying(6), MemoryNode(space=2)
        meet(a, b)
        self.assertEqual(set(b.envelopes), set(a.taken_ids))
        self.assertEqual(2, len(a.taken_ids))

    def test_only_refusals_in_a_row_stop_the_offers(self):
        a, b = carrying(20), MemoryNode()
        answers = iter([0, 0, 0, 1] * 5)
        b.admit = lambda envelope, via: next(answers)
        _, r, _ = meet(a, b)
        self.assertEqual((20, 5), (r.received, len(a.taken_ids)))

    def test_window_of_unanswered_envelopes(self):
        i, r = Encounter(carrying(20, 8), True, HOUR), Encounter(MemoryNode(), False, HOUR)
        i.start(0)
        r.start(0)
        while r.ready or not i.outbox or i.outbox[0][0] != 6:
            source, target = (r, i) if r.ready else (i, r)
            target.receive(source.poll(0), 0)
        self.assertEqual([6] * 4, [f[0] for f in i.outbox])
        r.receive(i.poll(0), 0)
        i.receive(r.poll(0), 0)
        self.assertEqual([6] * 4, [f[0] for f in i.outbox])

    def test_an_envelope_closed_meanwhile_is_not_sent(self):
        content = items(random.Random(10), 6)
        a, b = MemoryNode(), MemoryNode()
        for envelope, _ in content:
            a.add(envelope)
        admit = b.admit

        def closing_the_others(envelope, via):
            for other, receipt in content:
                if other.id != envelope.id:
                    a.close(receipt)
            return admit(envelope, via)
        b.admit = closing_the_others
        i, r, _ = meet(a, b)
        self.assertEqual(('done', 4), (i.closed, r.received))

    def test_answer_is_queued_before_the_envelope_is_opened(self):
        b = MemoryNode()
        r = Encounter(b, False, HOUR)
        answers = []
        b.consider = lambda envelope: answers.append(r.outbox[-1][0])
        run(Encounter(carrying(1, 5), True, HOUR), r)
        self.assertEqual([7], answers)

    def test_unexpected_frames_and_excesses_close_the_link(self):
        (envelope, receipt), (second, _) = items(random.Random(6), 2)

        def transferring(room=1):
            engine = Encounter(MemoryNode(room=room), False, HOUR)
            engine.start(0)
            engine.receive(Encounter(MemoryNode(), True, HOUR)._hello.encode(), 0)
            self.assertIsNone(engine.closed)
            return engine

        def refuses(engine, *frames):
            for n, frame in enumerate(frames):
                self.assertIsNone(engine.closed, n)
                engine.receive(frame if isinstance(frame, bytes) else frame.encode(), 0)
            self.assertTrue(engine.closed.startswith('error'), frames)
            self.assertIsNone(engine.poll(0))

        for frame in (Data(envelope), Done(), List(1, ())):
            engine = Encounter(MemoryNode(), False, HOUR)
            engine.start(0)
            refuses(engine, frame)
        refuses(transferring(), Data(envelope), Data(second))
        refuses(transferring(), Done(), Done())
        refuses(transferring(), Done(), Data(envelope))
        refuses(transferring(), Done(), Receipts((receipt,)))
        refuses(transferring(), Data(envelope), Encounter(MemoryNode(), True, HOUR)._hello)
        refuses(transferring(), *[Receipts((receipt,) * 19)] * 14)
        refuses(transferring(), b'\x07' + envelope.id + b'\x01')

    def comparing(self, count):
        """A lister that has sent its tokens and a checker that has received all but the last frame."""
        lister, checker = carrying(count, 11), carrying(count * 2 + 2, 12)
        i = Encounter(lister, True, HOUR, nonce=bytes(8))
        r = Encounter(checker, False, HOUR, nonce=b'1' * 8)
        i.start(0)
        r.start(0)
        while True:
            source, target = (i, r) if i.ready else (r, i)
            frame = source.poll(0)
            if frame[0] == 4 and frame[1] != 0:
                return i, r
            target.receive(frame, 0)

    def test_lists_and_bitmaps_are_checked_as_a_whole(self):
        _, checker = self.comparing(300)
        checker.receive(List(1, (1,)).encode(), 0)
        self.assertTrue(checker.closed.startswith('error'), 'not increasing over two frames')
        _, checker = self.comparing(300)
        checker.receive(List(1, ()).encode(), 0)
        self.assertTrue(checker.closed.startswith('error'), 'empty last frame')
        for bitmap in (b'', bytes(37), bytes(39), bytes(37) + b'\x01'):
            lister, _ = self.comparing(300)
            lister.receive(Missing(1, bitmap).encode(), 0)
            self.assertTrue(lister.closed.startswith('error'), len(bitmap))
        lister, _ = self.comparing(300)
        lister.receive(Missing(1, bytes(38)).encode(), 0)
        self.assertIsNone(lister.closed)
        lister, _ = self.comparing(1022 * 8)
        lister.receive(Missing(0, bytes(1022)).encode(), 0)
        self.assertTrue(lister.closed.startswith('error'), 'continuation cannot fit')
        lister, _ = self.comparing(1022 * 8 + 1)
        lister.receive(Missing(0, bytes(1022)).encode(), 0)
        self.assertIsNone(lister.closed)
        lister.receive(Missing(1, b'').encode(), 0)
        self.assertTrue(lister.closed.startswith('error'), 'empty last frame')

    def test_a_slow_link_gets_a_shorter_list(self):
        a, b = carrying(1500, 21), carrying(1600, 22)
        everything = len(a.envelopes) + len(b.envelopes)
        i, r, now, ends, sizes = Encounter(a, True, HOUR), Encounter(b, False, HOUR), 0, [], []
        i.start(0)
        r.start(0)
        while i.ready or r.ready:
            source, target = (i, r) if i.ready else (r, i)
            frame = source.poll(now)
            if frame[0] == 4:
                ends.append(frame[1])
                sizes.append(len(decode(frame).tokens))
                now += 10
            target.receive(frame, now)
        self.assertEqual(([0, 0, 0, CUT], [255] * 4), (ends, sizes), 'the frame that leaves after 30 s is the last')
        self.assertEqual('done', i.closed)
        self.assertEqual(everything + 128, len(a.envelopes) + len(b.envelopes))

        for count, expected in (300, (CUT, 255)), (100, (END, 100)):
            late = Encounter(carrying(count, 23), True, HOUR)
            late.start(0)
            other = Encounter(carrying(600, 24), False, HOUR)
            other.start(0)
            while late.ready or other.ready:
                source, target = (late, other) if late.ready else (other, late)
                frame = source.poll(50)
                if frame[0] == 4:
                    self.assertEqual(expected, (frame[1], len(decode(frame).tokens)), 'one frame, never empty')
                target.receive(frame, 50)
            self.assertEqual('done', late.closed)

    def test_an_answer_before_the_end_of_the_list_closes_the_link(self):
        i, r = Encounter(carrying(600, 25), True, HOUR), Encounter(carrying(700, 26), False, HOUR)
        i.start(0)
        r.start(0)
        while (frame := (i if i.ready else r).poll(0))[0] != 4:
            (r if frame[0] in (1, 2) and i.initiator and not r.peer or frame[0] == 2 else i).receive(frame, 0)
        self.assertTrue(i.ready)
        i.receive(Missing(1, bytes(32)).encode(), 0)
        self.assertTrue(i.closed.startswith('error'))
        self.assertFalse(i.ready)
        self.assertIsNone(i.poll(0))

    def test_a_long_list_is_answered_in_several_frames(self):
        for count, expected in (1022 * 8, [(1, 1022)]), (8_300, [(0, 1022), (1, 16)]):
            a, b = carrying(count, 27), carrying(8_400, 28)
            i, _, log = meet(a, b)
            self.assertEqual('done', i.closed)
            answers = [decode(f) for _, f in log if f[0] == 5]
            self.assertEqual(expected, [(x.end, len(x.bits)) for x in answers])
            self.assertEqual((count + 64, 8_464), (len(a.envelopes), len(b.envelopes)))

    def test_only_the_receipts_that_leave_are_read(self):
        a, b, read = MemoryNode(), MemoryNode(), []
        for _, receipt in items(random.Random(29), 2_000):
            b.close(receipt)
        find = b.receipt
        b.receipt = lambda key: read.append(key) or find(key)
        meet(a, b)
        self.assertEqual((256, 256), (len(a.receipts), len(read)))

    def test_a_withdrawn_envelope_is_not_a_refusal(self):
        a, b = carrying(20, 30), MemoryNode()
        answers = iter([0] * 3 + [1] * 7)
        b.admit = lambda envelope, via: b.add(envelope) or next(answers)
        i, r = Encounter(a, True, HOUR), Encounter(b, False, HOUR)
        i.start(0)
        r.start(0)
        withdrawn = []
        while i.ready or r.ready:
            source, target = (i, r) if i.ready else (r, i)
            frame = source.poll(0)
            if frame[0] == 6 and len(withdrawn) < 10:
                withdrawn.append(decode(frame).envelope.id)
                i.withdraw(withdrawn[-1], 0)
                self.assertLessEqual(len(i._unanswered), 4)
                continue
            target.receive(frame, 0)
        self.assertEqual('done', i.closed)
        self.assertEqual(set(a.envelopes) - set(withdrawn), set(b.envelopes))

    def test_silence_total_time_and_the_end(self):
        engine = Encounter(MemoryNode(), True, HOUR)
        engine.start(100)
        engine.tick(107)
        self.assertIsNone(engine.closed)
        engine.tick(108)
        self.assertEqual('silence', engine.closed)

        hello = Encounter(carrying(3), True, HOUR)._hello.encode()
        engine = Encounter(carrying(1), False, HOUR)
        engine.start(0)
        engine.receive(hello, 1)
        engine.tick(20)
        self.assertIsNone(engine.closed)
        engine.tick(21)
        self.assertEqual('silence', engine.closed)
        engine = Encounter(carrying(1), False, HOUR)
        engine.start(0)
        engine.receive(hello, 1)
        while engine.poll(20):
            pass
        self.assertIsNone(engine.poll(30))
        engine.tick(39)
        self.assertIsNone(engine.closed, 'a frame that leaves is a sign of life')
        engine.tick(40)
        self.assertEqual('silence', engine.closed, 'asking in vain is not')
        engine = Encounter(carrying(1), False, HOUR)
        engine.start(0)
        engine.receive(hello, 1)
        for now in range(2, 90):
            engine._active = now
            engine.tick(now)
        self.assertIsNone(engine.closed)
        engine.tick(90)
        self.assertEqual('time over', engine.closed)
        self.assertIsNone(engine.poll(90), 'nothing leaves after an interrupted encounter')

        engine = Encounter(MemoryNode(), False, HOUR)
        engine.start(0)
        engine.receive(Encounter(MemoryNode(), True, HOUR)._hello.encode(), 1)
        engine.receive(Done().encode(), 2)
        self.assertTrue(engine.complete)
        engine.tick(6)
        self.assertIsNone(engine.closed)
        engine.tick(7)
        self.assertEqual('done', engine.closed)


if __name__ == '__main__':
    unittest.main()
