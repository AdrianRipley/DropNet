# SPDX-License-Identifier: GPL-3.0-or-later
import random
import tempfile
import unittest
from dataclasses import replace

from dropnet_node.policy import ALWAYS_ON, HOUR, PHONE, WINDOW, Budget, expiry, offers
from dropnet_node.node import Node
from memory import fake_envelope


def victim(groups, giver, now):
    with tempfile.TemporaryDirectory() as folder:
        node = Node(folder, carrier=True, limits=replace(PHONE, envelopes=sum(n for _, n, _, _ in groups)))
        try:
            rng = random.Random(1)
            keys = {}
            with node._store.transaction():
                for label, size, at, name in groups:
                    for delay in range(size):
                        env = fake_envelope(rng, bytes(16))
                        keys[env.id] = name
                        node._store.carry(env, label, at + delay, 'other')
                node._store.carry(fake_envelope(rng, bytes(16)), giver, now, 'other')
            return keys.get(node._store.scalar('SELECT id FROM remembered'))
        finally:
            node.close()


class PolicyTest(unittest.TestCase):
    def test_move_from_largest_only_when_it_would_still_have_as_many(self):
        groups = [('a', 3, 10, 'first'), ('b', 2, 0, 'oldest')]
        self.assertEqual('first', victim(groups, 'new', 11))
        self.assertIsNone(victim(groups, 'b', 11))
        self.assertEqual('oldest', victim(groups, 'b', 2 * HOUR))
        self.assertIsNone(victim(groups, 'a', 2 * HOUR))
        self.assertEqual('first', victim(groups, 'a', 2 * HOUR + 10))
        self.assertEqual('first', victim(groups, None, 11))
        self.assertIsNone(victim([], None, 11))

    def test_age_tie_and_small_neighbour(self):
        groups = [('a', 2, 1, 'a'), ('b', 2, 2, 'b'), ('c', 1, 0, 'c')]
        self.assertEqual('a', victim(groups, 'b', 3 * HOUR))
        self.assertEqual('a', victim(groups, 'new', 10))

    def test_order_and_selection(self):
        rng = random.Random(23)
        orders = set()
        chosen = set()
        for _ in range(50):
            sample = offers(range(100), 4, rng)
            self.assertEqual(4, len(set(sample)))
            chosen.update(sample)
            orders.add(tuple(offers(range(4), 4, rng)))
        self.assertGreater(len(orders), 10)
        self.assertGreater(len(chosen), 70)
        self.assertEqual([], offers(range(6), 0, rng))

    def test_windows_slide_and_give_other_neighbours_a_share(self):
        budget = Budget(replace(PHONE, stored=2, share=1, ceiling=3))
        budget.record(0, 'a')
        budget.record(1, 'a')
        self.assertFalse(budget.can_store(2, 'a'))
        self.assertTrue(budget.can_store(2, 'b'))
        budget.record(2, 'b')
        self.assertFalse(budget.can_store(3, 'c'))
        self.assertFalse(budget.can_store(WINDOW, 'a'))
        self.assertFalse(budget.can_store(WINDOW, 'b'))
        self.assertTrue(budget.can_store(WINDOW, 'c'))
        self.assertTrue(budget.can_store(WINDOW + 1, 'a'))

    def test_rounding_and_expiry(self):
        for limit in (PHONE, ALWAYS_ON):
            budget = Budget(limit)
            self.assertEqual(limit.room, budget.reserve(0, 'x'))
        budget = Budget(replace(PHONE, tries=15))
        self.assertEqual([8, 4, 0], [budget.reserve(0, 'x') for _ in range(3)])
        budget.consume(1, 'x')
        self.assertEqual(0, budget.reserve(WINDOW, 'x'))
        self.assertEqual(4, budget.reserve(WINDOW + 1, 'x'))
        rng = random.Random(338)
        for days, span in ((1, 6), (3, 12), (7, 12)):
            offsets = {expiry(0, days, rng) - 24 * days for _ in range(1000)}
            self.assertEqual(set(range(1 - span, span + 1)), offsets)
