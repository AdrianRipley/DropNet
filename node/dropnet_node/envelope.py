# SPDX-License-Identifier: GPL-3.0-or-later
"""Identities, envelopes and receipts (protocol/SPEC.md, sections 2 to 5 and 10).

Needs `cryptography` >= 47, which provides HPKE Base mode. No primitive is implemented here.
"""
import base64
import hashlib
import os
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hpke, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from .ed25519_check import L, valid_public_key

ENVELOPE, RECEIPT = 0xD4, 0xA4
ID_BYTES = 16
HEADER_BYTES = 21
BUCKETS = (432, 944)
ENVELOPE_SIZES = tuple(HEADER_BYTES + 32 + b + 16 for b in BUCKETS)
RECEIPT_BYTES = 53
TEXT = 1
MAX_TEXT_BYTES = 800
MAX_AHEAD_HOURS = 192
NO_TOKEN = bytes(16)
EXT_RECEIVE_KEY = 1
RECEIVE_KEY_HOURS = 335
CODE_PREFIX = 'dropnet:1:'
SUITE = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.CHACHA20_POLY1305)
_FIXED_BYTES = 42
_SIG_BYTES = 64
_RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


class Rejected(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def hour(unix_seconds):
    return int(unix_seconds // 3600)


def commit_of(token):
    return hashlib.sha256(b'DropNet/ack/4' + token).digest()[:16]


def _id(commit, expires, body_hash):
    header = bytes([ENVELOPE]) + commit + expires
    return hashlib.sha256(b'DropNet/id/4' + header + body_hash).digest()[:ID_BYTES]


def is_live(expires, now_hour):
    return now_hour < expires <= now_hour + MAX_AHEAD_HOURS


class Envelope:
    """An immutable envelope; `raw` is what every carrier stores and sends."""

    def __init__(self, raw):
        raw = bytes(raw)
        if len(raw) not in ENVELOPE_SIZES or raw[0] != ENVELOPE:
            raise ValueError('not an envelope')
        self.raw = raw
        self.header, self.body = raw[:HEADER_BYTES], raw[HEADER_BYTES:]
        self.commit = raw[1:17]
        self.expires = int.from_bytes(raw[17:21], 'big')
        self.body_hash = hashlib.sha256(self.body).digest()
        self.id = _id(self.commit, raw[17:21], self.body_hash)

    def receipt(self, token):
        return Receipt(bytes([RECEIPT]) + self.header[17:] + self.body_hash + token)


class Receipt:
    """Closes the envelope with this `id`; only its sender and whoever opened it know the token."""

    def __init__(self, raw):
        raw = bytes(raw)
        if len(raw) != RECEIPT_BYTES or raw[0] != RECEIPT:
            raise ValueError('not a receipt')
        self.raw = raw
        self.expires = int.from_bytes(raw[1:5], 'big')
        self.id = _id(commit_of(raw[37:]), raw[1:5], raw[5:37])


def valid_x25519(key):
    """Canonical and not of small order (all-zero shared secret)."""
    if len(key) != 32 or int.from_bytes(key, 'little') >= 2**255 - 19:
        return False
    try:
        X25519PrivateKey.from_private_bytes(b'\x55' * 32).exchange(X25519PublicKey.from_public_bytes(key))
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class PublicIdentity:
    ed: bytes
    x: bytes

    @property
    def fingerprint(self):
        return hashlib.sha256(b'DropNet/contact/1' + self.ed + self.x).digest()

    @property
    def contact_id(self):
        return self.fingerprint[:16]

    def code(self):
        return CODE_PREFIX + base64.urlsafe_b64encode(self.ed + self.x).rstrip(b'=').decode('ascii')

    def safety_number(self):
        text = base64.b32encode(self.fingerprint).rstrip(b'=').decode('ascii')
        return ' '.join(text[i:i + 4] for i in range(0, len(text), 4))

    @classmethod
    def parse(cls, code):
        code = code.strip(' \t\r\n')
        payload = code[len(CODE_PREFIX):]
        if not code.startswith(CODE_PREFIX) or len(payload) != 86:
            raise ValueError('not a DropNet contact code')
        try:
            raw = base64.b64decode(payload + '==', altchars=b'-_', validate=True)
        except ValueError as exc:
            raise ValueError('invalid contact code') from exc
        identity = cls(raw[:32], raw[32:])
        if identity.code() != code or not valid_public_key(identity.ed) or not valid_x25519(identity.x):
            raise ValueError('invalid contact code')
        return identity


class LocalIdentity:
    def __init__(self, ed_seed, x_private):
        self.ed_seed, self.x_private = bytes(ed_seed), bytes(x_private)
        self._ed = Ed25519PrivateKey.from_private_bytes(self.ed_seed)
        self.public = PublicIdentity(self._ed.public_key().public_bytes(**_RAW), x_public(self.x_private))

    @classmethod
    def generate(cls):
        return cls(os.urandom(32), os.urandom(32))

    def sign(self, data):
        return self._ed.sign(data)


def x_public(private):
    return X25519PrivateKey.from_private_bytes(private).public_key().public_bytes(**_RAW)


@dataclass(frozen=True)
class Message:
    type: int
    sender: bytes
    created: int
    token: bytes
    ext: dict = field(default_factory=dict)
    text: str = ''


def _signed(header, recipient_fingerprint, inner):
    return b'DropNet/sig/4' + header + recipient_fingerprint + inner


def plaintext(sender, recipient, header, message):
    """The padded and signed plaintext, before encryption."""
    text = message.text.encode('utf-8')
    if message.type == TEXT and not 1 <= len(text) <= MAX_TEXT_BYTES:
        raise ValueError('text must be 1 to 800 bytes')
    ext = b''.join(bytes([tag, len(value)]) + value for tag, value in message.ext.items())
    inner = (bytes([message.type]) + message.sender + message.created.to_bytes(6, 'big') + message.token
             + bytes([len(ext)]) + ext + len(text).to_bytes(2, 'big') + text)
    signed = inner + sender.sign(_signed(header, recipient.fingerprint, inner))
    return signed.ljust(next(b for b in BUCKETS if b >= len(signed)), b'\0')


def new_secret():
    """The secret of a new message: whoever knows it can close the envelope."""
    while True:
        secret = os.urandom(16)
        if secret != NO_TOKEN:
            return secret


def seal(sender, recipient, text, created, expires, secret, receipt=True, ext=None, receive_key=None, encrypt=None):
    """Seals a text for `recipient`. `created` is in Unix milliseconds, `expires` an hour number, `secret` new.

    The recipient gets the `secret` only if a receipt is wanted. `receive_key` replaces the recipient's
    permanent X25519 key; `encrypt` exists for test vectors.
    """
    if len(secret) != 16 or secret == NO_TOKEN or not _written_in_time(created, expires):
        raise ValueError('nobody would show this message')
    header = bytes([ENVELOPE]) + commit_of(secret) + expires.to_bytes(4, 'big')
    message = Message(TEXT, sender.public.contact_id, created, secret if receipt else NO_TOKEN, ext or {}, text)
    plain = plaintext(sender, recipient, header, message)
    key, info = receive_key or recipient.x, b'DropNet/hpke/4' + header
    if encrypt is None:
        body = SUITE.encrypt(plain, X25519PublicKey.from_public_bytes(key), info=info)
    else:
        body = encrypt(plain, key, info)
    return Envelope(header + body)


def _written_in_time(created, expires):
    return (expires - MAX_AHEAD_HOURS) * 3_600_000 <= created < expires * 3_600_000


def _signed_by(contact, signature, data):
    """Stricter than the library, so that every implementation accepts the same signatures."""
    try:
        Ed25519PublicKey.from_public_bytes(contact.ed).verify(signature, data)
    except InvalidSignature:
        return False
    return valid_public_key(signature[:32]) and int.from_bytes(signature[32:], 'little') < L


def _parse(plain):
    """Splits a decrypted plaintext into (inner, signature, Message) or raises Rejected."""
    def fail():
        raise Rejected('MALFORMED')

    end = 40 + plain[39]
    if end + 2 + _SIG_BYTES > len(plain):
        fail()
    ext, at = {}, 40
    while at < end:
        if at + 2 > end or at + 2 + plain[at + 1] > end or plain[at] in ext:
            fail()
        ext[plain[at]] = plain[at + 2:at + 2 + plain[at + 1]]
        at += 2 + plain[at + 1]
    length = int.from_bytes(plain[end:end + 2], 'big')
    inner_end = end + 2 + length
    signed_end = inner_end + _SIG_BYTES
    if signed_end > len(plain):
        fail()
    if next(b for b in BUCKETS if b >= signed_end) != len(plain) or any(plain[signed_end:]):
        raise Rejected('PADDING')
    kind = plain[0]
    text = ''
    if kind == TEXT:
        if not 1 <= length <= MAX_TEXT_BYTES:
            fail()
        try:
            text = plain[end + 2:inner_end].decode('utf-8')
        except UnicodeDecodeError:
            fail()
    message = Message(kind, plain[1:17], int.from_bytes(plain[17:23], 'big'), plain[23:39], ext, text)
    return plain[:inner_end], plain[inner_end:signed_end], message


def open_envelope(envelope, me, private_keys, contact_of):
    """Opens an envelope for the identity `me`, trying each raw X25519 private key.

    `contact_of(contact_id)` returns the PublicIdentity of a verified contact or None.
    Raises Rejected('NOT_MINE') when no key opens it, or another reason if it is for this user.
    """
    info = b'DropNet/hpke/4' + envelope.header
    # A damaged key of this node must be noticed, not mistaken for an envelope of somebody else.
    for private in [X25519PrivateKey.from_private_bytes(key) for key in private_keys]:
        try:
            plain = SUITE.decrypt(envelope.body, private, info=info)
            break
        except Exception:  # InvalidTag, or ValueError for an invalid encapsulated key
            continue
    else:
        raise Rejected('NOT_MINE')
    inner, signature, message = _parse(plain)
    if not _written_in_time(message.created, envelope.expires):
        raise Rejected('CREATED')
    if message.token != NO_TOKEN and commit_of(message.token) != envelope.commit:
        raise Rejected('TOKEN')
    contact = contact_of(message.sender)
    if contact is None or contact.contact_id != message.sender:
        raise Rejected('UNKNOWN_SENDER')
    if not _signed_by(contact, signature, _signed(envelope.header, me.fingerprint, inner)):
        raise Rejected('SIGNATURE')
    return message


def receive_key_of(message):
    """(last hour, public key) of the receive key attached to an opened message, or None if there is no valid one."""
    value = message.ext.get(EXT_RECEIVE_KEY, b'')
    key, last = value[:32], int.from_bytes(value[32:], 'big')
    if len(value) == 36 and valid_x25519(key) and last - RECEIVE_KEY_HOURS <= message.created // 3_600_000 <= last:
        return last, key
    return None
