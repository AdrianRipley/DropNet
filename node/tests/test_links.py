# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire examples and reconnect policy, without Bluetooth."""
import pathlib
import unittest

from dropnet_node.api import Outcome
from dropnet_node.links.framing import Framing
from dropnet_node.links.pauses import ReconnectPause


class ValuesTest(unittest.TestCase):
    def test_vectors(self):
        path = pathlib.Path(__file__).resolve().parents[2] / 'protocol/vectors/values.txt'
        sections = path.read_text().split('[values of ')[1:]
        self.assertEqual(len(sections), 3)
        for section in sections:
            codec = Framing(int(section.split()[0]) + 3)
            frames, values = [], []
            for line in section.splitlines()[1:]:
                if line:
                    key, data = line.split('=')
                    (values if key == 'value' else frames).append(bytes.fromhex(data))
            self.assertEqual([v for frame in frames for v in codec.split(frame)], values)
            self.assertEqual([f for v in values if (f := codec.feed(v))], frames)

    def test_wrap_and_independent_directions(self):
        codec = Framing(517)
        self.assertEqual([len(v) for v in codec.split(bytes(1024))], [512, 512, 3])
        for i in range(259):
            self.assertEqual(codec.feed(bytes([128 + i % 128, i % 256])), bytes([i % 256]))
            self.assertEqual(codec.split(b'x')[0][0], 128 + (i + 3) % 128)

    def test_values_never_exceed_512_bytes(self):
        self.assertEqual([len(v) for v in Framing(527).split(bytes(1000))], [512, 490])

    def test_invalid(self):
        for value in (b'', b'\x80', b'\x81x', b'\x80' + bytes(512)):
            self.assertRaises(ValueError, Framing(23).feed, value)
        for frame in (b'', bytes(1025)):
            self.assertRaises(ValueError, Framing(23).split, frame)
        self.assertEqual(Framing(23).feed(b'\x80' + bytes(511)), bytes(511))
        codec = Framing(517)
        codec.feed(bytes(512))
        codec.feed(b'\x01' + bytes(511))
        self.assertRaises(ValueError, codec.feed, b'\x82xxx')
        codec = Framing(23)
        codec.feed(b'\x80x')
        self.assertRaises(ValueError, codec.feed, b'\x80x')


class PauseTest(unittest.TestCase):
    def test_idle_uses_visibility_and_start_revision(self):
        p = ReconnectPause()
        for hidden, seconds in [(True, 300), (False, 900)]:
            self.assertEqual(p.record('a', 50, 1, Outcome.IDLE, 2, hidden), seconds + 2)
            self.assertTrue(p.blocked('a', seconds + 51, 1))
            self.assertFalse(p.blocked('a', seconds + 52, 1))
            self.assertTrue(p.blocked('a', 61, 2))
            self.assertFalse(p.blocked('a', 62, 2))
            self.assertFalse(p.blocked('b', 60, 1))

    def test_failures_ignore_revisions_and_reset_after_success(self):
        p = ReconnectPause()
        for i, seconds in enumerate([10, 20, 40, 80, 160, 300, 300]):
            self.assertEqual(p.record('a', 0, i, Outcome.FAILED, 3), seconds + 3)
            self.assertTrue(p.blocked('a', seconds + 2, i + 1))
            self.assertFalse(p.blocked('a', seconds + 3, i))
        self.assertEqual(p.record('a', 0, 7, Outcome.MOVED, 1), 11)
        self.assertFalse(p.blocked('a', 11, 7))
        self.assertEqual(p.record('a', 11, 7, Outcome.FAILED), 10)
        p.record('a', 21, 7, Outcome.IDLE)
        self.assertEqual(p.record('a', 921, 7, Outcome.FAILED), 10)

    def test_expired_before_oldest(self):
        p = ReconnectPause()
        for i in range(128):
            p.record(i, 0, 0, Outcome.MOVED if i == 42 else Outcome.IDLE)
        p.record(128, 10, 0, Outcome.MOVED)
        self.assertTrue(p.blocked(0, 10, 0))
        self.assertNotIn(42, p._states)

    def test_bounded(self):
        p = ReconnectPause()
        for i in range(129):
            p.record(i, 0, 0, Outcome.IDLE)
        self.assertFalse(p.blocked(0, 0, 0))
        self.assertTrue(p.blocked(1, 0, 0))
