# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire v3 sealed messages: shared Kotlin/Python vectors and rejection cases.

Skipped when the optional `cryptography` package (with HPKE) is not installed;
the simulator itself never needs it.
"""
from dataclasses import replace
from pathlib import Path
import hashlib
import unittest
import uuid

try:
    from dropnet import sealed
except ImportError:  # optional dependency
    sealed = None

HERE = Path(__file__).parent
VECTORS = HERE / 'fixtures' / 'sealed_v3_vectors.txt'
ANDROID_COPY = HERE.parents[1] / 'android/core/src/test/resources/sealed_v3_vectors.txt'
NOW = 1_765_300_000_000


def key(label):
    return hashlib.sha256(b'DropNet test vector ' + label.encode()).digest()


def vectors():
    return dict(line.split('=', 1) for line in VECTORS.read_text(encoding='utf-8').splitlines()
                if line and not line.startswith('#'))


@unittest.skipIf(sealed is None, 'cryptography with HPKE not installed')
class SealedTests(unittest.TestCase):
    def setUp(self):
        self.alice = sealed.LocalIdentity(key('alice ed'), key('alice x'))
        self.bob = sealed.LocalIdentity(key('bob ed'), key('bob x'))
        self.mallory = sealed.LocalIdentity(key('mallory ed'), key('mallory x'))

    def pins(self, *ids):
        table = {i.public.routing_id: i.public for i in ids}
        return table.get

    def reason(self, fn):
        with self.assertRaises(sealed.Rejected) as ctx:
            fn()
        return ctx.exception.reason

    def test_android_copy_is_identical(self):
        self.assertEqual(VECTORS.read_bytes(), ANDROID_COPY.read_bytes())

    def test_identity_vectors(self):
        v = vectors()
        self.assertEqual(v['alice_fingerprint'], self.alice.public.fingerprint.hex())
        self.assertEqual(v['bob_fingerprint'], self.bob.public.fingerprint.hex())
        self.assertEqual(v['alice_contact_code'], self.alice.public.contact_code())
        self.assertEqual(v['alice_safety_number'], self.alice.public.safety_number())
        self.assertEqual(sealed.PublicIdentity.parse(v['alice_contact_code']), self.alice.public)

    def test_kotlin_to_python(self):
        v = vectors()
        frame = sealed.decode_frame(bytes.fromhex(v['k2p_frame']))
        self.assertEqual(frame.encode().hex(), v['k2p_frame'])
        self.assertEqual(str(frame.id), v['k2p_id'])
        self.assertEqual((frame.created, frame.ttl, frame.hop_limit), (int(v['k2p_created']), int(v['k2p_ttl']),
                                                                        int(v['k2p_hop_limit'])))
        sender, text = sealed.open_frame(frame, self.bob, frame.created, self.pins(self.alice))
        self.assertEqual(sender, self.alice.public.routing_id)
        self.assertEqual(text, bytes.fromhex(v['k2p_text']).decode('utf-8'))

    def test_python_to_kotlin_vector_opens_here_too(self):
        v = vectors()
        frame = sealed.decode_frame(bytes.fromhex(v['p2k_frame']))
        self.assertEqual(sealed.open_frame(frame, self.alice, frame.created, self.pins(self.bob))[1],
                         bytes.fromhex(v['p2k_text']).decode('utf-8'))

    def seal(self, text='ciao', **kw):
        args = dict(created=NOW, ttl=3_600_000, hop_limit=8)
        args.update(kw)
        return sealed.seal(self.alice, self.bob.public, uuid.uuid4(), args['created'], args['ttl'],
                           args['hop_limit'], text)

    def test_round_trip_buckets(self):
        for length, bucket in ((0, 128), (46, 128), (47, 256), (175, 464), (382, 464)):
            frame = self.seal('a' * length)
            self.assertEqual(len(frame.body), 32 + bucket + 16)
            decoded = sealed.decode_frame(replace(frame, hops=1).encode())
            self.assertEqual(sealed.open_frame(decoded, self.bob, NOW, self.pins(self.alice))[1], 'a' * length)
        with self.assertRaises(ValueError):
            self.seal('a' * 383)

    def test_tamper_and_checks(self):
        frame = self.seal()
        for changed in (replace(frame, created=NOW - 1), replace(frame, ttl=frame.ttl + 1),
                        replace(frame, hop_limit=9), replace(frame, id=uuid.uuid4())):
            self.assertEqual(self.reason(lambda: sealed.open_frame(changed, self.bob, NOW, self.pins(self.alice))),
                             'DECRYPT')
        body = bytearray(frame.body)
        body[40] ^= 1
        self.assertEqual(self.reason(lambda: sealed.open_frame(replace(frame, body=bytes(body)), self.bob, NOW,
                                                               self.pins(self.alice))), 'DECRYPT')
        self.assertEqual(self.reason(lambda: sealed.open_frame(frame, self.mallory, NOW, self.pins(self.alice))),
                         'NOT_FOR_ME')
        self.assertEqual(self.reason(lambda: sealed.open_frame(frame, self.bob, NOW, self.pins())), 'UNKNOWN_SENDER')
        self.assertEqual(self.reason(lambda: sealed.open_frame(frame, self.bob, NOW + 3_600_000,
                                                               self.pins(self.alice))), 'EXPIRED')
        future = self.seal(created=NOW + sealed.FUTURE_SKEW_MILLIS + 1)
        self.assertEqual(self.reason(lambda: sealed.open_frame(future, self.bob, NOW, self.pins(self.alice))),
                         'FUTURE')

    def test_frame_codec_strict(self):
        raw = self.seal().encode()
        bad_src = bytearray(raw)
        bad_src[len(raw) - 176 - 17] = 1
        for bad in (bytes(bad_src), raw[:-1], raw + b'\0'):
            with self.assertRaises(ValueError):
                sealed.decode_frame(bad)
        with self.assertRaises(ValueError):
            self.seal(ttl=sealed.MAX_TTL_MILLIS + 1)


if __name__ == '__main__':
    unittest.main()
