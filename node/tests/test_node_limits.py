# SPDX-License-Identifier: GPL-3.0-or-later
"""Limits across encounters, files and restarts."""
import io
import random
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from dropnet_node import envelope as e, frames as f
from dropnet_node.api import AddResult, ContactState, LinkKind, Outcome
from dropnet_node.encounter import digest
from dropnet_node.node import ALWAYS_ON, PHONE, Node
from dropnet_node.policy import HOUR, WINDOW
from memory import fake_envelope
from test_node import START, contents, exchange, load


class LimitsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.wall, self.elapsed = START * HOUR, 0
        self.rng = random.Random(37)

    def node(self, name='node', **kwargs):
        node = Node(self.root / name, wall=lambda: self.wall, elapsed=lambda: self.elapsed,
                    rng=random.Random(44), **kwargs)
        self.addCleanup(node.close)
        return node

    def fake(self, expires=START + 72):
        return fake_envelope(self.rng, bytes(16), expires)

    def link(self, node, label='a', hour=START):
        session = node.open(False, label, LinkKind.NETWORK)
        session.start()
        session.received(f.Hello(bytes(8), hour, 0, 0, digest(bytes(8), session.inventory())).encode())
        return session

    def test_idle_end_does_not_write(self):
        n = self.node()
        before = n._db.total_changes
        with sqlite3.connect(self.root / 'node' / 'node.db') as reader:
            version = reader.execute('PRAGMA data_version').fetchone()
            for i in range(1000):
                self.wall += 1
                n.open(False, str(i), LinkKind.NETWORK).end()
            self.assertEqual(before, n._db.total_changes)
            self.assertEqual(version, reader.execute('PRAGMA data_version').fetchone())
            self.assertEqual(1000, n.counters()['encounters_broken'])
            self.assertEqual(0, n._store.scalar("SELECT n FROM counter WHERE name='encounters_broken'"))
        reader.close()
        n.close()
        reopened = self.node()
        self.assertEqual(1000, reopened.counters()['encounters_broken'])
        self.assertEqual(self.wall, reopened._store.scalar('SELECT highest FROM meta'))

    def test_only_completed_links_count_for_clock_and_stats_flush(self):
        n = self.node()
        before = n._db.total_changes
        for label in ('a', 'b'):
            self.link(n, label, START - 3).end()
        self.assertFalse(n.overview().clock_suspect)
        self.assertIsNone(n.overview().last_encounter)
        for label in ('a', 'b'):
            s = self.link(n, label, START - 3)
            s.received(f.Done().encode())
            s.end()
        self.assertTrue(n.overview().clock_suspect)
        self.assertEqual(self.wall, n.overview().last_encounter)
        self.assertEqual(2, n.overview().encounters)
        self.assertEqual(2, n.counters()['encounters_done'])
        self.elapsed = 59_999
        self.wall += self.elapsed
        n.maintain()
        self.assertEqual(before, n._db.total_changes)
        self.elapsed += 1
        n.maintain()
        self.assertEqual(2, n._store.scalar('SELECT count(*) FROM met'))
        self.assertTrue(n.overview().clock_suspect)
        self.wall += 24 * HOUR
        n.maintain()
        self.assertEqual(0, n._store.scalar('SELECT count(*) FROM met'))
        self.assertFalse(n.overview().clock_suspect)

    def test_stats_flush_with_content_and_not_known_data(self):
        n = self.node(carrier=True)
        env = self.fake()
        load(n, [env])
        before = n._db.total_changes
        self.link(n).end()
        s = self.link(n)
        s.received(f.Data(env).encode())
        s.end()
        self.assertEqual(before, n._db.total_changes)
        load(n, [self.fake()])
        self.assertEqual(2, n._store.scalar("SELECT n FROM counter WHERE name='encounters_broken'"))
        self.assertEqual(1, n._store.scalar("SELECT n FROM counter WHERE name='envelopes_known'"))

    def test_reserved_outgoing_links_and_transport_limits(self):
        for limits, incoming, total in ((PHONE, 2, 3), (ALWAYS_ON, 12, 16)):
            n = self.node(str(total), limits=limits)
            for i in range(incoming):
                s = n.open(False, str(i), LinkKind.BLUETOOTH)
                self.assertEqual((10240, 90), (s.engine.limits.listed, s.engine.limits.total_seconds))
            self.assertIsNone(n.open(False, 'more', LinkKind.NETWORK))
            for i in range(total - incoming):
                s = n.open(True, str(i), LinkKind.NETWORK)
                self.assertEqual((100000, 300), (s.engine.limits.listed, s.engine.limits.total_seconds))
            self.assertIsNone(n.open(True, 'extra', LinkKind.BLUETOOTH))

    def test_reserved_room_is_also_per_neighbour(self):
        n = self.node(limits=replace(PHONE, peer_tries=12))
        a = n.open(False, 'a', LinkKind.NETWORK)
        b = n.open(False, 'a', LinkKind.NETWORK)
        self.assertEqual((8, 4), (a.remaining, b.remaining))
        self.assertEqual(0, n.open(True, 'a', LinkKind.NETWORK).remaining)
        a.end()
        self.assertEqual(8, n.open(False, 'a', LinkKind.NETWORK).remaining)

    def test_known_data_holds_room_until_link_end_even_at_expiry(self):
        n = self.node(limits=replace(PHONE, peer_tries=4, tries=4))
        env = self.fake(START + 1)
        load(n, [env])
        first = self.link(n)
        self.wall += HOUR
        for _ in range(4):
            first.received(f.Data(env).encode())
        self.assertEqual(4, n.counters()['envelopes_known'])
        self.assertFalse(n._budget.attempts)
        overlapping = self.link(n)
        self.assertEqual(0, f.decode(overlapping.poll()).room)
        overlapping.end()
        first.end()
        second = self.link(n)
        self.assertEqual(4, f.decode(second.poll()).room)
        self.assertEqual(4, second.remaining)
        second.received(f.Data(self.fake(START + 1)).encode())
        self.assertEqual(1, len(n._budget.attempts))
        second.end()
        self.assertEqual(0, n._budget.reserved)

    def test_persistent_write_failure_bounds_retry_memory_across_windows(self):
        n = self.node(limits=replace(PHONE, tries=4))
        n._db.execute('PRAGMA query_only=ON')
        try:
            for _ in range(10):
                s = self.link(n)
                for _ in range(4):
                    s.received(f.Data(self.fake()).encode())
                s.end()
                self.elapsed += WINDOW
            self.assertEqual(40, n.counters()['envelopes_refused'])
            self.assertLessEqual(len(n._pending), 4 + 16)  # one window and one batch
            with self.assertRaises(OSError):
                load(n, [self.fake()])
        finally:
            n._db.execute('PRAGMA query_only=OFF')
        n.maintain()
        n.maintain()
        self.assertFalse(n._pending)
        self.assertEqual(1, load(n, [self.fake()]).stored)

    def test_expiry_between_ack_and_opening(self):
        n = self.node()
        s = self.link(n)
        s.received(f.Data(self.fake(START + 1)).encode())
        self.assertEqual(1, n.counters()['envelopes_stored'])
        self.wall += HOUR
        with patch('dropnet_node.node.open_envelope', side_effect=AssertionError):
            s.end()

    def test_opened_after_refusal_with_one_free_or_no_free_receipt_slot(self):
        sender = e.LocalIdentity.generate()
        for count, enabled in ((1, True), (2, True), (2, False)):
            with self.subTest(count=count, enabled=enabled):
                n = self.node(f'{count}-{enabled}', limits=replace(PHONE, envelopes=1, receipts=2))
                contact = n.add_contact('contact', sender.public.code(), True)[1]
                text = e.seal(sender, n.me, 'text', self.wall, START + 10, e.new_secret())
                old = [self.fake().receipt(bytes(16)) for _ in range(count)]
                self.assertEqual(count, load(n, old).stored)
                result = load(n, [self.fake(), text])
                self.assertEqual((1, 1), (result.stored, result.refused))
                self.assertEqual('text', n.messages(contact.id, 1)[0].text)
                self.assertEqual(1, n._store.scalar('SELECT count(*) FROM due'))
                n.receipts = enabled
                self.wall += HOUR
                n.maintain()
                receipts = [item.id for item in contents(n) if isinstance(item, e.Receipt)]
                self.assertEqual(2, len(receipts))
                self.assertEqual(enabled, text.id in receipts)
                self.assertEqual(int(enabled), n.counters()['receipts_released'])
                self.assertFalse(n._store.scalar('SELECT count(*) FROM due'))

    def test_unrelated_receipts_do_not_churn_a_full_store(self):
        limits = replace(PHONE, receipts=2)
        n = self.node(carrier=True, limits=limits)
        late, soon, extra, carried = [self.fake(START + h) for h in (30, 2, 4, 10)]
        self.assertEqual(3, load(n, [late.receipt(bytes(16)), soon.receipt(bytes(16)), carried]).stored)
        self.assertEqual(1, load(n, [extra.receipt(bytes(16))]).refused)
        self.assertEqual(1, load(n, [carried.receipt(bytes(16))]).stored)
        n.close()
        n = self.node(carrier=True, limits=limits)
        self.assertEqual({late.id, carried.id}, {r.id for r in contents(n)})
        self.assertEqual(1, load(n, [soon]).known)

    def test_secret_generation_retries_zero_and_sender_trims_unicode_spaces(self):
        with patch('dropnet_node.envelope.os.urandom', side_effect=[bytes(16), b'x' * 16]):
            self.assertEqual(b'x' * 16, e.new_secret())
        n = self.node()
        contact = n.add_contact('one', e.LocalIdentity.generate().public.code(), True)[1]
        n.send(contact.id, '\u2002\u00a0text\u3000')
        self.assertEqual('text', n.messages(contact.id, 1)[0].text)

    def test_receipt_window_is_shared_and_one_frame_is_atomic(self):
        n = self.node(limits=replace(PHONE, new_receipts=2))
        old, one, two, three = [self.fake(h).receipt(bytes(16)) for h in (START, START + 1, START + 2, START + 3)]
        s = self.link(n)
        log = []
        n._db.set_trace_callback(log.append)
        s.received(f.Receipts((old, one, one, two, three)).encode())
        n._db.set_trace_callback(None)
        self.assertEqual(1, log.count('COMMIT'))
        self.assertEqual(Outcome.MOVED, s.end())
        self.assertEqual({one.id, two.id}, {r.id for r in contents(n)})
        for elapsed, count in ((WINDOW - 1, 2), (WINDOW, 3)):
            self.elapsed = elapsed
            s = self.link(n, 'b')
            s.received(f.Receipts((three,)).encode())
            s.end()
            self.assertEqual(count, n.counters()['receipts_learned'])
        self.assertEqual(1, load(n, [self.fake().receipt(bytes(16))]).stored)

    def test_receipt_window_is_preserved_on_failed_commit(self):
        n = self.node()
        n._db.executescript("""
            CREATE TABLE failure(x INTEGER REFERENCES contact(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER fail AFTER INSERT ON receipt BEGIN INSERT INTO failure VALUES(-1); END;
        """)
        s = self.link(n)
        s.received(f.Receipts(tuple(self.fake().receipt(bytes(16)) for _ in range(3))).encode())
        self.assertEqual(Outcome.FAILED, s.end())
        self.assertEqual(0, n.counters()['receipts_learned'])
        self.assertEqual([], contents(n))
        self.assertFalse(n._budget.receipts)

    def test_receipts_must_still_be_live_when_sent(self):
        a, b = self.node('a'), self.node('b')
        load(a, [self.fake(START + 1).receipt(bytes(16))])
        self.assertEqual((Outcome.MOVED, Outcome.MOVED), exchange(a, b)[1])
        s = a.open(False, 'x', LinkKind.NETWORK)
        s.start()
        s.received(f.Hello(bytes(8), START, 0, 0, bytes(8)).encode())
        s.received(f.Sketch((1,)).encode())
        s.received(f.List(f.END, ()).encode())
        self.assertTrue(any(raw[0] == 8 for raw in s.engine.outbox))
        self.wall += HOUR
        while raw := s.poll():
            self.assertNotEqual(8, raw[0])
        self.assertFalse(s.moved)

    def test_remembered_and_refused_are_bounded(self):
        n = self.node(limits=replace(PHONE, envelopes=2, remembered=1))
        load(n, [self.fake(), self.fake()])
        self.assertEqual(1, load(n, [self.fake()]).stored)
        self.wall += 2 * HOUR
        self.assertEqual(1, load(n, [self.fake()]).stored)
        self.assertEqual(1, n._store.scalar('SELECT count(*) FROM remembered'))
        other = self.node('tiny', limits=replace(PHONE, tries=2, envelopes=0))
        envs = [self.fake() for _ in range(4)]
        self.assertEqual(4, load(other, envs).refused)
        self.assertEqual([x.id for x in envs[-2:]], list(other._refused))
        self.assertEqual(1, other._store.scalar('SELECT batch FROM meta'))

    def test_known_not_opened_again(self):
        n = self.node()
        env = self.fake()
        load(n, [env])
        with patch('dropnet_node.node.open_envelope', side_effect=AssertionError):
            s = self.link(n)
            s.received(f.Data(env).encode())
            s.end()
        self.assertFalse(n._budget.attempts)

    def test_random_delay_and_equivalent_names(self):
        a, b, c = self.node('a'), self.node('b'), self.node('c')
        to_a = b.add_contact('Straße', a.me.code(), True)[1].id
        to_c = b.add_contact('Else', c.me.code(), True)[1].id
        self.assertEqual(AddResult.NAME_TAKEN, b.rename(to_c, ' STRASSE '))
        self.assertEqual(AddResult.DUPLICATE_KEY, b.add_contact('Ｓtrasse', c.me.code(), True)[0])
        b.remove_contact(to_c)
        self.assertEqual(AddResult.KEY_CHANGED, b.add_contact('Ｓtrasse', c.me.code(), True)[0])
        result, contact = b.add_contact('STRASSE', a.me.code(), True)
        self.assertEqual((AddResult.KEY_CHANGED, ContactState.KEY_CHANGED, to_a, 'Straße'),
                         (result, contact.state, contact.id, contact.name))
        self.assertFalse(b.verify(to_a, c.me))
        self.assertTrue(b.verify(to_a, a.me))
        result, contact = b.add_contact('STRASSE', a.me.code(), True)
        self.assertEqual((AddResult.UNCHANGED, ContactState.VERIFIED, to_a, 'Straße'),
                         (result, contact.state, contact.id, contact.name))

    def test_names_keep_nothing_that_nobody_sees(self):
        a, b, c = self.node('a'), self.node('b'), self.node('c')
        self.assertEqual('Anna', b.add_contact('\u202e\u200bAn\u00adna\ufeff ', a.me.code(), True)[1].name)
        to_c = b.add_contact('Else', c.me.code(), True)[1].id
        for name in ('An\u200bna', 'An\u200dna', '\u2066anna\u2069', 'ANNA\u200e'):
            self.assertEqual(AddResult.NAME_TAKEN, b.rename(to_c, name), ascii(name))
        for name in ('\u200b', '\u200d', 'a\nb', 'a\x00b', '\u202e\u2066 \ufeff', 'x' * 41):
            self.assertEqual(AddResult.INVALID_NAME, b.rename(to_c, name), ascii(name))
        # Joiners belong to the spelling of some languages.
        self.assertEqual(AddResult.REPLACED, b.rename(to_c, 'نامه\u200cها'))
        self.assertIn('نامه\u200cها', [contact.name for contact in b.contacts()])
        a.send(a.add_contact('b', b.me.code(), True)[1].id, 'hello')
        with patch('dropnet_node.node.secrets.randbelow', return_value=12345) as random_delay:
            exchange(a, b)
        random_delay.assert_called_once_with(3_000_001)
        self.assertEqual(self.wall + 612345, b._store.scalar('SELECT release FROM due'))

    def test_import_steps_and_resume(self):
        n = self.node(carrier=True, limits=replace(PHONE, file_items=17))
        items = [self.fake() for _ in range(37)]
        data = f.write_file(items)
        stream = io.BytesIO(data)
        steps = n.import_steps(stream)
        for i, totals in enumerate(((16, 0), (17, 15), (17, 20)), 1):
            result = next(steps)
            self.assertLessEqual(stream.tell(), 8 + 503 * 16 * i)
            self.assertEqual(totals, (result.stored, result.refused))
            self.assertFalse(n._db.in_transaction)
        self.assertEqual([], list(steps))
        for totals in ((17, 17, 3), (3, 34, 0)):
            r = n.import_(io.BytesIO(data))
            self.assertEqual(totals, (r.stored, r.known, r.refused))
        self.assertEqual(37, len(contents(n)))

    def test_import_scan_cap_and_export_order(self):
        n = self.node(carrier=True)
        stream = io.BytesIO(f.FILE_MAGIC + b'\x00\x01z' * 100_000 + f.write_file([self.fake()])[8:])
        self.assertEqual(6250, len(list(n.import_steps(stream))))
        self.assertEqual(300_008, stream.tell())
        items = [self.fake() for _ in range(12)]
        load(n, [self.fake().receipt(bytes(16)), *items])
        first, second = contents(n), contents(n)
        self.assertIsInstance(first[-1], e.Receipt)
        self.assertEqual({x.id for x in items}, {x.id for x in first[:-1]})
        self.assertNotEqual([x.id for x in first], [x.id for x in second])

    def test_both_file_readers_cap_skipped_known_and_refused_items(self):
        n = self.node(carrier=True, limits=replace(PHONE, file_items=1))
        known, stale, allowed, extra = self.fake(), self.fake(START), self.fake(), self.fake()
        load(n, [known])
        prefix = f.FILE_MAGIC + b'\x00\x01z' * 99_997
        data = prefix + f.write_file([known, stale, allowed, extra])[8:]
        stream = io.BytesIO(data)
        result = n.import_(stream)
        self.assertEqual((1, 1, 1), (result.stored, result.known, result.refused))
        self.assertEqual(len(data) - 503, stream.tell())
        self.assertEqual([known.id, stale.id, allowed.id], [x.id for x in f.read_file(data)])

    def test_inventory_shared_until_store_or_clock_changes(self):
        n = self.node()
        env = self.fake(START + 1)
        load(n, [env])
        old = n._store.inventory(START)
        self.assertIs(old, n._store.inventory(START))
        a = n.open(True, 'a', LinkKind.NETWORK)
        b = n.open(True, 'b', LinkKind.NETWORK)
        self.assertIs(a.engine._inventory, old)
        self.assertIs(b.engine._inventory, old)
        with self.assertRaises(TypeError):
            old[env.id] = (e.RECEIPT, START + 1)
        self.assertEqual({}, n._store.inventory(START + 1))
        self.assertEqual(e.ENVELOPE, n._store.inventory(START)[env.id][0])
        load(n, [env.receipt(bytes(16))])
        self.assertEqual(e.RECEIPT, n._store.inventory(START)[env.id][0])
        self.assertEqual(e.ENVELOPE, old[env.id][0])
        self.assertEqual(e.ENVELOPE, a.engine._inventory[env.id][0])
        a.end()
        b.end()
        self.assertFalse(a.engine._inventory)

    def test_receipt_reuses_the_incoming_remembered_slot(self):
        limits = replace(PHONE, envelopes=2, receipts=1, remembered=1)
        n = self.node(carrier=True, limits=limits)
        a, b, c, d = (self.fake() for _ in range(4))
        load(n, [a, b, d.receipt(bytes(16))])
        load(n, [c])
        self.assertEqual(a.id, n._store.scalar('SELECT id FROM remembered'))
        self.assertEqual(1, load(n, [a.receipt(bytes(16))]).stored)
        n.close()
        n = self.node(carrier=True, limits=limits)
        self.assertEqual(d.id, n._store.scalar('SELECT id FROM remembered'))
        self.assertEqual({a.id, b.id, c.id}, {item.id for item in contents(n)})

    def test_delivery_memory_is_per_sender_and_survives_contact_removal(self):
        n = self.node()
        first, second = e.LocalIdentity.generate(), e.LocalIdentity.generate()
        old = n.add_contact('one', first.public.code(), True)[1]
        other = n.add_contact('two', second.public.code(), True)[1]
        secret = e.new_secret()

        def sealed(sender):
            return e.seal(sender, n.me, 'text', self.wall, START + 10, secret,
                          ext={1: sender.public.x + (START + 12).to_bytes(4, 'big')})

        a, b = sealed(first), sealed(second)
        load(n, [a, b])
        self.assertEqual({a.id, b.id}, {key for key, in n._db.execute('SELECT id FROM due')})
        self.assertEqual(2, n.overview().unread)
        self.assertEqual(1, len(n.messages(other.id, 9)))
        n.remove_contact(old.id)
        n.close()
        n = self.node()
        new = n.add_contact('one', first.public.code(), True)[1]
        self.assertEqual(1, load(n, [sealed(first)]).stored)
        self.assertFalse(n.messages(new.id, 9))
        self.assertIsNone(n._store.scalar('SELECT weekly FROM contact WHERE id=?', (new.id,)))
        self.assertEqual([b.id], [key for key, in n._db.execute('SELECT id FROM due')])

    def test_damaged_receipts_do_not_block_the_rest(self):
        n = self.node()
        one, two = [self.fake().receipt(bytes(16)) for _ in range(2)]
        with n._db:
            n._db.executemany('INSERT INTO due VALUES (?,?,?,?)',
                              [(one.id, two.raw, one.expires, self.wall), (two.id, two.raw, two.expires, self.wall)])
        n.maintain()
        self.assertEqual([two.id], [r.id for r in contents(n)])
        with n._db:
            n._db.execute('UPDATE receipt SET raw=?', (one.raw,))
        self.assertEqual([], contents(n))
        self.assertEqual(2, n._store.scalar('SELECT damaged FROM meta'))
        self.assertFalse(n._store.inventory(START))
