# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression cases for interrupted creation, clock jumps, damage and neighbour limits."""
import io
import random
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from dropnet_node import frames as f
from dropnet_node.api import ContactState, LinkKind
from dropnet_node.encounter import digest
from dropnet_node.node import PHONE, Node
from dropnet_node.policy import HOUR
from memory import fake_envelope
from test_node import START, contents, exchange, load

CRASH = """
import os, sqlite3, sys
from dropnet_node import keys, store
from dropnet_node.node import Node
point, folder, carrier = sys.argv[1], sys.argv[2], sys.argv[3] == 'carrier'
if point == 'keys written':
    store.Store.__init__ = lambda *a: os._exit(9)
elif point == 'empty database':
    sqlite3.connect = lambda *a, **k: os._exit(9)
elif point == 'before the first commit':
    store._SCHEMA += 'SELECT stop();'
    connect = sqlite3.connect
    def opened(*a, **k):
        db = connect(*a, **k)
        db.create_function('stop', 0, lambda: os._exit(9))
        return db
    sqlite3.connect = opened
Node(folder, carrier=carrier)
"""


class ReviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.wall, self.elapsed = START * HOUR, 0
        self.rng = random.Random(9)

    def node(self, name, **kwargs):
        node = Node(self.root / name, wall=lambda: self.wall, elapsed=lambda: self.elapsed,
                    rng=random.Random(3), **kwargs)
        self.addCleanup(node.close)
        return node

    def pair(self):
        a, b = self.node('a'), self.node('b')
        return a, b, a.add_contact('b', b.me.code(), True)[1].id, b.add_contact('a', a.me.code(), True)[1].id

    # 1. Power cut during the very first start

    def test_first_start_can_be_interrupted(self):
        for kind in ('person', 'carrier'):
            for point in ('keys written', 'empty database', 'before the first commit'):
                if kind == 'carrier' and point == 'keys written':
                    continue
                with self.subTest(kind=kind, point=point):
                    folder = self.root / f'{kind} {point}'
                    done = subprocess.run([sys.executable, '-c', CRASH, point, folder, kind],
                                          cwd=Path(__file__).resolve().parents[1])
                    self.assertEqual(9, done.returncode)
                    Node(folder, carrier=kind == 'carrier').close()

    # 2. A message refused for storage, tried before its sender was verified

    def test_refused_envelope_is_tried_again_when_contacts_change(self):
        a, b = self.node('a'), self.node('b')
        a.send(a.add_contact('b', b.me.code(), True)[1].id, 'hello', 3)
        b._store.limits = replace(PHONE, envelopes=0)  # full, or over a window
        exchange(a, b)
        contact = b.add_contact('a', a.me.code(), True)[1].id
        exchange(a, b)  # offered again, refused again
        b.maintain()
        self.assertEqual(['hello'], [m.text for m in b.messages(contact, 9)])

    # 3. Order of the messages

    def test_message_that_travelled_for_days_is_seen(self):
        a, b, to_b, to_a = self.pair()
        a.send(to_b, 'are you coming on Sunday?', 7)
        self.wall += 48 * HOUR
        for i in range(5):
            self.wall += 60_000
            b.send(to_a, f'own {i}', 7)
        exchange(a, b)
        self.assertEqual(1, b.overview().unread)
        self.assertEqual('are you coming on Sunday?', b.chats()[0].last.text)
        self.assertIn('are you coming on Sunday?', [m.text for m in b.messages(to_a, 5)])

    # 4. Window limits against one neighbour

    def flood(self, node, label, envelopes):
        """One neighbour, one link at a time, always the same label: sends as many DATA as it may."""
        for _ in range(10):
            s = node.open(False, label, LinkKind.NETWORK)
            s.start()
            s.received(f.Hello(bytes(8), START, 0, 0, digest(bytes(8), s.inventory())).encode())
            room = f.decode(s.poll()).room
            for _ in range(room):
                s.received(f.Data(envelopes()).encode())
                while s.poll():
                    pass
            s.end()
            if not room:
                return 0
        return room

    def test_one_neighbour_cannot_use_all_tries(self):
        for name, known in (('new', False), ('known', True)):
            with self.subTest(name):
                node = self.node(name)
                one = fake_envelope(self.rng, bytes(16))
                left = self.flood(node, 'hostile', lambda: one if known else fake_envelope(self.rng, bytes(16)))
                self.assertEqual(known, left > 0)
                self.assertEqual(1 if known else 256, len(node._budget.attempts))
                s = node.open(False, 'good', LinkKind.NETWORK)
                self.assertGreater(s.engine._room, 0)
                s.end()

    # 5. One damaged row

    def damaged(self):
        a, b, to_b, to_a = self.pair()
        for i in range(3):
            self.wall += 1000
            a.send(to_b, str(i), 3)
        b._open_batch = lambda: False
        load(b, contents(a))
        del b._open_batch
        key, raw = b._db.execute('SELECT id,raw FROM envelope ORDER BY rowid LIMIT 1').fetchone()
        with b._db:  # one bit, as a worn SD card does; quick_check cannot see it
            b._db.execute('UPDATE envelope SET raw=? WHERE id=?', (raw[:-1] + bytes([raw[-1] ^ 1]), key))
        self.assertEqual('ok', b._store.scalar('PRAGMA quick_check'))
        return b

    def test_damaged_row_does_not_stop_the_other_messages(self):
        b = self.damaged()
        for _ in range(5):
            b.maintain()
        self.assertEqual(2, b.overview().unread)
        self.assertEqual(1, b._store.scalar('SELECT damaged FROM meta'))

    def test_damaged_row_does_not_break_every_encounter(self):
        b, relay = self.damaged(), self.node('relay', carrier=True)
        for i in range(5):
            with suppress(AssertionError):
                exchange(b, relay)
            for session in [*b._links, *relay._links]:
                session.end()
        self.assertEqual(2, relay.overview().carried)

    def test_damaged_row_does_not_stop_export(self):
        self.assertEqual(2, self.damaged().export(io.BytesIO()))

    # 6. Clock

    def test_contact_can_be_removed_after_the_clock_went_back(self):
        a, b, to_b, to_a = self.pair()
        a.send(to_b, 'x', 7)
        self.wall -= 48 * HOUR
        a.remove_contact(to_b)
        self.assertEqual([], a.contacts())

    def test_deleted_message_does_not_come_back_after_one_wrong_jump(self):
        a, b, to_b, to_a = self.pair()
        a.send(to_b, 'once', 7)
        exchange(a, b)
        b.delete(b.messages(to_a, 1)[0].id)
        right = self.wall
        self.wall += 400 * HOUR
        b.maintain()
        self.wall = right
        exchange(a, b)
        self.assertEqual([], b.messages(to_a, 9))

    def test_wrong_jumps_do_not_use_up_the_receive_keys(self):
        node = self.node('a')
        for week in range(5):
            right = self.wall
            self.wall += (10_000 + 1000 * week) * HOUR
            node.maintain()
            self.wall = right + 168 * HOUR
            node.maintain()
        for _ in range(3):
            self.wall += 200 * HOUR
            node.maintain()
        self.assertTrue(node._keys.extension(self.wall // HOUR))

    # 7. Own envelopes stand out

    def test_two_links_do_not_reveal_what_was_written_here(self):
        a, b, to_b, to_a = self.pair()
        load(a, [fake_envelope(self.rng, bytes(16)) for _ in range(300)])
        a.send(to_b, 'mine', 3)
        mine = a._store.scalar('SELECT eid FROM message')
        seen = []
        for _ in range(3):  # a neighbour that has nothing, room for 4, refuses
            s = a.open(False, 'x', LinkKind.NETWORK)
            s.start()
            s.received(f.Hello(self.rng.randbytes(8), START, 0, 4, bytes(8)).encode())
            s.poll()
            s.received(f.Sketch((1,)).encode())
            s.poll()
            s.received(f.List(1, ()).encode())
            offered = set()
            while raw := s.poll():
                if raw[0] == 6:
                    offered.add(f.decode(raw).envelope.id)
            seen.append(offered)
            s.end()
        self.assertNotEqual({mine}, set.intersection(*seen))

    # 8. A wrong code scanned once

    def test_contact_can_return_to_its_right_key(self):
        a, b, to_b, to_a = self.pair()
        other = self.node('c')
        b.add_contact('a', other.me.code(), True)
        _, restored = b.add_contact('a', a.me.code(), True)
        self.assertEqual(ContactState.KEY_CHANGED, restored.state)
        self.assertTrue(b.verify(to_a, restored.shown_key))
        self.assertEqual(ContactState.VERIFIED, b.contacts()[0].state)

    # 9. Memory of delivered ids

    def test_one_contact_does_not_stop_the_messages_of_the_others(self):
        a, b, to_b, to_a = self.pair()
        c = self.node('c')
        c.send(c.add_contact('b', b.me.code(), True)[1].id, 'from c', 3)
        from_c = b.add_contact('c', c.me.code(), True)[1].id
        b._limits = replace(PHONE, delivered=20, per_contact=10)
        for i in range(25):
            self.wall += 1000
            a.send(to_b, str(i), 7)
        load(b, contents(a))
        for _ in range(9):
            b.maintain()
        self.assertEqual(10, len(b.messages(to_a, 100)))
        exchange(c, b)
        b.maintain()
        self.assertEqual(['from c'], [m.text for m in b.messages(from_c, 9)])


if __name__ == '__main__':
    unittest.main()
