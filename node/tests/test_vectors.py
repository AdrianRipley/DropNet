# SPDX-License-Identifier: GPL-3.0-or-later
"""The shared vectors, read as any other implementation would read them."""
import hashlib
import pathlib
import sys
import unittest

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'node' / 'scripts'))

import hpke_reference  # noqa: E402
import make_vectors  # noqa: E402
from dropnet_node import _crypto, envelope as e  # noqa: E402
from dropnet_node import frames as f  # noqa: E402
from dropnet_node.encounter import Encounter, Limits  # noqa: E402
from dropnet_node.ed25519_check import valid_public_key  # noqa: E402
from memory import MemoryNode  # noqa: E402

VECTORS = ROOT / 'protocol' / 'vectors'
H = bytes.fromhex


def load(name):
    """[(section, [(key, value)])], keeping repeated keys and their order."""
    sections = []
    for line in (VECTORS / name).read_text(encoding='utf-8').splitlines():
        if line.startswith('['):
            sections.append((line[1:-1], []))
        elif line and not line.startswith('#'):
            sections[-1][1].append(tuple(line.split('=', 1)))
    return sections


class VectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.people = {}
        for name, values in load('identities.txt'):
            v = dict(values)
            cls.people[name] = e.LocalIdentity(H(v['ed_seed']), H(v['x_private']))

    def contact(self, contact_id):
        return next((p.public for n, p in self.people.items() if n != 'carol' and p.public.contact_id == contact_id), None)

    def test_files_match_the_generator(self):
        for name, content in make_vectors.build().items():
            self.assertEqual(content, (VECTORS / name).read_text(encoding='utf-8'), name)

    def test_official_hpke_vector(self):
        v = {k: H(x) for k, x in load('hpke.txt')[0][1]}
        body = v['enc'] + v['ciphertext']
        self.assertEqual(body, hpke_reference.seal(v['plaintext'], v['recipient_public'], v['info'],
                                                   v['ephemeral_ikm'], v['aad']))
        key = X25519PrivateKey.from_private_bytes(v['recipient_private'])
        without_aad = hpke_reference.seal(v['plaintext'], v['recipient_public'], v['info'], v['ephemeral_ikm'])
        self.assertEqual(v['plaintext'], _crypto.SUITE.decrypt(without_aad, key, info=v['info']))

    def test_identities(self):
        for name, values in load('identities.txt'):
            v, public = dict(values), self.people[name].public
            self.assertEqual((v['ed_public'], v['x_public'], v['fingerprint'], v['contact_id']),
                             tuple(x.hex() for x in (public.ed, public.x, public.fingerprint, public.contact_id)))
            self.assertEqual((v['code'], v['safety_number']), (public.code(), public.safety_number()))
            self.assertEqual(public, e.PublicIdentity.parse(v['code']))

    def test_invalid_public_keys(self):
        lines = [x.split(' ', 2) for x in (VECTORS / 'invalid_public_keys.txt').read_text().splitlines()
                 if x and x[0] != '#']
        self.assertEqual(26, len(lines))
        for kind, key, reason in lines:
            check = valid_public_key if kind == 'ed25519' else e.valid_x25519
            self.assertFalse(check(H(key)), reason)

    def test_invalid_codes(self):
        for name, values in load('invalid_codes.txt'):
            with self.assertRaises(ValueError, msg=name):
                e.PublicIdentity.parse(H(dict(values)['code']).decode())
        code = self.people['alice'].public.code()
        self.assertEqual(self.people['alice'].public, e.PublicIdentity.parse(f' \t{code}\r\n'))

    def test_key_verdicts(self):
        for kind, values in load('key_verdicts.txt'):
            v, check = dict(values), {'ed25519': valid_public_key, 'x25519': e.valid_x25519}[kind]
            keys = [hashlib.sha256(b'DropNet key test ' + n.to_bytes(4, 'big')).digest() for n in range(int(v['count']))]
            self.assertEqual(f.bits(H(v['valid']), len(keys)), [check(key) for key in keys], kind)

    def test_seal_refuses_what_nobody_would_show(self):
        alice, bob = self.people['alice'], self.people['bob'].public
        good = dict(created=494_000 * 3_600_000, expires=494_010, secret=b'\1' * 16)
        e.seal(alice, bob, 'x', **good)
        for wrong in (dict(secret=bytes(16)), dict(secret=b'\1' * 15), dict(expires=494_000), dict(expires=494_193),
                      dict(text=''), dict(text='x' * 801)):
            with self.assertRaises(ValueError, msg=wrong):
                e.seal(alice, bob, **{'text': 'x', **good, **wrong})

    def test_a_damaged_own_key_is_noticed(self):
        envelope = e.Envelope(H(dict(load('envelopes.txt')[0][1])['envelope']))
        with self.assertRaises(ValueError) as caught:
            e.open_envelope(envelope, self.people['bob'].public, [b'short'], self.contact)
        self.assertNotIsInstance(caught.exception, e.Rejected)

    def open(self, envelope, name='bob', *more_keys):
        me = self.people[name]
        return e.open_envelope(e.Envelope(H(envelope)), me.public, [me.x_private, *more_keys], self.contact)

    def test_envelopes(self):
        for name, values in load('envelopes.txt'):
            v = dict(values)
            envelope = e.Envelope(H(v['envelope']))
            self.assertEqual((v['id'], v['body_hash'], int(v['expires'])),
                             (envelope.id.hex(), envelope.body_hash.hex(), envelope.expires), name)
            message = self.open(v['envelope'], 'bob', *(H(v[k]) for k in ('receive_private',) if k in v))
            self.assertEqual((1, v['text'], v['token'], int(v['created'])),
                             (message.type, message.text.encode().hex(), message.token.hex(), message.created), name)
            self.assertEqual({int(k[4:]): H(x) for k, x in values if k.startswith('ext_')}, message.ext)
            offered = message.ext.get(e.EXT_RECEIVE_KEY, b'')
            self.assertEqual((int.from_bytes(offered[32:], 'big'), offered[:32]) if v.get('receive_key_counts') == '1'
                             else None, e.receive_key_of(message), name)
            self.assertEqual(self.people[v['from']].public.contact_id, message.sender)
            receipt = e.Receipt(H(v['receipt']))
            self.assertEqual((envelope.id, envelope.expires), (receipt.id, receipt.expires), name)
            self.assertEqual(receipt.raw, envelope.receipt(H(v['secret'])).raw)
            for other in ('alice', 'carol'):
                with self.assertRaises(e.Rejected) as caught:
                    self.open(v['envelope'], other)
                self.assertEqual('NOT_MINE', caught.exception.reason)
            if 'receive_private' in v:
                with self.assertRaises(e.Rejected):
                    self.open(v['envelope'])

    def test_unsupported_envelopes(self):
        for name, values in load('unsupported_envelopes.txt'):
            v = dict(values)
            message = self.open(v['envelope'])
            self.assertEqual((int(v['type']), v['token'], ''), (message.type, message.token.hex(), message.text), name)

    def test_invalid_envelopes(self):
        for name, values in load('invalid_envelopes.txt'):
            v = dict(values)
            with self.assertRaises(e.Rejected, msg=name) as caught:
                self.open(v['envelope'])
            self.assertEqual(v['reason'], caught.exception.reason, name)

    def test_frames(self):
        for name, values in load('frames.txt'):
            v = dict(values)
            self.assertEqual(v.get('same_as', v['frame']), f.decode(H(v['frame'])).encode().hex(), name)
        for name, values in load('invalid_frames.txt'):
            with self.assertRaises(ValueError, msg=name):
                f.decode(H(dict(values)['frame']))

    def test_values(self):
        for name, values in load('values.txt'):
            size = int(name.split()[2])
            frames = [H(x) for k, x in values if k.startswith('frame_')]
            expected = [H(x) for k, x in values if k == 'value']
            splitter, joiner = f.Splitter(), f.Joiner()
            self.assertEqual(expected, [v for frame in frames for v in splitter.split(frame, size)], name)
            self.assertEqual(frames, [x for x in map(joiner.add, expected) if x is not None], name)

    def test_invalid_values(self):
        for name, values in load('invalid_values.txt'):
            joiner, sequence = f.Joiner(), [H(x) for _, x in values]
            for value in sequence[:-1]:
                joiner.add(value)
            with self.assertRaises(ValueError, msg=name):
                joiner.add(sequence[-1])

    def replay(self, name, values):
        v, engines = dict(values), {}
        for side, label in (('I', 'initiator'), ('R', 'responder')):
            def numbers(state):
                return [make_vectors.pseudo(int(n)) for n in v[f'{label}_{state}'].split()]
            node = MemoryNode(int(v[f'{label}_room']), int(v[f'{label}_space']))
            for envelope, _ in numbers('carries'):
                node.add(envelope)
            for _, receipt in numbers('receipts'):
                node.close(receipt)
            for envelope, _ in numbers('remembers'):
                node.remember(envelope)
            engines[side] = Encounter(node, side == 'I', int(v[f'{label}_hour']), nonce=H(v[f'{label}_nonce']),
                                      limits=Limits(listed=int(v[f'{label}_listed'])))
            engines[side].start(0)
        for side, frame in values:
            if side in engines:
                self.assertEqual(frame, engines[side].poll(0).hex(), name)
                engines['R' if side == 'I' else 'I'].receive(H(frame), 0)
        return v, engines

    def test_encounters(self):
        for name, values in load('encounters.txt'):
            _, engines = self.replay(name, values)
            self.assertEqual('done', engines['I'].closed, name)
            self.assertTrue(engines['R'].complete, name)
            self.assertFalse(engines['I'].ready or engines['R'].ready, name)

    def test_invalid_encounters(self):
        for name, values in load('invalid_encounters.txt'):
            v, engines = self.replay(name, values)
            victim = engines[v['to']]
            self.assertIsNone(victim.closed, name)
            victim.receive(H(v['wrong']), 0)
            self.assertTrue(victim.closed.startswith('error'), name)
            self.assertIsNone(victim.poll(0), name)

    def test_files(self):
        for name, values in load('files.txt'):
            v, items, damaged = dict(values), [], 0
            try:
                for item in f.read_file(H(v['file'])):
                    items.append(item)
            except ValueError:
                damaged = 1
            self.assertEqual((v['items'], v['damaged']), (' '.join(x.id.hex() for x in items), str(damaged)), name)
            if name == 'envelopes and receipts':
                self.assertEqual(v['file'], f.write_file(items).hex())


class SealTest(unittest.TestCase):
    def test_fresh_envelopes_are_all_different_and_open(self):
        alice, bob = e.LocalIdentity.generate(), e.LocalIdentity.generate()
        seen = set()
        for _ in range(20):
            envelope = e.seal(alice, bob.public, 'ciao', 1_778_400_000_000, 494_050, e.new_secret())
            seen.add(envelope.raw[1:17] + envelope.raw[21:])
            self.assertEqual('ciao', e.open_envelope(envelope, bob.public, [bob.x_private],
                                                     lambda c: alice.public).text)
        self.assertEqual(20, len(seen))
        for text in ('', 'a' * 801, '\u20ac' * 267):
            with self.assertRaises(ValueError):
                e.seal(alice, bob.public, text, 0, 1, e.new_secret())


if __name__ == '__main__':
    unittest.main()
