# SPDX-License-Identifier: GPL-3.0-or-later
"""Reproducibility and policy boundaries for the optional protocol 4 study."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import energy_trial as base
import policy_trial as trial


def item(i, large=False):
    secret = bytes([i]) * 16
    header = bytes([base.ENVELOPE]) + base.commit_of(secret) + (72).to_bytes(4, 'big')
    return base.Envelope(header + bytes(992 if large else 480)), secret


class PolicyTrialTest(unittest.TestCase):
    def test_paired_stars_and_visits(self):
        counts = [0, 0, 0]
        for minute in range(60):
            sparse, medium, dense = (trial.groups(32, minute, d, '', False) for d in trial.DENSITIES)
            self.assertEqual(sparse, medium[:len(sparse)])
            self.assertEqual(medium, dense[:len(medium)])
            for i, groups in enumerate((sparse, medium, dense)):
                counts[i] += len(groups)
            fixed, mobile = (trial.groups(32, minute, 'dense', kind, True) for kind in ('fixed', 'mobile'))
            for groups in (fixed, mobile):
                participants = sum(groups, ())
                self.assertEqual(len(participants), len(set(participants)))
                self.assertEqual(sorted(participants), sorted(sum(fixed, ())))
                self.assertEqual(groups[:len(dense)], dense)
        self.assertEqual(counts, [40, 120, 240])

    def test_adaptive_period_and_advertiser_are_local(self):
        node = trial.Node('android', trial.Rule(scan='adaptive'))
        self.assertEqual(node.schedule(0), (10, .25))
        node.seen = 22
        self.assertEqual(node.schedule(60), (7.5, .25))
        self.assertEqual(node.schedule(180), (10, .25))
        node.advance(180000)
        node.store(item(2)[0], 4)
        self.assertEqual(node.schedule(180), (7.5, .25))
        node.useful = 260
        self.assertEqual(node.schedule(360), (7.5, .25))
        mains = trial.Node('pc', trial.EXPLORE['mixed_adaptive'])
        self.assertEqual(mains.schedule(0), (10, .5))
        mains.seen = 10
        self.assertEqual(mains.schedule(60), (8, .25))
        # A scanner cannot observe before the peer advertises, or outside its own window.
        self.assertEqual(trial.detect((10, .5, 0), (.25, .2), 5), .2)
        self.assertIsNone(trial.detect((10, .5, 1), (.5, .2), .9))

    def test_choice_pays_wait_and_cannot_see_late_peers(self):
        node = trial.Node('apple', trial.Rule(fair=True))
        node.tried[2] = 45
        self.assertEqual(node.pick([(60, 2), (60.3, 3)]), (60.3, 3))
        self.assertEqual(node.pick([(60, 2), (60.51, 3)]), (60.5, 2))
        node.pause.record(3, 59, 0, base.Outcome.IDLE)
        self.assertEqual(node.pick([(60, 2), (60.3, 3)]), (60.5, 2))
        node.record(2, 70, 0, base.Outcome.IDLE, 0)
        self.assertTrue(node.pause.blocked(2, 371, 0))
        fast = trial.Node('apple', trial.Rule(retry=True))
        fast.record(2, 70, 0, base.Outcome.IDLE, 0)
        self.assertFalse(fast.pause.blocked(2, 371, 0))
        self.assertTrue(fast.pause.blocked(2, 79, 1))

    def test_offer_order_and_eligible_victim(self):
        node = trial.Node('android', trial.Rule(first='small', newest=True, slots=3))
        node.advance(0)
        for i, label in enumerate([None, 2, 2, 3]):
            self.assertTrue(node.store(item(i, not i)[0], label))
        self.assertIn(item(2)[0].id, node.inv)
        self.assertNotIn(item(2)[0].id, node.carry)
        node.rng = base.random.Random(3)
        offers = node.choose(node.inv, 3)
        self.assertEqual(len(offers), 3)
        self.assertEqual(offers[-1], item(0, True)[0].id)

    def test_cut_one_data_first_and_delayed_receipt(self):
        for later in (False, True):
            a, b = [trial.Node('apple', trial.Rule(later=later)) for _ in range(2)]
            a.advance(0)
            data, secret = item(1)
            a.store(data, None)
            b.private[data.id] = secret, 600000
            for i in range(2, 14):
                env, token = item(i)
                a.learn(env.receipt(token), None)
            used, _, _, done = base.transfer((a, b), (1, 0), 0, .32, 'order', trial.Link)
            self.assertEqual((used, done), (800, False))
            self.assertEqual(len(b.closed), 0 if later else 12)
            self.assertEqual(bool(b.delivered), later)
            base.transfer((a, b), (1, 0), 60, 65, 'resume', trial.Link)
            self.assertEqual(len(b.closed), 12)
            self.assertIn(data.id, b.due)

    def test_equal_joules_replay_and_adversaries(self):
        for rule in (trial.Rule(), trial.Rule(mains=True, carrier='mobile', cap=8, scan='adaptive')):
            row = trial.run(52, 'dense', .2, rule, True)
            self.assertAlmostEqual(row['total_j'], trial.NETWORK_J)
            self.assertGreater(row['flood_stored'], 0)
            self.assertGreater(row['sink_bytes'], 0)
            self.assertEqual(row, trial.run(52, 'dense', .2, rule, True))
            failed = trial.run(52, 'sparse', 1, rule, False)
            self.assertEqual(failed['delivered'], 0)
            self.assertAlmostEqual(failed['total_j'], trial.NETWORK_J)
            self.assertAlmostEqual(failed['connection_j'], failed['attempts'] * .002)

    def test_limit_both_directions_even_when_other_side_ignores_local_policy(self):
        nodes = trial.network(5, trial.Rule(bounded=True), True)
        victim, flood, sink = (nodes[i] for i in (0, 22, 23))
        for i in range(10):
            victim.advance(0)
            victim.store(item(i)[0], None)
        base.transfer((victim, flood), (22, 0), 0, 10, 'first', trial.Link)
        self.assertEqual(len(victim.admissions), 4)
        base.transfer((victim, sink), (23, 0), 60, 70, 'second', trial.Link)
        self.assertEqual(len(sink.budget.attempts), 4)
        self.assertEqual(len(sink.inv), 0)
        self.assertTrue(all(not node.budget.reserved for node in nodes.values()))

    def test_disjoint_seeds_and_adjustment(self):
        self.assertFalse(set(trial.SEEDS['explore']) & set(trial.SEEDS['confirm']))
        self.assertAlmostEqual(trial.critical(30, 1), 2.045229642, places=7)
        self.assertAlmostEqual(trial.critical(30, 5), 2.756386, places=6)
        with self.assertRaises(ValueError):
            trial.paired([dict(seed=1)], [dict(seed=2)], 'delivery_pct', 3)
        duplicate = [dict(seed=1, score=1)] * 2
        with self.assertRaises(ValueError):
            trial.paired(duplicate, duplicate, 'score', 3)

    def test_helpers_cannot_change_attacker_phase_or_power(self):
        schedules = []
        for rule in (trial.Rule(), trial.MIX):
            nodes = trial.network(5, rule, True)
            power = trial.budgets(nodes)
            self.assertAlmostEqual(sum(power.values()) * 3600, trial.NETWORK_J)
            schedules.append([trial.radio(nodes[i], power[i], 100, trial.phases(5, 100)[i]) for i in (22, 23)])
        self.assertEqual(*schedules)

    def test_confirmation_family_counts_every_metric_and_pair(self):
        def result(seed, density, fail, rule, hostile):
            change = 1 if rule == trial.Rule() else seed
            return dict(seed=seed, **dict.fromkeys(trial.METRICS, change))

        with patch.object(trial, 'run', result):
            report = trial.campaign('confirm', .2, True)
        size = len(report['rules']) - 1
        self.assertEqual(report['comparisons'], size * 3 * 2 * (3 + 5))
        self.assertLess(size, len(trial.EXPLORE) - 1)
        self.assertGreater(report['critical'], 3)
        changes = report['summary']['dense']['bounded']['changes']
        self.assertEqual(changes['delivery_pct']['delta'], sum(report['seeds']) / len(report['seeds']) - 1)
