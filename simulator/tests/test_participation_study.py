# SPDX-License-Identifier: GPL-3.0-or-later
"""The participation study: its saved results, its tables and the cases behind them."""
from math import inf
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
import participation_study as study
import network_design as design


class ParticipationStudyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.published = study.load(study.RESULTS)

    def test_every_case_was_run_in_ten_towns(self):
        cases = {(kind, value, seed) for rows in study.TABLES.values() for kind, value, _ in rows for seed in range(10)}
        self.assertEqual(set(self.published), cases)
        self.assertEqual(len(study.RESULTS.read_text().splitlines()), len(cases))
        self.assertEqual({row['messages'] for row in self.published.values()}, {120})

    def test_tables_of_the_study_come_from_the_results(self):
        self.assertIn('\n'.join(study.tables(self.published)), (ROOT / 'PARTICIPATION_STUDY.md').read_text())

    def test_differences_require_the_same_seed_ids(self):
        rows = self.published.copy()
        rows['share', 10, 11] = {**rows.pop(('share', 10, 1)), 'seed': 11}
        with self.assertRaises(ValueError):
            study.tables(rows)

    def test_no_single_seed_interval_and_no_twenty_seed_limit(self):
        self.assertIsNone(design.interval([1])[1])
        self.assertNotIn('±', study.spread([3], 'h'))
        self.assertGreater(design.interval(range(30))[1], 0)
        self.assertIn('±', study.spread(range(30), 'h'))

    def test_report_does_not_target_the_public_archive(self):
        self.assertNotEqual(design.RESULTS, ROOT / 'NETWORK_DESIGN_RESULTS.json')

    def test_published_runs_can_be_repeated(self):
        for case in (('share', 10, 0), ('share', 20, 1), ('writing', 20, 2)):
            with self.subTest(case=case):
                self.assertTrue(study.same(study.execute(*case), self.published[case]))

    def test_if_nobody_carries_the_other_phones_make_no_difference(self):
        few, everybody = study.execute('direct', 10, 0), self.published['direct', 100, 0]
        self.assertEqual((few['people'], everybody['people']), (40, 400))
        self.assertTrue(study.same({**few, 'value': 100, 'people': 400}, everybody))

    def test_median_needs_more_than_half_of_the_messages(self):
        self.assertIsNone(study.median([inf] * 60 + [5.0] * 60))
        self.assertEqual(study.median([inf] * 59 + [5.0] * 60 + [7.0]), 7.0)

    def test_groups_grow_around_the_same_correspondents_and_messages(self):
        smaller, measured = set(), study.prepare(3)[2]
        correspondents = {person for message in measured for person in message[1:3]}
        for value in (10, 20, 30, 50, 75, 100):
            case, active, messages = study.scene('share', value, 3)
            self.assertEqual((messages, case.messages), (measured, measured))
            self.assertEqual(len(active), 4 * value)
            self.assertTrue(correspondents | smaller <= active)
            self.assertEqual([person for person, stays in enumerate(case.stays) if stays], sorted(active))
            smaller = active

    def test_silent_phones_stop_at_the_midnight_after_the_writing_but_never_a_recipient(self):
        everybody, met = study.scene('loss-random', 0, 4)[0].stays, {}
        for kind in ('loss-random', 'loss-busiest'):
            case, active, messages = study.scene(kind, 50, 4)
            silent = {person for person, stays in enumerate(case.stays) if stays != everybody[person]}
            recipients = {recipient for _, _, recipient, _ in messages}
            self.assertEqual((len(silent), len(active)), (200, 400))
            self.assertFalse(silent & recipients)
            self.assertTrue(all(written < study.MIDNIGHT for written, *_ in messages))
            for person in silent:
                self.assertEqual(case.stays[person], [(start, min(end, study.MIDNIGHT), place)
                                                      for start, end, place in everybody[person] if start < study.MIDNIGHT])
            company = study.company(everybody)
            met[kind] = min(company[p] for p in silent), max(company[p] for p in active - silent - recipients)
        self.assertGreaterEqual(*met['loss-busiest'])
        self.assertLess(*met['loss-random'])

    def test_company_counts_different_people_in_the_same_place_at_the_same_time(self):
        stays = [[(0, 10, 'bar'), (20, 30, 'shop')], [(5, 15, 'bar'), (25, 26, 'shop')], [(10, 12, 'bar')], [(0, 99, 'home')]]
        self.assertEqual(study.company(stays), [1, 2, 1, 0])


if __name__ == '__main__':
    unittest.main()
