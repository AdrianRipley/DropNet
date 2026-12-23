# SPDX-License-Identifier: GPL-3.0-or-later
"""HPKE Base sealing with a chosen ephemeral key, for test vectors only (RFC 9180).

The library picks its own ephemeral key, so fixed vectors need this. Checked against appendix A.2.
"""
import hashlib
import hmac

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

KEM_SUITE = b'KEM\x00\x20'
SUITE = b'HPKE\x00\x20\x00\x01\x00\x03'


def _extract(suite, salt, label, ikm):
    return hmac.new(salt or bytes(32), b'HPKE-v1' + suite + label + ikm, hashlib.sha256).digest()


def _expand(suite, prk, label, info, size):
    data, out, block, i = size.to_bytes(2, 'big') + b'HPKE-v1' + suite + label + info, b'', b'', 1
    while len(out) < size:
        block = hmac.new(prk, block + data + bytes([i]), hashlib.sha256).digest()
        out, i = out + block, i + 1
    return out[:size]


def derive_key(ikm):
    return _expand(KEM_SUITE, _extract(KEM_SUITE, b'', b'dkp_prk', ikm), b'sk', b'', 32)


def seal(plain, recipient_key, info, ephemeral_ikm, aad=b''):
    """enc || ciphertext || tag for the first message of a fresh context."""
    ephemeral = X25519PrivateKey.from_private_bytes(derive_key(ephemeral_ikm))
    enc = ephemeral.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    dh = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient_key))
    return seal_with(enc, dh, plain, recipient_key, info, aad)


def seal_with(enc, dh, plain, recipient_key, info, aad=b''):
    """The same with an encapsulated key and a shared secret that need not belong together."""
    shared = _expand(KEM_SUITE, _extract(KEM_SUITE, b'', b'eae_prk', dh), b'shared_secret', enc + recipient_key, 32)
    context = b'\0' + _extract(SUITE, b'', b'psk_id_hash', b'') + _extract(SUITE, b'', b'info_hash', info)
    secret = _extract(SUITE, shared, b'secret', b'')
    key, nonce = _expand(SUITE, secret, b'key', context, 32), _expand(SUITE, secret, b'base_nonce', context, 12)
    return enc + ChaCha20Poly1305(key).encrypt(nonce, plain, aad)
