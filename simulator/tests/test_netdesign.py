# SPDX-License-Identifier: GPL-3.0-or-later
"""Small cases with answers worked out by hand, for the network design model."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet.netdesign import ACK_BYTES, CONTROL_BYTES, Design, Node, bits, simulate, summary_bytes
from dropnet.town import DAY, HOUR, Scenario, build

EXACT = dict(fail=0.0, jitter=0.0, scan_active=(5.0, 5.0), scan_idle=(5.0, 5.0))


def run(stays, messages, horizon=6 * DAY, ios=None, app_open=None, phones=None, **rules):
    phones = len(stays) if phones is None else phones
    town = Scenario(horizon, stays, messages, phones, ios or [1.0] * phones, app_open or [[] for _ in range(phones)],
                    (0.0, horizon))
    trace = {}
    metrics = simulate(town, Design(**{**EXACT, **rules}), 0, trace)
    return metrics, trace


# 0 meets 1 at place 0, later 1 meets 2 at place 1.
LINE = [[(0, 1000, 0)], [(0, 1000, 0), (2000, 3000, 1)], [(2000, 3000, 1)]]


class NetworkDesignTest(unittest.TestCase):
    def test_two_hop_delivery_time_and_bytes(self):
        metrics, trace = run(LINE, [(0.0, 0, 2, 262)], horizon=4000)
        # Found after 5 s, 3 s to connect, then control, a one-ID summary and the message at 5 kB/s.
        control, listing, frame = 2 * CONTROL_BYTES, 4 + 17, 262 + ACK_BYTES
        self.assertAlmostEqual(trace['delivered'][0], 2005 + 3 + (control + listing + frame) / 5000)
        self.assertEqual(trace['hops'][0], 2)
        node_days = 3 * 4000 / DAY
        self.assertAlmostEqual(metrics['copies'] * node_days, 2)
        self.assertAlmostEqual(metrics['data_kb'] * node_days, 2 * frame / 1000)

    def test_direct_only_needs_a_meeting(self):
        self.assertEqual(run(LINE, [(0.0, 0, 2, 262)], horizon=4000, relay=False)[1]['delivered'], {})
        self.assertIn(0, run(LINE, [(0.0, 0, 1, 262)], horizon=4000, relay=False)[1]['delivered'])

    def test_hop_limit_stops_the_copy(self):
        self.assertEqual(run(LINE, [(0.0, 0, 2, 262)], horizon=4000, hop_limit=1)[1]['delivered'], {})
        self.assertIn(0, run(LINE, [(0.0, 0, 2, 262)], horizon=4000, hop_limit=None)[1]['delivered'])

    def test_relay_shelf_life_and_expiry(self):
        def later(hours):
            return [[(0, 1000, 0)], [(0, 1000, 0), (hours * HOUR, hours * HOUR + 1000, 1)], [(hours * HOUR, hours * HOUR + 1000, 1)]]
        self.assertIn(0, run(later(47), [(0.0, 0, 2, 262)])[1]['delivered'])
        self.assertNotIn(0, run(later(49), [(0.0, 0, 2, 262)])[1]['delivered'])

        def direct(hours):
            return [[(hours * HOUR, hours * HOUR + 1000, 0)]] * 2
        self.assertIn(0, run(direct(71), [(0.0, 0, 1, 262)])[1]['delivered'])
        self.assertNotIn(0, run(direct(73), [(0.0, 0, 1, 262)])[1]['delivered'])

    def test_receipt_cleans_blocks_and_informs(self):
        # 0 writes to 2: meets relay 1, then 2; 2 meets 1; 1 meets newcomer 3; 2 meets 0 again.
        stays = [[(0, 1000, 0), (2000, 2500, 1), (8000, 9000, 4)], [(0, 1000, 0), (4000, 5000, 2), (6000, 7000, 3)],
                 [(2000, 2500, 1), (4000, 5000, 2), (8000, 9000, 4)], [(6000, 7000, 3)]]
        message = [(0.0, 0, 2, 262)]
        metrics, trace = run(stays, message, horizon=10000, hidden=True, receipts=(600, 600))
        self.assertAlmostEqual(metrics['copies'] * 4 * 10000 / DAY, 2)     # never offered to 3
        self.assertEqual(trace['held'], [[], [], [], []])
        self.assertEqual(trace['informed'], {0: 8005.0})
        metrics, trace = run(stays, message, horizon=10000, hidden=True)
        self.assertAlmostEqual(metrics['copies'] * 4 * 10000 / DAY, 3)
        self.assertEqual(trace['held'], [[0], [0], [0], [0]])
        self.assertEqual(trace['informed'], {})

    def test_receipt_works_with_visible_recipient(self):
        stays = [[(0, 5000, 0)]] * 2
        _, trace = run(stays, [(0.0, 0, 1, 262)], horizon=5000, receipts=(600, 600))
        self.assertEqual(trace['held'], [[], []])
        # Emitted 600 s after the first link; idle pauses never exceed five minutes.
        self.assertTrue(605 <= trace['informed'][0] <= 605 + 300 + 20)

    def test_hidden_recipient_keeps_carrying(self):
        stays = [[(0, 1000, 0)], [(0, 1000, 0), (2000, 3000, 1)], [(2000, 3000, 1)]]
        message = [(0.0, 0, 1, 262)]
        self.assertEqual(run(stays, message, horizon=4000)[1]['held'], [[0], [], []])
        self.assertEqual(run(stays, message, horizon=4000, hidden=True)[1]['held'], [[0], [0], [0]])

    def test_encounter_and_window_quotas(self):
        # 0 wrote 200 messages. One short encounter stores 32; own copies are offered even when refused.
        messages = [(float(i) / 1000, 0, 2, 262) for i in range(200)]
        stays = [[(1, 25, 0)], [(1, 25, 0)], []]
        metrics, trace = run(stays, messages, horizon=1000)
        self.assertEqual(len(trace['held'][1]), 32)
        self.assertAlmostEqual(metrics['copies'] * 3 * 1000 / DAY, 56)
        # Staying together, the ten-minute window lets 128 through; 72 more wait for the next window.
        stays = [[(1, 500, 0)], [(1, 500, 0)], []]
        self.assertEqual(len(run(stays, messages, horizon=1000)[1]['held'][1]), 128)
        stays = [[(1, 1900, 0)], [(1, 1900, 0)], []]
        self.assertEqual(len(run(stays, messages, horizon=2000)[1]['held'][1]), 200)

    def test_window_reserve_per_neighbour(self):
        node = Node(512, 1024)
        node.window, node.used, node.by = 0.0, 128, {1: 128}
        self.assertEqual((node.quota(1.0, 1), node.quota(1.0, 2)), (0, 8))
        node.by[2] = 5
        self.assertEqual(node.quota(1.0, 2), 3)
        node.used = 510
        self.assertEqual(node.quota(1.0, 3), 2)
        self.assertEqual(node.quota(600.0, 1), 128)

    def fill(self, cap, copies):
        node = Node(cap, 2 * cap)
        for i, via, at in copies:
            self.assertTrue(node.store(i, via, 1, 1, at))
            node.have |= 1 << i
        return node

    def test_eviction_is_fair_and_waits_two_hours(self):
        node = self.fill(3, [(5, 1, 0), (4, 1, 10), (6, 1, 20)])
        self.assertTrue(node.store(7, 2, 1, 1, 30))              # neighbour 1 holds most: its soonest expiry goes
        self.assertEqual(sorted(node.info), [5, 6, 7])
        node = self.fill(2, [(1, 1, 0), (2, 2, 10)])
        self.assertFalse(node.store(3, 3, 1, 1, 2 * HOUR - 1))
        self.assertTrue(node.store(3, 3, 1, 1, 2 * HOUR))        # the oldest had its two hours
        self.assertEqual(sorted(node.info), [2, 3])
        self.assertFalse(node.store(4, 4, 1, 1, 2 * HOUR))

    def test_own_messages_are_never_evicted(self):
        node = self.fill(2, [(1, 1, 0), (2, 2, 0)])
        self.assertTrue(node.create(3, 5.0))
        self.assertTrue(node.create(4, 6.0))
        self.assertEqual(sorted(node.info), [3, 4])
        self.assertFalse(node.create(5, 7.0))
        self.assertFalse(node.store(6, 1, 1, 1, 9 * HOUR))

    def test_memory_forgets_the_oldest_id(self):
        node = Node(1, 2)
        node.remember([0, 1], 0)
        node.remember([2], 0)
        self.assertEqual(bits(node.known), [1, 2])

    def test_pocket_iphones_need_another_kind_of_node(self):
        message = [(0.0, 0, 1, 262)]
        stays = [[(0, 1000, 0)]] * 2
        iphones = [0.0, 0.0]
        self.assertEqual(run(stays, message, horizon=2000, ios=iphones)[1]['delivered'].keys(), {0})
        self.assertEqual(run_ios(stays, message, iphones, [[], []]), {})
        self.assertEqual(set(run_ios(stays, message, iphones, [[], [(300.0, 480.0)]])), {0})
        self.assertEqual(set(run_ios(stays, message, [0.0, 1.0], [[], []])), {0})
        self.assertEqual(set(run_ios(stays + [[(0, 2000, 0)]], message, iphones, [[], []])), {0})   # fixed node

    def test_fixed_node_bridges_different_hours(self):
        stays = [[(0, 1000, 0)], [(5000, 6000, 0)]]
        self.assertEqual(run(stays, [(0.0, 0, 1, 262)], horizon=8000)[1]['delivered'], {})
        self.assertIn(0, run(stays + [[(0, 8000, 0)]], [(0.0, 0, 1, 262)], horizon=8000, phones=2)[1]['delivered'])

    def test_helpers(self):
        self.assertEqual((summary_bytes(0), summary_bytes(253), summary_bytes(254)), (0, 1029, 1050))
        for ids in ([], [0], [3, 64, 700], list(range(0, 900, 7))):
            self.assertEqual(bits(sum(1 << i for i in ids)), ids)

    def test_expiry_at_completion_and_end_of_observation(self):
        late = [[(72 * HOUR - 7, 72 * HOUR + 100, 0)]] * 2
        self.assertFalse(run(late, [(0, 0, 1, 262)])[1]['delivered'])
        early = [[(0, 100, 0)]] * 2
        self.assertFalse(run(early, [(0, 0, 1, 262)], horizon=7)[1]['delivered'])

    def test_torn_handshake_only_charges_transmitted_bytes(self):
        # Five seconds to detect, three to connect, then exactly 50 bytes left.
        metrics, trace = run([[(0, 8.5, 0)]] * 2, [(0, 0, 1, 262)], horizon=10, rate=100)
        self.assertFalse(trace['delivered'])
        self.assertAlmostEqual(metrics['total_kb'] * 1000 * 20 / DAY, 50)

    def test_expiry_frees_space_before_creation_even_when_alone(self):
        _, trace = run([[], []], [(0, 0, 1, 262), (72 * HOUR + 1, 0, 1, 262)],
                       horizon=72 * HOUR + 2, queue=1)
        self.assertEqual(trace['held'][0], [1])

    def test_expired_ids_do_not_consume_dedup_space(self):
        node = Node(1, 1)
        node.remember([0], 0)
        node.remember([1], 1)
        self.assertEqual(bits(node.known), [1])

    def test_invalid_generator_and_scan_parameters(self):
        for kwargs in (dict(rate=0), dict(rate=float('nan')), dict(days=0)):
            with self.assertRaises(ValueError):
                build(4, 1, **kwargs)
        for kwargs in (dict(fail=1.1), dict(rate=0), dict(scan_active=(0, 0)), dict(memory=0),
                       dict(receipts=()), dict(scan_idle=None)):
            with self.assertRaises(ValueError):
                Design(**kwargs)

    def test_receipt_waits_for_delivery_plus_configured_delay(self):
        stays = [[(0, 15, 0), (601, 615, 1)]] * 2
        _, trace = run(stays, [(0, 0, 1, 262)], horizon=700, hidden=True, receipts=(600, 600))
        # The second contact starts at 606. The earliest publication is after 608.
        self.assertFalse(trace['informed'])

    def test_stays_cannot_overlap_or_go_backwards(self):
        for bad in ([(0, 100, 0), (50, 200, 1)], [(5, 0, 0)], [(float('nan'), 5, 0)]):
            with self.assertRaises(ValueError):
                run([bad, []], [], horizon=300)

    def test_town_rejects_unrepresentable_load_or_helper_count(self):
        for options in (dict(rate=1e-323), dict(fixed=100)):
            with self.assertRaises(ValueError):
                build(2, 1, **options)

    def test_receipt_in_flight_at_expiry_does_not_inform(self):
        first = 72 * HOUR - 7
        stays = [[(0, 15, 0), (first, first + 100, 1)]] * 2
        _, trace = run(stays, [(0, 0, 1, 262)], horizon=4 * DAY, hidden=True, receipts=(600, 600))
        self.assertIn(0, trace['delivered'])
        self.assertFalse(trace['receipt_arrivals'])

    def test_pending_mask_cannot_forward_on_an_overlapping_link(self):
        node = Node(1, 1)
        node.inflight = [(4.5, 1), (6.0, 2)]
        self.assertEqual(node.available(7, 4), 4)
        self.assertEqual(node.available(7, 4.5), 5)
        self.assertEqual(node.available(7, 6), 7)

    def test_replay_preserves_published_timing_only_on_request(self):
        stays = [[(72 * HOUR - 7, 72 * HOUR + 100, 0)]] * 2
        town = Scenario(4 * DAY, stays, [(0, 0, 1, 262)], 2)
        self.assertEqual(simulate(town, Design(**EXACT), replay=True)['delivered'], 1)
        self.assertEqual(simulate(town, Design(**EXACT))['delivered'], 0)

    def test_same_seed_same_result_and_paired_movements(self):
        a, b, busy = build(60, 5), build(60, 5, fixed=3), build(60, 5, rate=8.0)
        self.assertEqual((a.stays, a.messages), (b.stays[:60], b.messages))
        self.assertEqual(a.stays, busy.stays)
        self.assertNotEqual(a.stays, build(60, 6).stays)
        for stays in a.stays:
            for (_, end, _), (start, _, _) in zip(stays, stays[1:]):
                self.assertLessEqual(end, start)
        share = sum(e - s for each in a.app_open for s, e in each) / (60 * a.horizon)
        self.assertAlmostEqual(share, 0.05, places=3)
        small = build(20, 1, days=2, measure=(0.0, DAY))
        self.assertEqual(simulate(small, seed=1), simulate(small, seed=1))


def run_ios(stays, message, ranks, app_open):
    town = Scenario(2000, stays, message, 2, ranks, app_open, (0.0, 2000))
    trace = {}
    simulate(town, Design(**EXACT, ios=0.5), 0, trace)
    return trace['delivered']


if __name__ == '__main__':
    unittest.main()
