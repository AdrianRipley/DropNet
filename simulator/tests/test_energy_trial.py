# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline protocol 4 scenarios. No radio, key material or real recipients."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import energy_trial as trial


def envelope(value):
    header = bytes([trial.ENVELOPE]) + trial.commit_of(bytes([value]) * 16) + (72).to_bytes(4, 'big')
    return trial.Envelope(header + bytes(480))


class EnergyTrialTest(unittest.TestCase):
    def test_nested_opportunities_and_no_double_spending(self):
        for helpers in ('', 'fixed', 'mobile32'):
            totals = [0, 0]
            for minute in range(60):
                sparse, dense = (trial.pairs(7, minute, d, helpers) for d in (False, True))
                self.assertTrue(set(sparse) <= set(dense))
                self.assertEqual(len({n for pair in dense for n in pair}), 2 * len(dense))
                totals[0] += len(sparse)
                totals[1] += len(dense)
            self.assertEqual(totals, [100, 300] if helpers else [40, 240])

    def test_equal_network_energy_and_replay(self):
        for case in trial.CASES.values():
            row = trial.run(3, False, case)
            self.assertAlmostEqual(row['total_j'], trial.NETWORK_J)
            self.assertEqual(row['generated'], 40)
            self.assertLessEqual(row['wait_s'], 1800)
            self.assertEqual(row, trial.run(3, False, case))

    def test_failed_setup_costs_both_devices_and_no_delivery(self):
        row = trial.run(1, True, trial.CASES['base'], fail=1)
        self.assertAlmostEqual(row['connection_j'], row['attempts'] * .002)
        self.assertAlmostEqual(row['total_j'], trial.NETWORK_J)
        self.assertEqual((row['bytes'], row['delivered'], row['wait_s']), (0, 0, 1800))
        self.assertIsNone(row['median_s'])

    def test_truncated_frame_never_delivers_and_reservations_return(self):
        sender, target = (trial.Device(trial.policy.PHONE) for _ in range(2))
        sender.advance(0)
        env = envelope(1)
        sender.store(env, None)
        target.private[env.id] = bytes([1]) * 16, 600000
        used, _, _, done = trial.transfer((sender, target), (1, 0), 0, .2, 'cut')
        self.assertEqual(used, 500)
        self.assertFalse(done)
        self.assertFalse(target.delivered)
        self.assertEqual(sender.budget.reserved + target.budget.reserved, 0)
        _, _, _, done = trial.transfer((sender, target), (1, 0), 60, 65, 'full')
        self.assertTrue(done)
        self.assertIn(env.id, target.carry)
        self.assertEqual(sender.copies[env.id], 1)
        target.advance(target.delivered[env.id] + 599999)
        self.assertFalse(target.closed)
        target.advance(target.delivered[env.id] + 600000)
        self.assertNotIn(env.id, target.carry)
        trial.transfer((sender, target), (1, 0), 700, 705, 'receipt')
        self.assertIn(env.id, sender.closed)
        self.assertFalse(sender.carry)

    def test_known_offer_holds_its_reservation(self):
        device = trial.Device(replace(trial.policy.PHONE, tries=4))
        device.advance(0)
        env = envelope(1)
        device.store(env, None)
        self.assertEqual(device.room(1), 4)
        for _ in range(4):
            self.assertEqual(device.admit(env, 1), trial.KNOWN)
        self.assertFalse(device.budget.attempts)
        self.assertEqual(device.budget.reserve(0, 2), 0)
        device.budget.release(1, device.remaining)
        self.assertEqual(device.budget.reserve(0, 2), 4)

    def test_oldest_in_largest_group_and_private_refusal(self):
        device = trial.Device(replace(trial.policy.PHONE, envelopes=3))
        device.advance(0)
        for i, via in enumerate([None, 4, 4, 5]):
            self.assertTrue(device.store(envelope(i), via))
        self.assertNotIn(envelope(1).id, device.carry)
        self.assertIn(envelope(1).id, device.inventory())
        self.assertIn(envelope(0).id, device.carry)
        env = envelope(6)
        device.private[env.id] = bytes([6]) * 16, 600000
        device.room(5)
        self.assertEqual(device.admit(env, 5), trial.REFUSED)
        device.consider(env)
        self.assertIn(env.id, device.delivered)
        self.assertNotIn(env.id, device.inventory())
        self.assertEqual(device.evicted, 1)
