# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire v3 sealed messages: shared Kotlin/Python vectors and rejection cases.

Skipped when the optional `cryptography` package (with HPKE) is not installed;
the simulator itself never needs it.
"""
from dataclasses import replace
import base64
from pathlib import Path
import hashlib
import unittest

try:
    from dropnet import sealed
except ImportError:  # optional dependency
    sealed = None

HERE = Path(__file__).parent
VECTORS = HERE / 'fixtures' / 'sealed_v3_vectors.txt'
ANDROID_COPY = HERE.parents[1] / 'android/core/src/test/resources/sealed_v3_vectors.txt'
INVALID_KEYS = HERE / 'fixtures' / 'invalid_public_keys.txt'
ANDROID_INVALID_KEYS = HERE.parents[1] / 'android/core/src/test/resources/invalid_public_keys.txt'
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
        return sealed.seal(self.alice, self.bob.public, args['created'], args['ttl'],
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
                        replace(frame, hop_limit=9)):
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
        hops = len(raw) - 177
        legacy = raw[:18] + bytes(16) + raw[18:hops] + bytes(16) + raw[hops:]
        for bad in (legacy, raw[:-1], raw + b'\0'):
            with self.assertRaises(ValueError):
                sealed.decode_frame(bad)
        with self.assertRaises(ValueError):
            self.seal(ttl=sealed.MAX_TTL_MILLIS + 1)

    def code(self, ed, x):
        return sealed.CODE_PREFIX + base64.urlsafe_b64encode(ed + x).rstrip(b'=').decode('ascii')

    def test_shared_invalid_keys_rejected(self):
        self.assertEqual(INVALID_KEYS.read_bytes(), ANDROID_INVALID_KEYS.read_bytes())
        good = self.alice.public
        rows = [line.split(' ', 2) for line in INVALID_KEYS.read_text(encoding='utf-8').splitlines()
                if line and not line.startswith('#')]
        self.assertGreaterEqual(len(rows), 20)
        for kind, hexkey, why in rows:
            bad = bytes.fromhex(hexkey)
            code = self.code(bad, good.x) if kind == 'ed25519' else self.code(good.ed, bad)
            with self.subTest(kind=kind, why=why), self.assertRaises(ValueError):
                sealed.PublicIdentity.parse(code)
        for ident in (self.alice, self.bob, self.mallory):
            self.assertEqual(sealed.PublicIdentity.parse(ident.public.contact_code()), ident.public)

    def test_replay_rejected(self):
        seen = {}
        frame = replace(self.seal('una volta'), hops=1)
        self.assertEqual(sealed.receive(frame, self.bob, NOW, self.pins(self.alice), seen), ('DELIVERED', 'una volta'))
        self.assertEqual(seen, {(self.alice.public.routing_id, frame.id): frame.expires + sealed.REPLAY_GRACE_MILLIS})
        # Same copy again or via another path (more hops): duplicate.
        self.assertEqual(sealed.receive(frame, self.bob, NOW + 1, self.pins(self.alice), seen), ('DUPLICATE', None))
        self.assertEqual(sealed.receive(replace(frame, hops=2), self.bob, NOW + 2, self.pins(self.alice), seen),
                         ('DUPLICATE', None))
        # Rejected copies never reserve a replay entry.
        spam = sealed.seal(self.mallory, self.bob.public, NOW, 60_000, 8, 'spam')
        self.assertEqual(self.reason(lambda: sealed.receive(spam, self.bob, NOW, self.pins(self.alice), seen)),
                         'UNKNOWN_SENDER')
        self.assertEqual(len(seen), 1)

    def test_codec_extremes_and_noncanonical_varints(self):
        frame = self.seal()
        for created, ttl, text in ((0, 1, ''), (2**63 - 1 - sealed.MAX_TTL_MILLIS,
                                                 sealed.MAX_TTL_MILLIS, 'x' * 382)):
            bounded = self.seal(text, created=created, ttl=ttl)
            self.assertEqual(sealed.decode_frame(bounded.encode()), bounded)
        self.assertEqual(len(bounded.encode()), sealed.MAX_FRAME_BYTES)
        raw = replace(frame, created=0, ttl=1).encode()
        for offset in (18, 19):
            extended = raw[:offset] + bytes([raw[offset] | 128, 0]) + raw[offset + 1:]
            with self.assertRaises(ValueError):
                sealed.decode_frame(extended)

    def test_content_id(self):
        frame = self.seal()
        for changed in (replace(frame, dst=bytes([frame.dst[0] ^ 1]) + frame.dst[1:]),
                        replace(frame, created=frame.created ^ 1), replace(frame, ttl=frame.ttl ^ 1),
                        replace(frame, hop_limit=frame.hop_limit ^ 1),
                        replace(frame, body=bytes([frame.body[0] ^ 1]) + frame.body[1:])):
            self.assertNotEqual(frame.id, changed.id)
        self.assertEqual(frame.id, replace(frame, hops=1).id)

    def test_no_downgrade_to_plaintext(self):
        from dropnet import wire
        raw = self.seal().encode()
        # v1/v2 decoders refuse sealed bytes; nothing re-encodes them as plaintext DATA.
        for decode in (wire.decode_data_any, wire.decode_data_v1, wire.decode_data_v2):
            with self.subTest(decode=decode.__name__), self.assertRaises(Exception):
                decode(raw)
        with self.assertRaises(ValueError):
            wire.encode_data(None, version=3)
        # The plaintext wire never negotiates v3, even if both peers advertise it.
        self.assertEqual(wire.negotiate((1, 2, 3), (1, 2, 3)), wire.V2)
        # A changed header version byte (e.g. claiming another format) is refused.
        bad = bytearray(raw)
        bad[1] = 0x02
        with self.assertRaises(ValueError):
            sealed.decode_frame(bytes(bad))
        # Tampering with the authenticated header (e.g. stripping hop limit) breaks decryption.
        frame = sealed.decode_frame(raw)
        self.assertEqual(self.reason(lambda: sealed.open_frame(replace(frame, hop_limit=0), self.bob, NOW,
                                                               self.pins(self.alice))), 'DECRYPT')


class Ed25519CheckTests(unittest.TestCase):
    """Pure-Python key check; runs without the optional `cryptography` package."""

    def test_invalid_vectors_and_valid_keys(self):
        from dropnet.ed25519_check import valid_public_key, P
        for line in INVALID_KEYS.read_text(encoding='utf-8').splitlines():
            if line.startswith('ed25519 '):
                _, hexkey, why = line.split(' ', 2)
                with self.subTest(why=why):
                    self.assertFalse(valid_public_key(bytes.fromhex(hexkey)))
        base = (4 * pow(5, P - 2, P) % P).to_bytes(32, 'little')  # RFC 8032 base point B
        self.assertTrue(valid_public_key(base))
        v = vectors()
        raw = base64.urlsafe_b64decode(v['alice_contact_code'][len('dropnet:1:'):] + '==')
        self.assertTrue(valid_public_key(raw[:32]))
        self.assertFalse(valid_public_key(raw[:31]))


if __name__ == '__main__':
    unittest.main()
