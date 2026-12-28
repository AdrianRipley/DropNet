# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.6 local abuse limits: count cap, TTL/hop clamps, ranked eviction, per-contact quota."""
from pathlib import Path
import tempfile
import unittest

from dropnet import Contact, Message, Simulator, Store, StoreLimits


class AbuseLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.opened = []

    def tearDown(self):
        for s in self.opened:
            s.close()

    def store(self, node='B', capacity=10000, **limits):
        s = Store(Path(self.tmp.name) / f'{node}{len(self.opened)}.sqlite', node, capacity, 100,
                  StoreLimits(**limits))
        self.opened.append(s)
        return s

    def msg(self, mid, source='X', dest='C', expires=100, hops=1, hop_limit=8, text='t'):
        return Message(mid, source, dest, 0, expires, text, hops, hop_limit)

    def ids(self, s):
        return {m.id for m in s.messages(0)}

    def test_default_limits_are_off(self):
        self.assertEqual(StoreLimits(), StoreLimits(None, None, None, False))

    def test_message_count_cap_drop_new_without_eviction(self):
        s = self.store(max_messages=2)
        self.assertEqual(s.accept(self.msg('a'), 0), 'accepted_transfers')
        self.assertEqual(s.accept(self.msg('b'), 0), 'accepted_transfers')
        self.assertEqual(s.accept(self.msg('c'), 0), 'storage_rejected')
        s.check()

    def test_ttl_clamped_not_trusted(self):
        s = self.store(max_ttl=50)
        s.accept(self.msg('a', expires=10**9), 5)
        self.assertEqual(s.messages(5)[0].expires, 55)

    def test_hop_limit_clamped_and_excess_hops_rejected(self):
        s = self.store(max_hop_limit=4)
        s.accept(self.msg('a', hop_limit=255, hops=2), 0)
        self.assertEqual(s.messages(0)[0].hop_limit, 4)
        self.assertEqual(s.accept(self.msg('b', hop_limit=255, hops=5), 0), 'hop_rejected')

    def test_own_message_evicts_soonest_expiry_then_most_hops(self):
        s = self.store(max_messages=3, evict=True)
        s.accept(self.msg('early', expires=20), 0)
        s.accept(self.msg('late_many', expires=90, hops=5), 0)
        s.accept(self.msg('late_few', expires=90, hops=1), 0)
        self.assertEqual(s.accept(self.msg('own1', source='B', hops=0), 0), 'accepted_transfers')
        self.assertEqual(self.ids(s), {'late_many', 'late_few', 'own1'})
        self.assertEqual(s.accept(self.msg('own2', source='B', hops=0), 0), 'accepted_transfers')
        self.assertEqual(self.ids(s), {'late_few', 'own1', 'own2'})
        self.assertEqual(s.evicted, 2)

    def test_relayed_copy_never_evicts_relayed(self):
        s = self.store(max_messages=1, evict=True)
        s.accept(self.msg('keep', expires=10, hops=7), 0)
        self.assertEqual(s.accept(self.msg('max_ttl', expires=10**9, hops=1), 0), 'storage_rejected')
        self.assertEqual(self.ids(s), {'keep'})

    def test_own_messages_never_evicted_by_relay(self):
        s = self.store(max_messages=1, evict=True)
        s.accept(self.msg('mine', source='B', expires=10, hops=0), 0)
        self.assertEqual(s.accept(self.msg('flood', expires=99), 0), 'storage_rejected')
        self.assertEqual(self.ids(s), {'mine'})

    def test_forged_own_source_is_not_protected(self):
        s = self.store(max_messages=1, evict=True)
        s.accept(self.msg('forged', source='B', expires=10, hops=1), 0)
        self.assertEqual(s.accept(self.msg('mine', source='B', expires=99, hops=0), 0), 'accepted_transfers')
        self.assertEqual(self.ids(s), {'mine'})

    def test_own_message_evicts_relayed(self):
        s = self.store(max_messages=1, evict=True)
        s.accept(self.msg('relay', expires=99), 0)
        self.assertEqual(s.accept(self.msg('mine', source='B', expires=10, hops=0), 0), 'accepted_transfers')
        self.assertEqual(self.ids(s), {'mine'})

    def test_destination_delivery_ignores_caps(self):
        s = self.store(max_messages=1, evict=True)
        s.accept(self.msg('relay', expires=99), 0)
        self.assertEqual(s.accept(self.msg('forme', dest='B'), 0), 'local_delivery')
        self.assertEqual(self.ids(s), {'relay'})

    def test_byte_cap_eviction(self):
        s = self.store(capacity=2 * 97 + 10, evict=True)
        s.accept(self.msg('a', expires=10), 0)
        s.accept(self.msg('b', expires=20), 0)
        self.assertEqual(s.accept(self.msg('c', expires=30), 0), 'storage_rejected')
        self.assertEqual(s.accept(self.msg('c', source='B', hops=0, expires=30), 0), 'accepted_transfers')
        self.assertEqual(self.ids(s), {'b', 'c'})
        s.check()

    def test_encounter_quota(self):
        stores = {n: Store(Path(self.tmp.name) / f'q{n}', n, 10000, 100) for n in 'ABC'}
        self.opened += stores.values()
        sim = Simulator(stores, encounter_max_messages=2)
        msgs = [Message(f'm{i}', 'A', 'C', 0, 100, 'x') for i in range(5)] + [Message('d', 'A', 'B', 0, 100, 'x')]
        c = sim.run(msgs, [Contact(1, 'A', 'B', 100, 1000, 100000)])
        # Deliveries to the receiver itself do not consume its relay quota.
        self.assertEqual(c['local_delivery'], 1)
        self.assertEqual(c['accepted_transfers'], 3)  # legacy counter includes the delivery
        self.assertEqual(c['encounter_budget_rejected'], 3)

    def test_offer_shuffle_is_seeded_and_keeps_loss_rng(self):
        def order(seed):
            stores = {n: Store(Path(self.tmp.name) / f's{seed}{n}{len(self.opened)}', n, 10000, 100) for n in 'ABC'}
            self.opened += stores.values()
            sim = Simulator(stores, trace=True, offer_shuffle_seed=seed)
            msgs = [Message(f'm{i}', 'A', 'C', 0, 100, 'x') for i in range(6)]
            sim.run(msgs, [Contact(1, 'A', 'B', 100, 1000, 100000)])
            return [e['id'] for e in sim.trace if e['event'] == 'attempt']
        self.assertEqual(order(7), order(7))
        self.assertEqual(sorted(order(7)), [f'm{i}' for i in range(6)])

    def test_delivery_after_relay_quota_is_exhausted(self):
        for quota in (0, 1):
            stores = {n: self.store(n) for n in 'ABC'}
            sim = Simulator(stores, encounter_max_messages=quota)
            msgs = [self.msg('a', source='A', hops=0), self.msg('b', source='A', dest='B', hops=0)]
            counts = sim.run(msgs, [Contact(1, 'A', 'B', 5, 1000, 1000)])
            self.assertEqual(counts['local_delivery'], 1)
            self.assertEqual(counts['encounter_budget_rejected'], 1 - quota)

    def test_invalid_limits(self):
        for bad in (dict(max_messages=0), dict(max_ttl=0), dict(max_hop_limit=-1)):
            with self.assertRaises(ValueError):
                StoreLimits(**bad)


if __name__ == '__main__':
    unittest.main()
