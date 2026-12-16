# SPDX-License-Identifier: GPL-3.0-or-later
"""Regenerate simulator/tests/fixtures/sealed_v3_vectors.txt (and its Android copy).

Fixed test-only keys. The p2k section is sealed here by Python `cryptography` HPKE
(random ephemeral key, so it changes on each run); the k2p section must be produced by
Kotlin with a fixed ephemeral IKM:
  DROPNET_SEALED_K2P_OUT=/tmp/k2p.txt gradlew :core:test --tests '*SealedTest*'
  python3 scripts/gen_sealed_vectors.py /tmp/k2p.txt
Existing vectors must not be regenerated casually: both test suites pin them.
"""
from pathlib import Path
import hashlib
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dropnet import sealed  # noqa: E402


def key(label):
    return hashlib.sha256(b'DropNet test vector ' + label.encode()).digest()


def main(k2p_path):
    alice = sealed.LocalIdentity(key('alice ed'), key('alice x'))
    bob = sealed.LocalIdentity(key('bob ed'), key('bob x'))
    text = 'Ciao Alice, qui Bob: città, 5 €.'
    frame = sealed.seal(bob, alice.public, uuid.UUID('00112233-4455-6677-8899-aabbccddeeff'),
                        1_765_300_000_000, 86_400_000, 8, text)
    lines = ['# Wire v3 sealed vectors (test-only keys). See scripts/gen_sealed_vectors.py.',
             f'alice_ed_seed={key("alice ed").hex()}', f'alice_x_priv={key("alice x").hex()}',
             f'bob_ed_seed={key("bob ed").hex()}', f'bob_x_priv={key("bob x").hex()}',
             f'alice_fingerprint={alice.public.fingerprint.hex()}',
             f'bob_fingerprint={bob.public.fingerprint.hex()}',
             f'alice_contact_code={alice.public.contact_code()}',
             f'alice_safety_number={alice.public.safety_number()}',
             f'p2k_id={frame.id}', f'p2k_created={frame.created}', f'p2k_ttl={frame.ttl}',
             f'p2k_hop_limit={frame.hop_limit}', f'p2k_text={text.encode().hex()}',
             f'p2k_frame={frame.encode().hex()}']
    lines += [l for l in Path(k2p_path).read_text().splitlines() if l.startswith('k2p_')]
    data = '\n'.join(lines) + '\n'
    for path in (ROOT / 'tests/fixtures/sealed_v3_vectors.txt',
                 ROOT.parent / 'android/core/src/test/resources/sealed_v3_vectors.txt'):
        path.write_text(data, encoding='utf-8')


if __name__ == '__main__':
    main(sys.argv[1])
