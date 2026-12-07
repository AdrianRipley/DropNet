# SPDX-License-Identifier: GPL-3.0-or-later
"""Compact wire v2 codecs and shared Python/Kotlin byte vectors."""
from pathlib import Path
import unittest
import uuid

from dropnet import wire
from dropnet.compact import decode_summary, encode_summary, fingerprint

HERE = Path(__file__).parent
VECTORS = HERE / 'fixtures' / 'wire_v2_vectors.txt'
ANDROID_COPY = HERE.parents[1] / 'android/core/src/test/resources/wire_v2_vectors.txt'
DATA_V1_HEX = HERE.parents[1] / 'android/core/src/test/resources/data_vector.hex'


def rows():
    for line in VECTORS.read_text(encoding='utf-8').splitlines():
        if line and not line.startswith('#'):
            yield line.split('|')


def ids_of(column):
    return [bytes.fromhex(x).decode('utf-8') for x in column.split(',')] if column else []


class SharedVectorTests(unittest.TestCase):
    def test_android_copy_is_identical(self):
        self.assertEqual(VECTORS.read_bytes(), ANDROID_COPY.read_bytes())

    def test_vectors(self):
        seen = set()
        for r in rows():
            kind, name = r[0], r[1]
            seen.add(kind)
            with self.subTest(kind=kind, name=name):
                if kind == 'data':
                    m = wire.WireMessage(*(uuid.UUID(x) for x in r[3:6]), int(r[6]), int(r[7]),
                                         bytes.fromhex(r[10]).decode('utf-8'), int(r[8]), int(r[9]))
                    frame = bytes.fromhex(r[11])
                    self.assertEqual(wire.encode_data_v2(m, r[2] == '1'), frame)
                    self.assertEqual(wire.decode_data_any(frame), m)
                elif kind == 'summary':
                    salt = int(r[2], 16)
                    tokens = [wire.fingerprint32(i, salt) for i in ids_of(r[3])]
                    self.assertEqual(sorted(t.hex() for t in set(tokens)), r[4].split(',') if r[4] else [])
                    self.assertEqual(wire.encode_summary_v2(salt, tokens).hex(), r[5])
                    s = wire.decode_summary_any(bytes.fromhex(r[5]))
                    self.assertEqual(s.salt, salt)
                    self.assertTrue(all(s.contains(i) for i in ids_of(r[3])))
                elif kind == 'digest':
                    salt, ids = int(r[2], 16), ids_of(r[3])
                    self.assertEqual(wire.encode_digest_v2(ids, salt).hex(), r[4])
                    count, s, d = wire.decode_digest_v2(bytes.fromhex(r[4]))
                    self.assertEqual((count, s, d), (len(set(ids)), salt, wire.inventory_digest(ids, salt)[1]))
                elif kind == 'fragment':
                    frame, frags = bytes.fromhex(r[5]), [bytes.fromhex(x) for x in r[6].split(',')]
                    self.assertEqual(wire.fragment(frame, int(r[3]), int(r[4]), int(r[2])), frags)
                    parts = [wire.decode_fragment(f) for f in frags]
                    self.assertTrue(all(p[0] == int(r[2]) and p[1] == int(r[3]) for p in parts))
                    self.assertEqual(b''.join(p[4] for p in parts), frame)
                else:
                    decoder = {'reject_data': wire.decode_data_any,
                               'reject_summary': wire.decode_summary_any,
                               'reject_digest': wire.decode_digest_v2,
                               'reject_fragment': wire.decode_fragment}[kind]
                    with self.assertRaises(ValueError):
                        decoder(bytes.fromhex(r[2]))
        self.assertEqual(seen, {'data', 'summary', 'digest', 'fragment', 'reject_data',
                                'reject_summary', 'reject_digest', 'reject_fragment'})


class CompatibilityTests(unittest.TestCase):
    M = wire.WireMessage(uuid.UUID('00112233-4455-6677-8899-aabbccddeeff'),
                         uuid.UUID('11111111-2222-3333-4444-555555555555'),
                         uuid.UUID('aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'), 1000, 2000, 'é\x00🙂', 1, 8)

    def test_v1_data_matches_frozen_kotlin_vector(self):
        frozen = bytes.fromhex(DATA_V1_HEX.read_text().strip())
        self.assertEqual(wire.encode_data_v1(self.M), frozen)
        self.assertEqual(wire.encode_data(self.M), frozen)  # default stays v1
        self.assertEqual(wire.decode_data_any(frozen), self.M)

    def test_v1_summary_still_decodes_via_dispatch(self):
        frame = encode_summary(5, [fingerprint('m', 5)])
        self.assertEqual(wire.decode_summary_any(frame), decode_summary(frame))

    def test_v2_token_is_prefix_of_v1_token(self):
        self.assertEqual(wire.fingerprint32('m', 9), fingerprint('m', 9)[:4])

    def test_negotiation(self):
        self.assertEqual(wire.negotiate((1, 2), (1, 2)), 2)
        self.assertEqual(wire.negotiate((1, 2), (1,)), 1)
        self.assertEqual(wire.negotiate((1, 2), None), 1)
        self.assertEqual(wire.negotiate((1, 2), (2, 9)), 2)
        with self.assertRaises(ValueError):
            wire.negotiate((1,), (2,))

    def test_varint_roundtrip_and_bounds(self):
        for v in (0, 1, 127, 128, 300, 2**35, 2**63 - 1):
            enc = wire.encode_varint(v)
            self.assertEqual(wire.decode_varint(enc, 0), (v, len(enc)))
        for bad in (-1, 2**63, True):
            with self.assertRaises(ValueError):
                wire.encode_varint(bad)
        for raw in (b'', b'\x80', b'\x80\x00', b'\xff' * 9 + b'\x01'):
            with self.assertRaises(ValueError):
                wire.decode_varint(raw, 0)

    def test_compression_only_when_smaller_and_bounded(self):
        short = wire.encode_data_v2(self.M)
        self.assertEqual(short[1], 0)
        long = wire.WireMessage(self.M.id, self.M.source, self.M.destination, 1, 2, 'ciao ' * 100)
        frame = wire.encode_data_v2(long)
        self.assertEqual(frame[1], 1)
        self.assertLess(len(frame), len(wire.encode_data_v2(long, compress=False)))
        self.assertEqual(wire.decode_data_v2(frame), long)

    def test_plan_frames_v2_mirrors_v1_schedule(self):
        self.assertEqual(wire.plan_frames_v2([], 0, 100), [])
        self.assertEqual(wire.plan_frames_v2(['m'], 0, 13), [])
        self.assertEqual([len(f) for f in wire.plan_frames_v2(['m'], 0, 14)], [14])
        twice = wire.plan_frames_v2(['m'], 0, 28)
        self.assertEqual(len(twice), 2)
        ids = [f'm{i}' for i in range(40)]
        part = wire.plan_frames_v2(ids, 1, 128)
        self.assertEqual([len(f) for f in part], [126])
        self.assertEqual(len(wire.decode_summary_v2(part[0]).tokens), 29)

    def test_fragment_limits_and_mtu(self):
        self.assertEqual(wire.value_bytes_for_mtu(23), 20)
        self.assertEqual(wire.value_bytes_for_mtu(517), 512)
        with self.assertRaises(ValueError):
            wire.fragment(b'x', 65536, 20, 2)
        with self.assertRaises(ValueError):
            wire.fragment(b'x' * 1024, 1, 12, 2)  # 7-byte chunks -> 147 > 128 fragments


if __name__ == '__main__':
    unittest.main()
