# SPDX-License-Identifier: GPL-3.0-or-later
"""The relay study uses only synthetic public envelopes and transient labels."""
from pathlib import Path
from dataclasses import replace
import random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import store_trial as trial


class StoreTrialTest(unittest.TestCase):
    def test_saturated_hour_and_refusal_window(self):
        for changing, expected in ((False, 1536), (True, 1664)):
            node = trial.Holding('base', 0)
            for i in range(120):
                attempts, stored = node.receive(i * 30_000, str(i) if changing else 'x', 64)
                if i == 4:
                    self.assertEqual((attempts, stored), (15, 8) if changing else (0, 0))
                self.assertEqual(node.budget.reserved, 0)
            self.assertEqual(len(node.live), expected)
            for i in range(120, 144):
                node.receive(i * 30_000, str(i) if changing else 'x', 64)
            self.assertEqual(node.full, 4_290_000)

    def test_refusal_prefix_against_protocol_engine(self):
        target = trial.base.Device(trial.PHONE)
        node = trial.Holding('base', 0)
        for i in range(5):
            source = trial.base.Device(replace(trial.PHONE, room=0))
            source.advance(0)
            for j in range(64):
                source.store(trial.envelope((i, j)), None)
            tried = len(target.budget.attempts)
            held = len(target.carry)
            _, _, _, done = trial.base.transfer((source, target), ('target', str(i)), i*30, i*30 + 25, i)
            self.assertTrue(done)
            self.assertEqual(node.receive(i*30_000, str(i), 64),
                             (len(target.budget.attempts) - tried, len(target.carry) - held))

    def test_nested_load_and_controls(self):
        for density, count in (('sparse', 480), ('dense', 3840)):
            fixed = list(trial.visits('fixed_' + density, 3))
            changing = list(trial.visits('changing_' + density, 3))
            self.assertEqual([x for x in fixed if x[3]], [x for x in changing if x[3]])
            self.assertEqual(sum(n for _, _, n, good in fixed if good), count)
            self.assertEqual(len({l for _, l, _, good in changing if not good}), 960)
            self.assertEqual(len({l for _, l, _, good in fixed if not good}), 1)
            self.assertEqual(sorted(set(x[0] for x in fixed)), [x[0] for x in fixed])
        for case in ('bridge', 'crowd', 'return', 'traveller'):
            trace = list(trial.visits(case, 7))
            self.assertTrue(all(good for _, _, _, good in trace))
            self.assertEqual(trace[0][0], trial.policy.HOUR * 24 if case == 'return' else 600_000)

    def test_reserve_and_pressure_steps(self):
        self.assertTrue(trial.allowed('reserve', 1791, 100, 0))
        self.assertTrue(trial.allowed('reserve', 1792, 7, 0))
        self.assertFalse(trial.allowed('reserve', 1792, 8, 0))
        for size, limit in ((1024, 128), (1536, 64)):
            self.assertTrue(trial.allowed('slow', size - 1, 0, limit))
            self.assertTrue(trial.allowed('slow', size, 0, limit - 1))
            self.assertFalse(trial.allowed('slow', size, 0, limit))

    def test_random_eviction_keeps_eligibility(self):
        groups = {'a': [(0, 0), (0, 1), (1, 0)], 'b': [(0, 2)]}
        at = 2 * trial.policy.HOUR
        self.assertEqual(trial.victim(groups, 'b', 1, None), (0, 0))
        rng = random.Random(12)
        self.assertEqual({trial.victim(groups, 'b', 1, rng) for _ in range(40)}, set(groups['a']))
        for order in (None, rng):
            self.assertIsNone(trial.victim(groups, 'a', at - 1, order))
            self.assertIn(trial.victim(groups, 'a', at, order), groups['a'][:2])

    def test_variety_exhausts_one_round_before_the_next(self):
        sender = trial.Variety(trial.PHONE)
        sender.sources = dict(enumerate('aaaaabbc'))
        sender.carry = dict(sender.sources)
        sender.rng = random.Random(13)
        order = sender.choose(range(9), 9)  # includes one evicted but remembered ID
        self.assertEqual(sorted(order), list(range(8)))
        self.assertEqual({sender.sources[k] for k in order[:3]}, set('abc'))
        self.assertEqual(len(sender.choose(range(9), 4)), 4)

    def test_sqlite_full_store_and_probe_replay(self):
        checked = trial.yardstick('crowd', 9)
        self.assertEqual(checked, trial.run('crowd', 9, 'base'))
        row = checked['base']
        self.assertEqual((row['size'], row['survive'], row['out']), (2048, 2048, 64))
        self.assertGreater(row['evictions'], 0)
        self.assertEqual(row['evictions'], row['initial'] + row['admitted'] - row['size'])
        self.assertEqual(row['fresh'], checked['variety']['fresh'])
        self.assertLess(trial.run('crowd', 9, 'reserve')['reserve']['admitted'], row['admitted'])

    def test_separate_carried_and_new_honest_copies(self):
        visits = [(600_000, 'x', 64, False), (615_000, 'g', 10, True)]
        probe = [(0, 0), (600_000, 0), (615_000, 0)]
        with patch.object(trial, 'visits', return_value=visits), patch.object(trial, 'probe', return_value=probe):
            row = trial.run('fixed_sparse', 7, 'base')['base']
        self.assertEqual((row['admitted'], row['fresh'], row['survive'], row['junk']), (10, 10, 610, 64))
        self.assertEqual((row['taken'], row['out'], row['new_out'], row['givers_out']), (3, 2, 1, 2))

    def test_pressure_separates_local_writes_from_carried_copies(self):
        for size in trial.BATCHES:
            # One visit at each of two labels, with room for all arrivals.
            visits = [(600_000, 'x', 64, False), (615_000, 'g', 10, True)]
            with patch.object(trial, 'visits', return_value=visits):
                row = trial.run('changing_sparse', 7, 'base', batch=size)
            self.assertEqual((row['original'], row['fresh'], row['own'], row['junk']), (600, 10, 5, size))
            self.assertEqual(row['size'], 615 + size)
        row = trial.yardstick('changing_sparse', 7100, 4)
        self.assertEqual(row, trial.run('changing_sparse', 7100, 'base', batch=4))
        self.assertEqual(row['own'], 5)
        self.assertEqual(row['size'], row['survive'] + row['own'] + row['junk'])
        self.assertEqual(row['evictions'], 605 + row['admitted'] + row['load_admitted'] - row['size'])
        self.assertLessEqual(row['own_out'], row['own'])

    def test_small_visits_can_leave_only_local_writes_from_the_start(self):
        node = trial.Holding('base', 7100)
        for i in range(605):
            node.carry((0, i), f'prior{i % 20}' if i < 600 else None)
        for visit in range(1, 1081):
            node.receive(visit * 10_000, str(visit), 2)
        self.assertEqual({key for key in node.live if key[0] == 0}, {(0, i) for i in range(600, 605)})
        self.assertEqual(sum(label is None for label in node.live.values()), 5)

    def test_paired_summary_and_conservation(self):
        with patch.object(trial, 'SEEDS', range(4)):
            result = trial.campaign('traveller')
        self.assertEqual(result['comparisons'], 160)
        for rule, rows in result['runs'].items():
            self.assertEqual([r['seed'] for r in rows], list(range(4)))
            for row in rows:
                self.assertEqual(row['size'], row['original'] + row['fresh'] + row['junk'])
                self.assertLessEqual(row['fresh'], row['admitted'])
                self.assertLessEqual(row['admitted'], row['demand'])
                self.assertLessEqual(row['new_out'], row['out'])
        self.assertEqual(result['summary']['variety']['changes']['admitted']['ci'], [0, 0])
