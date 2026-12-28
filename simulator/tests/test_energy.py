# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet.core import Contact, Message, Simulator, Store
from dropnet.energy import (EnergyConfig, PARAMETER_TABLE, SOURCES, discover_contacts,
                            first_detection, node_energy, parameter_table_markdown)
from dropnet.experiments import inputs, run_one


class EnergyTest(unittest.TestCase):
    def test_config_validation(self):
        for bad in (0, -0.1, 1.5, float('nan')):
            with self.assertRaises(ValueError):
                EnergyConfig(duty_cycle=bad)
        with self.assertRaises(ValueError):
            EnergyConfig(adv_interval_s=0)

    def test_parameters_documented(self):
        for name, (value, unit, how, refs) in PARAMETER_TABLE.items():
            self.assertTrue(unit and how and refs)
            self.assertTrue(all(r in SOURCES for r in refs))
            self.assertEqual(getattr(EnergyConfig(), name), value)
        self.assertIn('ESTIMATE', parameter_table_markdown())

    def test_energy_accepts_iterators_and_rejects_negative_time(self):
        self.assertEqual(node_energy([], iter('AB'), 10, EnergyConfig()),
                         node_energy([], 'AB', 10, EnergyConfig()))
        with self.assertRaises(ValueError):
            node_energy([], 'A', -1, EnergyConfig())

    def test_full_duty_is_identity(self):
        _, contacts = inputs(3, 100)
        detected, stats = discover_contacts(contacts, EnergyConfig(), 3)
        self.assertEqual(detected, contacts)
        self.assertEqual(stats['missed'], 0)

    def test_full_duty_matches_campaign_run(self):
        messages, contacts = inputs(1, 100)
        baseline = run_one(messages, contacts, 'epidemic', 1, 65536, 3600)
        detected, _ = discover_contacts(contacts, EnergyConfig(duty_cycle=1.0), 1)
        again = run_one(messages, detected, 'epidemic', 1, 65536, 3600)
        self.assertEqual(baseline, again)

    def test_detection_monotone_in_duty_and_deterministic(self):
        _, contacts = inputs(0, 240)
        counts = []
        for duty in (0.01, 0.05, 0.25, 1.0):
            a, sa = discover_contacts(contacts, EnergyConfig(duty_cycle=duty), 7)
            b, _ = discover_contacts(contacts, EnergyConfig(duty_cycle=duty), 7)
            self.assertEqual(a, b)
            counts.append(sa['detected'])
            for c in a:
                self.assertGreaterEqual(c.duration, 0)
                self.assertLessEqual(c.budget, 1024)
        self.assertEqual(counts, sorted(counts))
        self.assertLess(counts[0], counts[-1])

    def test_detection_inside_encounter(self):
        import random
        rng = random.Random(0)
        cfg = EnergyConfig(duty_cycle=0.1, scan_interval_s=2, adv_interval_s=0.1)
        for _ in range(500):
            t = first_detection(5.0, 13.0, cfg, rng)
            self.assertTrue(t is None or 5.0 <= t <= 13.0)

    def test_scan_too_sparse_never_detects_short_encounter(self):
        import random
        cfg = EnergyConfig(duty_cycle=0.01, scan_interval_s=100, adv_interval_s=1)
        hits = sum(first_detection(0, 1, cfg, random.Random(i)) is not None for i in range(200))
        self.assertLess(hits, 20)

    def test_impossible_detection_window_is_rejected(self):
        import random
        with self.assertRaises(ValueError):
            first_detection(0, float('nan'), EnergyConfig(), random.Random(1))
        with self.assertRaises(ValueError):
            EnergyConfig(duty_cycle=1e-300, scan_interval_s=1e-200)

    def test_node_energy_accounting(self):
        with tempfile.TemporaryDirectory() as tmp:
            stores = {n: Store(Path(tmp) / f'{n}.sqlite', n) for n in 'AB'}
            try:
                sim = Simulator(stores, 'epidemic', trace=True)
                msg = Message('m', 'A', 'B', 0, 100, 'hello')
                sim.run([msg], [Contact(1, 'A', 'B', 10, 1000, 10000)], 100)
                cfg = EnergyConfig(duty_cycle=0.5, scan_power_w=1, adv_interval_s=1,
                                   adv_event_j=0.01, connection_setup_j=2,
                                   tx_j_per_byte=0.001, rx_j_per_byte=0.002)
                e = node_energy(sim.trace, ['A', 'B'], 100, cfg)
            finally:
                for s in stores.values():
                    s.close()
        self.assertAlmostEqual(e['A']['scan_j'], 50)
        self.assertAlmostEqual(e['A']['adv_j'], 1)
        self.assertEqual(e['A']['connection_j'], 2)
        self.assertAlmostEqual(e['A']['tx_j'], msg.size * 0.001)
        self.assertAlmostEqual(e['B']['rx_j'], msg.size * 0.002)
        self.assertEqual(e['B']['tx_j'], 0)
        self.assertAlmostEqual(e['A']['total_j'], 50 + 1 + 2 + msg.size * 0.001)
        with self.assertRaises(ValueError):
            node_energy(None, ['A'], 1, cfg)


if __name__ == '__main__':
    unittest.main()
