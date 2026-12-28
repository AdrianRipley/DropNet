# SPDX-License-Identifier: GPL-3.0-or-later
import io
import random
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from dropnet_node import envelope as e, frames as f
from dropnet_node.api import AddResult, Change, ContactState, LinkKind, MessageState, Outcome, SendResult
from dropnet_node.encounter import digest
from dropnet_node.node import Node, PHONE
from dropnet_node.policy import HOUR, WINDOW
from memory import fake_envelope

START = 494_000


def exchange(a, b, label='peer', observe=None):
    left, right = a.open(True, label, LinkKind.NETWORK), b.open(False, label, LinkKind.NETWORK)
    log = []
    left.start()
    right.start()
    for _ in range(5000):
        progress = False
        for source, target in ((left, right), (right, left)):
            if raw := source.poll():
                progress = True
                log.append((source is left, raw))
                if observe:
                    observe(source, target, raw)
                target.received(raw)
        if not progress:
            break
    if left.closed != 'done' or right.closed:
        raise AssertionError((left.closed, right.closed))
    outcomes = left.end(), right.end()
    return log, outcomes


def contents(node):
    out = io.BytesIO()
    node.export(out)
    return list(f.read_file(out.getvalue()))


def load(node, items):
    return node.import_(io.BytesIO(f.write_file(items)))


class NodeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.wall, self.elapsed = START * HOUR, 0
        self.rng = random.Random(123)
        self.a, self.b = self.node('a'), self.node('b')
        self.to_b = self.add(self.a, self.b)
        self.to_a = self.add(self.b, self.a)

    def node(self, folder, **kwargs):
        node = Node(self.root / folder, wall=lambda: self.wall, elapsed=lambda: self.elapsed,
                    rng=random.Random(44), **kwargs)
        self.addCleanup(node.close)
        return node

    def add(self, node, other, verified=True, name='contact'):
        result, contact = node.add_contact(name, other.me.code(), verified)
        self.assertEqual(AddResult.ADDED, result)
        return contact.id

    def send(self, text='test', days=3):
        self.assertEqual(SendResult.SAVED, self.a.send(self.to_b, text, days))

    def test_carrier_with_a_clock_far_behind_preserves_storage_and_stops_live_calls(self):
        carrier = self.node('station', carrier=True, clock_floor=self.wall - 72 * HOUR)
        self.send()
        load(carrier, contents(self.a))
        call = carrier.open(True, 'peer', LinkKind.NETWORK)
        call.start()
        self.wall -= 48 * HOUR
        self.assertIsNone(call.poll())
        self.assertTrue(call.closed)
        self.assertIsNone(carrier.open(True, 'peer', LinkKind.BLUETOOTH))
        with self.assertRaises(OSError):
            load(carrier, contents(self.a))
        with self.assertRaises(OSError):
            contents(carrier)
        carrier.maintain()
        self.assertEqual(1, carrier.overview().carried)
        self.wall += 48 * HOUR
        self.assertEqual(1, len(contents(carrier)))

    def test_carrier_recovers_from_a_clock_that_once_ran_far_ahead(self):
        carrier = self.node('station', carrier=True, clock_floor=self.wall - 72 * HOUR)
        good = self.wall
        self.wall += 3 * 365 * 24 * HOUR
        carrier.maintain()
        self.wall = good
        self.assertTrue(carrier.clock_waiting)
        self.wall += 23 * HOUR
        self.elapsed += 23 * HOUR
        self.assertTrue(carrier.clock_waiting)
        self.wall += HOUR
        self.elapsed += HOUR
        self.assertFalse(carrier.clock_waiting)
        self.send()
        load(carrier, contents(self.a))
        self.assertEqual(1, carrier.overview().carried)
        self.wall = good - 100 * HOUR  # before the floor, however long it lasts
        self.elapsed += 48 * HOUR
        self.assertTrue(carrier.clock_waiting)
        self.elapsed += 48 * HOUR
        self.assertTrue(carrier.clock_waiting)

    def test_returning_to_the_old_code_requires_confirmation(self):
        other = self.node('c')
        self.send()
        self.a.add_contact('contact', other.me.code(), False)
        result, contact = self.a.add_contact('contact', self.b.me.code(), False)
        self.assertEqual((AddResult.KEY_CHANGED, ContactState.KEY_CHANGED, self.b.me),
                         (result, contact.state, contact.shown_key))
        self.assertEqual(SendResult.NOT_VERIFIED, self.a.send(self.to_b, 'blocked'))
        self.assertFalse(self.a.verify(self.to_b, other.me))
        self.assertEqual(1, len(contents(self.a)))
        self.assertTrue(self.a.verify(self.to_b, self.b.me))
        self.assertIs(False, self.a.messages(self.to_b, 1)[0].prior_code)
        self.send()

    def test_one_action_stops_only_outstanding_sends_for_the_blocked_contact(self):
        other = self.node('c')
        self.send()
        self.send()
        self.assertIsNone(self.a.cancel_pending(self.to_b, self.b.me))
        self.a.add_contact('contact', other.me.code(), False)
        self.assertIsNone(self.a.cancel_pending(self.to_b, self.b.me))
        self.assertEqual(2, self.a.overview().travelling)
        self.assertEqual(2, self.a.cancel_pending(self.to_b, other.me))
        self.assertEqual(0, self.a.cancel_pending(self.to_b, other.me))
        self.assertEqual(0, self.a.overview().travelling)
        self.assertEqual([MessageState.CANCELLED] * 2, [m.state for m in self.a.messages(self.to_b, 10)])
        self.assertEqual(SendResult.NOT_VERIFIED, self.a.send(self.to_b, 'blocked'))

    def test_late_receipt_is_for_the_earlier_code_even_after_restart(self):
        other = self.node('c')
        self.send()
        load(self.b, contents(self.a))
        self.a.add_contact('contact', other.me.code(), False)
        self.assertTrue(self.a.verify(self.to_b, other.me))
        self.send('new')
        self.a.close()
        again = self.node('a')
        self.wall += HOUR
        self.b.maintain()
        load(again, contents(self.b))
        old, new = again.messages(self.to_b, 2)
        self.assertEqual((MessageState.DELIVERED, True, MessageState.WAITING, False),
                         (old.state, old.prior_code, new.state, new.prior_code))

    def test_existing_history_survives_without_assuming_the_current_code(self):
        self.send()
        self.a.close()
        db = sqlite3.connect(self.root / 'a' / 'node.db')
        with db:
            db.execute('ALTER TABLE message DROP COLUMN prior_code')
        db.close()
        again = self.node('a')
        msg, = again.messages(self.to_b, 1)
        self.assertEqual(('test', None), (msg.text, msg.prior_code))
        self.assertTrue(again.cancel(msg.id))

    def test_many_are_independent_and_only_for_verified_contacts(self):
        other = self.node('c')
        to_c = self.add(self.a, other, False, 'other')
        to_a = self.add(other, self.a)
        ids = [self.to_b, to_c]
        for invalid in ([], ids * 2, list(range(11))):
            self.assertEqual(SendResult.INVALID_CONTACTS, self.a.send_many(invalid, 'test'))
        self.assertEqual(SendResult.NOT_VERIFIED, self.a.send_many(ids, 'test'))
        self.assertFalse(contents(self.a))
        self.assertTrue(self.a.verify(to_c, other.me))
        self.assertEqual(SendResult.SAVED, self.a.send_many(ids, 'test'))
        copies = contents(self.a)
        self.assertEqual(2, len({item.id for item in copies}))
        self.assertEqual(2, self.a._store.scalar('SELECT count(DISTINCT secret) FROM message'))
        for target, sender in [(self.b, self.to_a), (other, to_a)]:
            load(target, copies)
            self.assertEqual(['test'], [m.text for m in target.messages(sender, 2)])
        self.assertTrue(self.a.cancel(self.a.messages(to_c, 1)[0].id))
        self.assertEqual(MessageState.WAITING, self.a.messages(self.to_b, 1)[0].state)

    def test_ten_separate_messages_use_ten_places(self):
        ids = [self.to_b] + [self.add(self.a, self.node(str(i)), name=str(i)) for i in range(9)]
        with patch.object(self.a, '_limits', replace(PHONE, travelling=10)):
            self.assertEqual(SendResult.SAVED, self.a.send_many(ids, 'ten'))
            self.assertEqual(SendResult.FULL, self.a.send(self.to_b, 'extra'))
        self.assertEqual(10, len(contents(self.a)))
        self.assertEqual(10, self.a.overview().travelling)

    def test_many_rolls_back_even_when_second_copy_does_not_fit(self):
        ids = [self.to_b, self.add(self.a, self.node('c'), name='other')]
        self.a.on_change = changes = unittest.mock.Mock()
        with patch.object(self.a, '_limits', replace(PHONE, travelling=1)):
            self.assertEqual(SendResult.FULL, self.a.send_many(ids, 'test'))
        carry = self.a._store.carry
        with patch.object(self.a._store, 'carry', lambda *args: not contents(self.a) and carry(*args)):
            self.assertEqual(SendResult.FULL, self.a.send_many(ids, 'test'))
        changes.assert_not_called()
        self.assertEqual([], contents(self.a))
        self.assertEqual([], self.a.chats())

    def test_damaged_secret_stops_local_copy_without_publishing_a_wrong_receipt(self):
        self.send()
        mid = self.a.messages(self.to_b, 1)[0].id
        with self.a._db:
            self.a._db.execute('UPDATE message SET secret=zeroblob(16)')
        self.assertTrue(self.a.cancel(mid))
        self.assertEqual(MessageState.CANCELLED, self.a.messages(self.to_b, 1)[0].state)
        self.assertEqual([], contents(self.a))
        self.assertEqual(1, self.a._store.scalar('SELECT damaged FROM meta'))

    def test_legacy_disabled_queue_cannot_be_released_after_restart(self):
        self.send()
        exchange(self.a, self.b)
        self.b.close()
        db = sqlite3.connect(self.root / 'b' / 'node.db')
        with db:
            db.execute('UPDATE meta SET receipts=0')
        db.close()
        self.b = self.node('b')
        self.b.receipts = True
        self.wall += HOUR
        self.b.maintain()
        self.assertEqual(0, self.b.counters()['receipts_released'])

    def test_late_ack_does_not_change_expired_message(self):
        self.send()
        expires = contents(self.a)[0].expires * HOUR

        def expire(source, target, raw):
            if raw[0] == 7:
                self.wall = expires

        exchange(self.a, self.b, observe=expire)
        self.a.maintain()
        msg = self.a.messages(self.to_b, 1)[0]
        self.assertEqual((MessageState.EXPIRED, 0), (msg.state, msg.taken_by))

    def test_ended_session_cannot_emit_a_queued_hello(self):
        link = self.a.open(True, 'peer', LinkKind.NETWORK)
        link.start()
        link.end()
        self.assertIsNone(link.poll())

    def test_delivery_events_and_receipt_after_restart(self):
        changes = []
        self.b.on_change = changes.append
        self.send('  hello  ')
        self.assertEqual(MessageState.WAITING, self.a.messages(self.to_b, 1)[0].state)

        def before_ack(source, target, raw):
            if raw[0] == 7:
                self.b.maintain()
                self.assertEqual(0, self.b.overview().unread)
                db = sqlite3.connect(self.root / 'b' / 'node.db')
                self.assertEqual(1, db.execute('SELECT count(*) FROM envelope').fetchone()[0])
                db.close()
        self.assertEqual((Outcome.MOVED,) * 2, exchange(self.a, self.b, observe=before_ack)[1])
        self.assertEqual(1, changes.count(Change.ARRIVED))
        self.assertIn(Change.OFFER, changes)
        chat, = self.b.chats()
        self.assertEqual(('hello', 1), (chat.last.text, chat.unread))
        self.b.mark_read(self.to_a)
        self.assertEqual(0, self.b.overview().unread)
        msg, = self.a.messages(self.to_b, 2)
        self.assertEqual((MessageState.TRAVELLING, 1), (msg.state, msg.taken_by))
        due = self.b._store.scalar('SELECT release FROM due')
        self.assertTrue(600_000 <= due - self.wall <= HOUR)
        self.b.close()
        self.wall = due - 1
        self.b = self.node('b')
        self.assertEqual(due, self.b.maintain())
        self.assertEqual((Outcome.IDLE,) * 2, exchange(self.b, self.a)[1])
        self.wall += 1
        self.b.maintain()
        self.assertEqual(0, self.b.overview().carried)
        self.assertIsInstance(contents(self.b)[0], e.Receipt)
        exchange(self.b, self.a)
        self.assertEqual(MessageState.DELIVERED, self.a.messages(self.to_b, 1)[0].state)
        self.assertEqual(1, self.b.counters()['receipts_released'])
        self.assertEqual(1, self.a.counters()['receipts_learned'])

    def test_off_expiry_and_cancellation(self):
        self.send(days=1)
        exchange(self.a, self.b)
        due = self.b._db.execute('SELECT * FROM due').fetchone()
        self.b.receipts = False
        self.assertEqual(0, self.b._store.scalar('SELECT count(*) FROM due'))
        # A stale pending row must not override the current preference.
        with self.b._db:
            self.b._db.execute('INSERT INTO due VALUES (?,?,?,?)', tuple(due))
        self.wall += HOUR
        self.b.maintain()
        self.assertEqual(1, self.b.overview().carried)
        self.wall = self.a.messages(self.to_b, 1)[0].expires
        self.a.maintain()
        self.b.maintain()
        self.assertEqual(MessageState.EXPIRED, self.a.messages(self.to_b, 1)[0].state)
        self.assertEqual(0, self.b.overview().carried)
        self.assertEqual(1, self.b.overview().unread)
        self.send('cancel')
        mid = self.a.messages(self.to_b, 1)[0].id
        self.assertFalse(self.a.delete(mid))
        self.assertTrue(self.a.cancel(mid))
        self.assertFalse(self.a.cancel(mid))
        self.assertEqual(MessageState.CANCELLED, self.a.messages(self.to_b, 1)[0].state)
        self.assertTrue(self.a.delete(mid))
        self.send('remove')
        self.a.remove_contact(self.to_b)
        self.assertFalse(self.a.messages(self.to_b, 5))
        self.assertEqual([e.Receipt, e.Receipt], list(map(type, contents(self.a))))

    def test_remove_after_deleting_text_withdraws_only_unpublished_confirmations(self):
        self.send('first')
        exchange(self.a, self.b)
        self.wall += HOUR
        self.b.maintain()
        published, = contents(self.b)
        self.send('second')
        exchange(self.a, self.b)
        self.assertTrue(self.b.delete(self.b.messages(self.to_a, 1)[0].id))
        self.b.close()
        self.wall -= 48 * HOUR
        self.b = self.node('b')
        self.b.remove_contact(self.to_a)
        self.assertFalse(self.b._store.scalar('SELECT count(*) FROM due'))
        self.b.close()
        self.wall += 49 * HOUR
        self.b = self.node('b')
        self.assertEqual([published.id], [r.id for r in contents(self.b) if isinstance(r, e.Receipt)])
        exchange(self.a, self.b)
        self.assertEqual(MessageState.TRAVELLING, self.a.messages(self.to_b, 1)[0].state)

    def test_disable_and_reenable_discard_pending_confirmations_across_restart(self):
        self.send()
        exchange(self.a, self.b)
        self.b.receipts = False
        self.b.receipts = True
        self.b.close()
        self.wall += HOUR
        self.b = self.node('b')
        self.assertEqual(0, self.b.counters()['receipts_released'])
        self.assertIsInstance(contents(self.b)[0], e.Envelope)

    def test_failed_disable_blocks_release_and_is_retried(self):
        self.send()
        exchange(self.a, self.b)
        self.b._db.execute('PRAGMA query_only=ON')
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.b.receipts = False
            self.assertFalse(self.b.receipts)
        finally:
            self.b._db.execute('PRAGMA query_only=OFF')
        self.wall += HOUR
        self.b.maintain()
        self.b.close()
        self.b = self.node('b')
        self.assertFalse(self.b.receipts)
        self.assertEqual(0, self.b.counters()['receipts_released'])
        self.assertEqual(0, self.b._store.scalar('SELECT count(*) FROM due'))

    def test_failed_disable_then_enable_cannot_publish_the_old_queue(self):
        self.send()
        exchange(self.a, self.b)
        self.b._db.execute('PRAGMA query_only=ON')
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.b.receipts = False
        finally:
            self.b._db.execute('PRAGMA query_only=OFF')
        self.b.receipts = True
        self.wall += HOUR
        self.b.maintain()
        self.assertTrue(self.b.receipts)
        self.assertEqual(0, self.b.counters()['receipts_released'])

    def test_reopening_with_an_orphaned_confirmation_drops_it(self):
        self.send()
        exchange(self.a, self.b)
        with self.b._db:  # an older release removed the contact but kept its pending receipt
            self.b._db.execute('DELETE FROM contact')
        self.b.close()
        self.wall += HOUR
        self.b = self.node('b')
        self.assertEqual(0, self.b.counters()['receipts_released'])
        self.assertEqual(1, self.b._store.scalar('SELECT count(*) FROM delivered'))

    def test_pending_confirmation_waits_after_clock_rollback(self):
        self.send()
        exchange(self.a, self.b)
        release = self.b._store.scalar('SELECT release FROM due')
        self.b.close()
        self.wall -= 25 * HOUR
        self.b = self.node('b')
        self.wall = release - 1
        self.b.maintain()
        self.assertEqual(0, self.b.counters()['receipts_released'])
        self.wall = release
        self.b.maintain()
        self.assertEqual(1, self.b.counters()['receipts_released'])

    def test_file_also_opens_an_envelope_closed_in_the_same_batch(self):
        self.send()
        env, = contents(self.a)
        self.assertTrue(self.a.cancel(self.a.messages(self.to_b, 1)[0].id))
        receipt, = contents(self.a)
        self.assertEqual(2, load(self.b, [env, receipt]).stored)
        self.assertEqual([receipt.raw], [x.raw for x in contents(self.b)])
        self.assertEqual(1, self.b.overview().unread)
        self.assertEqual(0, self.b._store.scalar('SELECT count(*) FROM due'))

    def test_receipt_during_an_active_link_does_not_open_before_ack(self):
        self.send()
        env, = contents(self.a)
        self.assertTrue(self.a.cancel(self.a.messages(self.to_b, 1)[0].id))
        link = self.b.open(False, 'one', LinkKind.NETWORK)
        link.start()
        link.received(f.Hello(bytes(8), START, 0, 0, digest(bytes(8), {})).encode())
        link.received(f.Data(env).encode())
        self.assertEqual(1, load(self.b, contents(self.a)).stored)
        self.assertEqual(0, self.b.overview().unread)
        self.assertFalse(self.b._pending)
        self.assertTrue(any(raw[0] == 7 for raw in iter(link.poll, None)))
        link.end()
        self.assertEqual(1, self.b.overview().unread)

    def test_replacing_verified_key_drops_pending_confirmation_for_old_sender(self):
        self.send()
        exchange(self.a, self.b)
        other = self.node('c')
        self.b.add_contact('contact', other.me.code(), False)
        self.assertTrue(self.b.verify(self.to_a, other.me))
        self.wall += HOUR
        self.b.maintain()
        self.assertEqual(0, self.b.counters()['receipts_released'])

    def test_weekly_announcement_after_missed_maintenance_keeps_unconfirmed_keys(self):
        for week in range(1, 4):
            self.wall += 168 * HOUR
            self.a.maintain()
        old = self.a._keys.private()
        self.wall += 336 * HOUR
        self.send()
        self.a.close()
        self.a = self.node('a')
        self.assertTrue(set(old).issubset(self.a._keys.private()))
        exchange(self.a, self.b)
        self.assertEqual(self.wall // HOUR + 335, self.b._store.scalar('SELECT last FROM contact'))
        self.wall += HOUR
        self.a.maintain()
        self.assertNotIn(old[1], self.a._keys.private())

    def test_no_send_without_a_current_announcement_at_the_key_limit(self):
        for week in range(66, 3, -1):
            self.wall = (START + week * 168) * HOUR
            self.a.maintain()
        self.assertEqual(64, len(self.a._keys.weeks))
        self.wall = (START + 400) * HOUR
        self.a.close()
        self.a = self.node('a')
        with self.assertRaises(OSError):
            self.a.send(self.to_b, 'wait for rotation')
        self.assertFalse(contents(self.a))
        self.assertEqual(64, len(self.a._keys.weeks))
        self.wall = (START + 528) * HOUR
        self.a.maintain()
        self.wall += HOUR
        self.send()
        self.assertTrue(self.a._keys.extension(self.wall // HOUR))

    def test_changed_key_and_verification(self):
        self.send()
        exchange(self.a, self.b)
        self.assertIsNotNone(self.b._store.scalar('SELECT weekly FROM contact'))
        other = self.node('c')
        to_b = self.add(other, self.b)
        result, contact = self.b.add_contact('contact', other.me.code(), True)
        self.assertEqual((AddResult.KEY_CHANGED, ContactState.KEY_CHANGED), (result, contact.state))
        self.assertFalse(self.b.verify(self.to_a, self.a.me))
        self.assertEqual(SendResult.NOT_VERIFIED, self.b.send(self.to_a, 'blocked', 3))
        other.send(to_b, 'unknown', 3)
        exchange(other, self.b)
        self.assertEqual(1, self.b.overview().held_back)
        self.assertEqual(['test'], [m.text for m in self.b.messages(self.to_a, 9)])
        self.assertTrue(self.b.verify(self.to_a, other.me))
        self.assertIsNone(self.b._store.scalar('SELECT weekly FROM contact'))
        self.b.maintain()
        self.assertEqual('unknown', self.b.messages(self.to_a, 1)[0].text)
        self.assertEqual(0, self.b.overview().held_back)

    def test_pending_names_and_text(self):
        other = self.node('c')
        contact = self.add(other, self.a, False)
        self.assertEqual(SendResult.NOT_VERIFIED, other.send(contact, 'x', 1))
        self.assertEqual(AddResult.INVALID_NAME, other.rename(contact, ' '))
        self.assertEqual(AddResult.REPLACED, other.rename(contact, 'new'))
        self.assertEqual(AddResult.SELF, other.add_contact('self', other.me.code(), True)[0])
        self.assertEqual(AddResult.INVALID_CODE, other.add_contact('bad', 'x', True)[0])
        self.assertEqual(AddResult.DUPLICATE_KEY, other.add_contact('copy', self.a.me.code(), True)[0])
        self.assertTrue(other.verify(contact, self.a.me))
        self.assertEqual(SendResult.EMPTY, other.send(contact, '  ', 1))
        self.assertEqual(SendResult.TOO_LONG, other.send(contact, 'è' * 401, 1))
        self.assertEqual(SendResult.SAVED, other.send(contact, 'è' * 400, 1))

    def test_weekly_key_selection_and_fallback(self):
        self.send()
        exchange(self.a, self.b)
        first = self.a._keys.weeks[0][2]
        self.assertEqual(e.x_public(first), self.b._store.scalar('SELECT weekly FROM contact'))
        for offset, expected in ((335, first), (336, self.a._keys.identity.x_private)):
            self.wall = (START + offset) * HOUR
            self.b.send(self.to_a, str(offset), 1)
            latest = self.b._store.scalar('SELECT raw FROM envelope WHERE via IS NULL ORDER BY rowid DESC LIMIT 1')
            env = e.Envelope(latest)
            msg = e.open_envelope(env, self.a.me, [expected], lambda _: self.b.me)
            self.assertEqual(str(offset), msg.text)
        self.a.maintain()
        self.assertNotEqual(first, self.a._keys.weeks[-1][2])

    def test_privacy_including_frame_order_room_and_eviction(self):
        recipient = self.b
        other = self.node('c')
        carrier = self.node('d', carrier=True)
        for i in range(7):
            self.send(str(i))
        load(carrier, contents(self.a))
        before = carrier._rng.getstate()
        first = exchange(carrier, recipient)[0]
        carrier._rng.setstate(before)
        self.assertEqual(first, exchange(carrier, other)[0])
        self.assertEqual((7, 0), (recipient.overview().unread, other.overview().unread))
        fake = fake_envelope(self.rng, b'f' * 16)
        for node in (recipient, other):
            node._store.limits = replace(PHONE, envelopes=7)
            load(node, [fake])
        self.assertEqual(exchange(recipient, self.node('e'))[0], exchange(other, self.node('f'))[0])

    def test_carrier_and_refusal_opened_once(self):
        self.send()
        relay = self.node('c', carrier=True)
        self.assertIsNone(relay.me)
        self.assertEqual(SendResult.NO_IDENTITY, relay.send(0, 'x', 1))
        with patch('dropnet_node.node.open_envelope', side_effect=AssertionError):
            exchange(self.a, relay)
        self.b._store.limits = replace(PHONE, envelopes=0)
        with patch('dropnet_node.node.open_envelope', wraps=e.open_envelope) as attempt:
            for _ in range(2):
                frames, _ = exchange(relay, self.b)
                self.assertEqual([0], [f.decode(x).status for _, x in frames if x[0] == 7])
            self.assertEqual(1, attempt.call_count)
        self.assertEqual((0, 1), (self.b.overview().carried, self.b.overview().unread))
        self.assertEqual([], contents(self.b))
        mid = self.b.messages(self.to_a, 1)[0].id
        self.assertTrue(self.b.delete(mid))
        self.b._store.limits = PHONE
        exchange(self.a, self.b)
        self.assertEqual(0, self.b.overview().unread)
        self.assertEqual(1, self.b.overview().carried)

    def test_receipt_preference_and_remembered_ids(self):
        relay = self.node('c', carrier=True, limits=replace(PHONE, envelopes=2, receipts=1, remembered=2))
        one, two, three, four = [fake_envelope(self.rng, b'a' * 16) for _ in range(4)]
        self.assertEqual(2, load(relay, [one, two]).stored)
        self.assertEqual(1, load(relay, [three]).stored)
        self.assertEqual(1, relay.counters()['envelopes_evicted'])
        self.assertEqual(2, load(relay, [one, two]).known)
        self.assertEqual(1, load(relay, [one.receipt(b'a' * 16)]).stored)
        self.assertEqual(1, load(relay, [four.receipt(b'a' * 16)]).refused)
        self.assertEqual(1, load(relay, [two.receipt(b'a' * 16)]).stored)
        self.assertEqual(2, load(relay, [one, two]).known)
        self.assertEqual(554, relay.overview().bytes)
        self.assertEqual({two.id, three.id}, {item.id for item in contents(relay)})

    def test_own_never_evicted_and_full(self):
        self.a._store.limits = replace(PHONE, envelopes=1)
        self.send()
        self.assertEqual(SendResult.FULL, self.a.send(self.to_b, 'full', 3))
        self.wall += 3 * HOUR
        self.assertEqual(1, load(self.a, [fake_envelope(self.rng, bytes(16))]).refused)
        self.assertEqual(1, self.a.overview().travelling)

    def test_local_send_protects_a_small_fresh_group_until_two_hours(self):
        self.a._store.limits = replace(PHONE, envelopes=1)
        relay = fake_envelope(self.rng, bytes(16))
        self.assertEqual(1, load(self.a, [relay]).stored)
        self.wall += 2 * HOUR - 1
        self.assertEqual(SendResult.FULL, self.a.send(self.to_b, 'too early'))
        self.wall += 1
        self.send()
        self.a.close()
        self.a = self.node('a')
        self.assertEqual(1, self.a.overview().travelling)
        self.assertNotEqual(relay.id, contents(self.a)[0].id)
        self.assertEqual(1, load(self.a, [relay]).known)

    def test_commit_failure_and_rollback(self):
        self.send()
        # A deferred constraint fails on COMMIT, after INSERT has succeeded.
        self.b._db.executescript("""
            CREATE TABLE failure(x INTEGER REFERENCES contact(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER fail AFTER INSERT ON envelope BEGIN INSERT INTO failure VALUES(-1); END;
        """)
        frames, _ = exchange(self.a, self.b)
        self.assertEqual([0], [f.decode(x).status for _, x in frames if x[0] == 7])
        self.assertEqual(0, self.b.overview().carried)
        self.assertEqual(1, self.b.overview().unread)
        self.b._db.execute('DROP TRIGGER fail')
        exchange(self.a, self.b)
        self.assertEqual(1, self.b.overview().carried)
        self.assertEqual(1, self.b.overview().unread)

    def test_three_transactions(self):
        def fail(node, table):
            node._db.execute(f"CREATE TRIGGER fail AFTER INSERT ON {table} BEGIN SELECT RAISE(ABORT,'fail'); END")
        fail(self.a, 'message')
        with self.assertRaises(sqlite3.IntegrityError):
            self.send()
        self.assertEqual([], contents(self.a))
        self.a._db.execute('DROP TRIGGER fail')
        self.send()
        fail(self.b, 'due')
        exchange(self.a, self.b)
        self.assertEqual(0, self.b.overview().unread)
        self.assertEqual(0, self.b._store.scalar('SELECT count(*) FROM delivered'))
        self.b._db.execute('DROP TRIGGER fail')
        self.b.close()
        self.b = self.node('b')
        self.assertEqual(1, self.b.overview().unread)
        fail(self.a, 'receipt')
        with self.assertRaises(sqlite3.IntegrityError):
            self.a.cancel(self.a.messages(self.to_b, 1)[0].id)
        self.assertEqual(1, self.a.overview().travelling)
        self.assertEqual(MessageState.TRAVELLING, self.a.messages(self.to_b, 1)[0].state)

    def test_private_capacity_and_24_hours(self):
        self.b._limits = replace(PHONE, delivered=1)
        self.send('first', 1)
        exchange(self.a, self.b)
        until = self.a.messages(self.to_b, 1)[0].expires + 24 * HOUR
        self.send('second', 7)
        exchange(self.a, self.b)
        self.wall = until - 2 * HOUR
        self.b.maintain()
        self.wall = until - 1
        self.b.maintain()
        self.assertEqual(1, self.b.overview().unread)
        self.wall += 1
        self.b.maintain()
        self.assertEqual(1, self.b.overview().unread)
        self.wall += HOUR
        self.b.maintain()
        self.assertEqual(2, self.b.overview().unread)

    def test_reservation_reconnect_and_windows(self):
        node = self.node('c', limits=replace(PHONE, room=8, tries=12, stored=1, share=1, ceiling=3))
        first, second, third = [node.open(True, 'p', LinkKind.NETWORK) for _ in range(3)]
        self.assertIsNone(node.open(False, 'p', LinkKind.BLUETOOTH))
        for link, room in zip((first, second, third), (8, 4, 0)):
            link.start()
            self.assertEqual(room, f.decode(link.poll()).room)
        for link in (third, first, second):
            self.assertEqual(Outcome.FAILED, link.end())
        for i in range(12):
            self.send(str(i))
        frames, _ = exchange(self.a, node)
        self.assertEqual(8, f.decode(frames[1][1]).room)
        self.assertEqual(1, node.overview().carried)
        self.wall += 2 * HOUR
        frames, _ = exchange(self.a, node)
        self.assertEqual(4, f.decode(frames[1][1]).room)
        self.assertEqual(1, node.overview().carried)
        self.assertEqual(0, f.decode(exchange(self.a, node)[0][1][1]).room)
        self.elapsed += WINDOW
        self.assertEqual(8, f.decode(exchange(self.a, node)[0][1][1]).room)
        self.assertEqual(2, node.overview().carried)
        self.assertEqual(1, load(node, [fake_envelope(self.rng, bytes(16))]).stored)

    def test_suspect_uses_distinct_peers_and_last_day(self):
        for label in ('a', 'a', 'b', 'c', 'd'):
            session = self.b.open(False, label, LinkKind.NETWORK)
            session.start()
            h = START + (2 if label in ('a', 'b') else 1)
            session.received(f.Hello(bytes(8), h, 0, 0, digest(bytes(8), {})).encode())
            session.received(f.Done().encode())
            session.end()
            self.assertEqual(label in ('b', 'c'), self.b.overview().clock_suspect)
        self.assertEqual(5, self.b.overview().encounters)
        self.wall += 24 * HOUR
        self.assertEqual(0, self.b.overview().encounters)

    def test_more_than_100000_tokens_and_timeout(self):
        session = self.a.open(False, 'x', LinkKind.BLUETOOTH)
        session.start()
        session.received(f.Hello(bytes(8), START, 0, 0, bytes(8)).encode())
        session.received(f.Sketch((1,)).encode())
        for i in range(0, 99960, 255):
            session.received(f.List(f.GO_ON, tuple(range(i, i + 255))).encode())
        self.assertIsNone(session.closed)
        session.received(f.List(f.END, tuple(range(99960, 100001))).encode())
        self.assertTrue(session.closed.startswith('error'))
        self.assertIsNone(session.poll())
        session.end()
        link = self.a.open(False, 'x', LinkKind.NETWORK)
        link.start()
        self.elapsed += 8000
        link.tick()
        self.assertEqual('silence', link.closed)
        link.end()

    def test_hostile_frames(self):
        for i in range(200):
            session = self.b.open(False, 'peer', LinkKind.NETWORK)
            session.start()
            inv = session.inventory()
            hello = f.Hello(bytes(8), START, len(inv).bit_length(), 4, digest(bytes(8), inv)).encode()
            if i % 2:
                session.received(hello)
                raw = bytearray(f.Data(fake_envelope(self.rng, bytes(16))).encode())
            else:
                raw = bytearray(hello)
            raw[self.rng.randrange(len(raw))] ^= 1 << self.rng.randrange(8)
            session.received(bytes(raw))
            session.received(self.rng.randbytes(self.rng.randrange(1500)))
            session.end()
        self.assertEqual('ok', self.b._store.scalar('PRAGMA integrity_check'))
        self.assertTrue(all(isinstance(x, e.Envelope) for x in contents(self.b)))
        self.assertEqual(0, self.b.overview().unread)
        self.assertEqual(0, self.b._budget.reserved)

    def test_expired_and_future_traffic_never_crosses(self):
        old = fake_envelope(self.rng, bytes(16), START)
        future = fake_envelope(self.rng, bytes(16), START + 193)
        items = [old, future, old.receipt(bytes(16)), future.receipt(bytes(16))]
        self.assertEqual(4, load(self.a, items).refused)
        self.wall += HOUR
        self.assertEqual(1, load(self.a, [future]).stored)
        # More than a day back accepts the new clock but hides entries outside its live window.
        self.wall -= 25 * HOUR
        self.a.maintain()
        self.assertEqual([], contents(self.a))
        self.assertEqual((0, 0), (self.a.overview().carried, self.a.overview().bytes))
        hello = f.decode(exchange(self.a, self.b)[0][0][1])
        self.assertEqual((0, digest(hello.nonce, {})), (hello.size, hello.digest))

    def test_cancellation_between_queue_and_poll(self):
        self.send()
        left = self.a.open(True, 'p', LinkKind.NETWORK)
        right = self.b.open(False, 'p', LinkKind.NETWORK)
        left.start()
        right.start()
        for _ in range(10):
            if any(frame[0] == 6 for frame in left.engine.outbox):
                break
            source, target = (left, right) if left.engine.ready else (right, left)
            target.received(source.poll())
        self.assertTrue(any(frame[0] == 6 for frame in left.engine.outbox))
        self.assertTrue(self.a.cancel(self.a.messages(self.to_b, 1)[0].id))
        while raw := left.poll():
            self.assertNotEqual(6, raw[0])
            right.received(raw)
        while raw := right.poll():
            left.received(raw)
        self.assertEqual('done', left.closed)
        self.assertEqual(0, left.engine._refusals)
        self.assertEqual((Outcome.IDLE, Outcome.IDLE), (left.end(), right.end()))

    def test_delivery_disabled_when_a_receipt_is_already_known(self):
        self.send()
        exchange(self.a, self.b)
        self.assertTrue(self.a.cancel(self.a.messages(self.to_b, 1)[0].id))
        exchange(self.a, self.b)
        self.assertEqual(0, self.b._store.scalar('SELECT count(*) FROM due'))
        self.wall += HOUR
        self.b.maintain()
        self.assertEqual(0, self.b.counters()['receipts_released'])
        self.assertEqual(1, self.b.overview().unread)

    def test_batched_open_and_contact_retry(self):
        self.b.remove_contact(self.to_a)
        for i in range(41):
            self.send(str(i))
        self.assertEqual(41, load(self.b, contents(self.a)).stored)
        self.assertTrue(0 < self.b.overview().held_back < 41)
        while self.b.maintain() <= self.wall + 1:
            pass
        self.assertEqual(41, self.b.overview().held_back)
        contact = self.add(self.b, self.a, False)
        self.assertTrue(self.b.verify(contact, self.a.me))
        self.assertLessEqual(self.b.maintain(), self.wall + 1)
        self.assertLess(self.b.overview().unread, 41)
        while self.b.maintain() <= self.wall + 1:
            pass
        self.assertEqual(41, self.b.overview().unread)
        self.assertEqual(0, self.b.overview().held_back)

    def test_budget_on_total_own_messages(self):
        self.a._limits = replace(PHONE, travelling=1)
        self.send()
        self.assertEqual(SendResult.FULL, self.a.send(self.to_b, 'second', 3))

    def test_file_item_limit_ignores_unknown_kinds(self):
        relay = self.node('relay', limits=replace(PHONE, file_items=2))
        one, two = [fake_envelope(self.rng, bytes(16)) for i in range(2)]
        result = relay.import_(io.BytesIO(f.FILE_MAGIC + b'\x00\x01z' + f.write_file([one, two])[8:]))
        self.assertEqual((2, 0, False), (result.stored, result.refused, result.damaged))
        self.assertEqual({one.id, two.id}, {x.id for x in contents(relay)})

    def test_offers_skip_remembered_entries(self):
        self.send()
        mine = contents(self.a)[0].id
        self.a._store.limits = replace(PHONE, envelopes=8)
        load(self.a, [fake_envelope(self.rng, bytes(16)) for _ in range(7)])
        load(self.a, [fake_envelope(self.rng, bytes(16)) for _ in range(3)])
        relay = self.node('relay', carrier=True, limits=replace(PHONE, room=4))
        log, _ = exchange(self.a, relay)
        sent = [f.decode(raw).envelope.id for _, raw in log if raw[0] == 6]
        carried = {x.id for x in contents(self.a)}
        self.assertIn(mine, carried)
        self.assertTrue(set(sent) <= carried)
        self.assertEqual(4, len(sent))

    def test_refused_non_recipient_is_not_opened_repeatedly(self):
        relay = self.node('relay', limits=replace(PHONE, envelopes=0))
        self.send()
        with patch('dropnet_node.node.open_envelope', wraps=e.open_envelope) as attempt:
            exchange(self.a, relay)
            exchange(self.a, relay)
            self.assertEqual(1, attempt.call_count)
        self.assertEqual(0, relay.overview().carried)
        self.assertEqual(0, relay.overview().unread)

    def test_receive_key_tie_and_older_key_cannot_replace_newer(self):
        low, high = sorted(e.x_public(bytes([i]) * 32) for i in (1, 2))
        for key, last in ((low, START + 10), (high, START + 10), (low, START + 10), (low, START + 9)):
            env = e.seal(self.a._keys.identity, self.b.me, 'key', self.wall, START + 1, e.new_secret(),
                         ext={1: key + last.to_bytes(4, 'big')})
            load(self.b, [env])
        self.assertEqual(high, self.b._store.scalar('SELECT weekly FROM contact'))

    def test_large_import_is_streamed_including_short_reads_and_io_failure(self):
        class Partial(io.BytesIO):
            def read(self, size):
                if size > 1024:
                    raise AssertionError('read too large')
                if self.tell() == 8 + 503:
                    raise OSError('device gone')
                return super().read(min(5, size))

        items = [fake_envelope(self.rng, bytes(16)) for i in range(2)]
        result = self.a.import_(Partial(f.write_file(items)))
        self.assertEqual((1, True), (result.stored, result.damaged))
        self.assertEqual(items[0].id, contents(self.a)[0].id)
