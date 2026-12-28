# SPDX-License-Identifier: GPL-3.0-or-later
"""Check archived evidence independently of the campaign aggregation functions."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
from dropnet.experiments import inputs
import energy_sweep
import network_design
import validate_campaign


class StudyAuditTest(unittest.TestCase):
    def test_baseline_files_and_generator(self):
        folder = ROOT / 'fixtures' / 'baselines'
        files = json.loads((folder / 'SHA256SUMS.json').read_text())
        self.assertEqual(len(files), 92)
        for name, digest in files.items():
            raw = (folder / name).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest, name)
            if name.startswith('inputs/'):
                saved = json.loads(raw)
                messages, contacts = inputs(saved['seed'], len(saved['contacts']))
                self.assertEqual(saved['messages'], [asdict(m) for m in messages])
                self.assertEqual(saved['contacts'], [asdict(c) for c in contacts])

    def test_archived_delivery_means_and_paired_intervals(self):
        def check(values, summary, error):
            # Per-seed shares were saved with four decimals. A difference doubles that error.
            # The summary has four significant digits for means and two for half widths.
            self.assertEqual(len(values), 10)
            mean, half = summary
            self.assertAlmostEqual(mean, statistics.fmean(values), delta=error + .000051)
            self.assertAlmostEqual(half, 2.262 * statistics.stdev(values) / 10**.5,
                                   delta=2.262 * error / 3 + .05 * half + 1e-10)

        data = json.loads((ROOT / 'NETWORK_DESIGN_RESULTS.json').read_text())
        cases = data['cases']
        self.assertEqual(set(cases), {name for group in network_design.GROUPS.values() for name, _, _ in group})
        for row in cases.values():
            check(row['delivered_by_seed'], row['metrics']['delivered'], .00005)
        self.assertCountEqual([(p['case'], p['reference']) for p in data['paired']], network_design.PAIRS)
        for pair in data['paired']:
            a, b = [cases[pair[k]]['delivered_by_seed'] for k in ('case', 'reference')]
            check([x - y for x, y in zip(a, b, strict=True)], pair['difference']['delivered'], .0001)

    def test_energy_sweep_cannot_overwrite_a_previous_result(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = Path(folder) / 'table.md'
            previous.write_text('saved')
            with patch.object(sys, 'argv', ['energy_sweep.py', '--output', folder]), \
                    patch.object(energy_sweep, 'run', side_effect=AssertionError('output already exists')):
                with self.assertRaises(FileExistsError):
                    energy_sweep.main()
            self.assertEqual(previous.read_text(), 'saved')

    def test_validator_rejects_repeated_summary_or_pair_in_place_of_another(self):
        from itertools import product
        conditions = list(product((40, 100, 240), (0, .25, .75), (2048, 65536)))
        runs = [dict(contacts=c, loss=l, capacity=q, policy=p, seed=0, delivery_fraction=0,
                     delivered=0, attempted_bytes=0, total_attempted_bytes=0, bytes_per_generated=0,
                     peak_queue_bytes=0, median_latency=None, bytes_per_delivered=None, counters={},
                     total_bytes_per_generated=0, total_bytes_per_delivered=None, total_transmission_seconds=0)
                for c, l, q in conditions for p in ('direct', 'epidemic', 'inventory', 'compact')]
        from dropnet.experiments import aggregate
        for index in (0, 1):
            outputs = aggregate(runs)
            outputs[index][-1] = outputs[index][0]
            with patch.object(validate_campaign, 'load', side_effect=outputs):
                with self.assertRaises(ValueError):
                    validate_campaign.check_statistics(ROOT, runs)
