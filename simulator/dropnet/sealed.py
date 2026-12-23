# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire v3 "sealed" messages, byte-compatible with android/core Sealed.kt.

Reference/interop implementation only: the simulator campaign never imports it.
Requires the `cryptography` package with HPKE support (>= 47; tested with 51.0.1),
which provides RFC 9180 Base mode via OpenSSL. No primitive is implemented here.
UNAUDITED. See docs/SECURITY_DESIGN.md and SPEC.md (wire v3).

DATA v3: 0xD3 | H | hops u8 | body (enc32 || ciphertext || tag16)
H      = 0x03 | dst[16] | created varint (ms) | ttl varint (ms, 1..7 days)
         | hopLimit u8 (<= 16)
M      = senderRoutingID[16] | utf8Len u16be | UTF-8
sig    = Ed25519("DropNet/sig/3" || H || recipientF || M)
plain  = M || sig || zero padding to the smallest of 128/256/464 bytes
body   = HPKE Base seal(pkR=recipient X25519, info="DropNet/hpke/3" || H, aad=b"")
"""
from dataclasses import dataclass, field, replace
import base64
import hashlib
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hpke, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

from .ed25519_check import valid_public_key as valid_ed25519
from .wire import encode_varint, decode_varint

TAG = 0xD3
HEADER_VERSION = 0x03
SIG_BYTES = 64
ENC_BYTES = 32
TAG_BYTES = 16
INNER_HEADER = 18
BUCKETS = (128, 256, 464)
MAX_TEXT_BYTES = BUCKETS[-1] - INNER_HEADER - SIG_BYTES  # 382
MAX_TTL_MILLIS = 7 * 24 * 3600 * 1000
MAX_HOP_LIMIT = 16
FUTURE_SKEW_MILLIS = 5 * 60 * 1000
REPLAY_GRACE_MILLIS = 5 * 60 * 1000
MAX_FRAME_BYTES = 1 + 32 + 1 + ENC_BYTES + BUCKETS[-1] + TAG_BYTES
BODY_SIZES = tuple(ENC_BYTES + b + TAG_BYTES for b in BUCKETS)
SIG_LABEL = b'DropNet/sig/3'
HPKE_LABEL = b'DropNet/hpke/3'
CONTACT_LABEL = b'DropNet/contact/1'
CODE_PREFIX = 'dropnet:1:'
SUITE = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.CHACHA20_POLY1305)

_RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


class Rejected(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class PublicIdentity:
    ed: bytes
    x: bytes

    def __post_init__(self):
        if len(self.ed) != 32 or len(self.x) != 32:
            raise ValueError('public keys must be 32 bytes')

    @property
    def fingerprint(self):
        return hashlib.sha256(CONTACT_LABEL + self.ed + self.x).digest()

    @property
    def routing_id(self):
        return self.fingerprint[:16]

    def contact_code(self):
        return CODE_PREFIX + base64.urlsafe_b64encode(self.ed + self.x).rstrip(b'=').decode('ascii')

    def safety_number(self):
        b32 = base64.b32encode(self.fingerprint).rstrip(b'=').decode('ascii')
        return ' '.join(b32[i:i + 4] for i in range(0, len(b32), 4))

    @classmethod
    def parse(cls, code):
        code = code.strip()
        if not code.startswith(CODE_PREFIX):
            raise ValueError('not a DropNet contact code')
        payload = code[len(CODE_PREFIX):]
        raw = base64.urlsafe_b64decode(payload + '==')
        if len(payload) != 86 or len(raw) != 64 or \
                base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii') != payload:
            raise ValueError('invalid contact code')
        ed, x = raw[:32], raw[32:]
        # Same Ed25519 rule as Kotlin (BC validatePublicKeyFull): canonical, on curve, prime order.
        if not valid_ed25519(ed):
            raise ValueError('invalid Ed25519 public key')
        # Same X25519 rule as Kotlin: canonical u < p, top bit clear, not small order
        # (all-zero shared secret).
        if x[31] & 0x80:
            raise ValueError('invalid X25519 public key')
        if int.from_bytes(x, 'little') >= 2**255 - 19:
            raise ValueError('invalid X25519 public key')
        try:
            X25519PrivateKey.from_private_bytes(bytes([0x55]) * 32).exchange(X25519PublicKey.from_public_bytes(x))
        except ValueError as exc:
            raise ValueError('invalid X25519 public key') from exc
        return cls(ed, x)


class LocalIdentity:
    def __init__(self, ed_seed, x_private):
        self._ed = Ed25519PrivateKey.from_private_bytes(ed_seed)
        self._x = X25519PrivateKey.from_private_bytes(x_private)
        self.public = PublicIdentity(self._ed.public_key().public_bytes(**_RAW),
                                     self._x.public_key().public_bytes(**_RAW))

    def sign(self, data):
        return self._ed.sign(data)


@dataclass(frozen=True)
class SealedFrame:
    dst: bytes
    id: uuid.UUID = field(init=False)
    created: int
    ttl: int
    hop_limit: int
    hops: int
    body: bytes

    def __post_init__(self):
        object.__setattr__(self, 'dst', bytes(self.dst))
        object.__setattr__(self, 'body', bytes(self.body))
        if len(self.dst) != 16:
            raise ValueError('dst must be 16 bytes')
        if not (0 <= self.created and 1 <= self.ttl <= MAX_TTL_MILLIS and self.created + self.ttl < 2**63):
            raise ValueError('invalid lifetime')
        if not (0 <= self.hop_limit <= MAX_HOP_LIMIT and 0 <= self.hops <= self.hop_limit):
            raise ValueError('invalid hop bounds')
        if len(self.body) not in BODY_SIZES:
            raise ValueError('invalid sealed body size')

        digest = hashlib.sha256(b'DropNet/id/3' + self.header() + self.body).digest()
        object.__setattr__(self, 'id', uuid.UUID(bytes=digest[:16]))

    @property
    def expires(self):
        return self.created + self.ttl

    def header(self):
        return (bytes([HEADER_VERSION]) + self.dst + encode_varint(self.created)
                + encode_varint(self.ttl) + bytes([self.hop_limit]))

    def encode(self):
        return bytes([TAG]) + self.header() + bytes([self.hops]) + self.body


def decode_frame(frame):
    if not isinstance(frame, bytes) or not 1 + 20 + 1 + BODY_SIZES[0] <= len(frame) <= MAX_FRAME_BYTES:
        raise ValueError('invalid sealed length')
    if frame[0] != TAG or frame[1] != HEADER_VERSION:
        raise ValueError('unsupported sealed header')
    created, a = decode_varint(frame, 18)
    ttl, b = decode_varint(frame, a)
    if b + 2 > len(frame):
        raise ValueError('truncated sealed header')
    return SealedFrame(frame[2:18], created, ttl, frame[b], frame[b + 1],
                       frame[b + 2:])


def _signed(header, recipient_f, inner):
    return SIG_LABEL + header + recipient_f + inner


def seal(sender, recipient, created, ttl, hop_limit, text):
    """Fresh HPKE encapsulation per call (the library offers no ephemeral-key hook)."""
    utf = text.encode('utf-8')
    if len(utf) > MAX_TEXT_BYTES:
        raise ValueError('text too long')
    frame = SealedFrame(recipient.routing_id, created, ttl, hop_limit, 0, bytes(BODY_SIZES[0]))
    header = frame.header()
    inner = sender.public.routing_id + len(utf).to_bytes(2, 'big') + utf
    sig = sender.sign(_signed(header, recipient.fingerprint, inner))
    size = next(b for b in BUCKETS if b >= len(inner) + SIG_BYTES)
    plain = (inner + sig).ljust(size, b'\0')
    body = SUITE.encrypt(plain, X25519PublicKey.from_public_bytes(recipient.x), info=HPKE_LABEL + header)
    return replace(frame, body=body)


def open_frame(frame, me, now, pinned):
    """Returns (sender_routing_id, text) or raises Rejected(reason). Same order as Sealed.open."""
    if frame.dst != me.public.routing_id:
        raise Rejected('NOT_FOR_ME')
    if now >= frame.expires:
        raise Rejected('EXPIRED')
    if frame.created > now + FUTURE_SKEW_MILLIS:
        raise Rejected('FUTURE')
    header = frame.header()
    try:
        plain = SUITE.decrypt(frame.body, me._x, info=HPKE_LABEL + header)
    except Exception as exc:  # cryptography raises InvalidTag / ValueError
        raise Rejected('DECRYPT') from exc
    if len(plain) not in BUCKETS:
        raise Rejected('MALFORMED')
    length = int.from_bytes(plain[16:18], 'big')
    if length > MAX_TEXT_BYTES or INNER_HEADER + length + SIG_BYTES > len(plain):
        raise Rejected('MALFORMED')
    inner_end = INNER_HEADER + length
    sig_end = inner_end + SIG_BYTES
    if next(b for b in BUCKETS if b >= sig_end) != len(plain) or any(plain[sig_end:]):
        raise Rejected('PADDING')
    inner = plain[:inner_end]
    try:
        text = inner[INNER_HEADER:].decode('utf-8')
    except UnicodeDecodeError as exc:
        raise Rejected('MALFORMED') from exc
    sender = inner[:16]
    contact = pinned(sender)
    if contact is None or contact.routing_id != sender:
        raise Rejected('UNKNOWN_SENDER')
    try:
        Ed25519PublicKey.from_public_bytes(contact.ed).verify(
            plain[inner_end:sig_end], _signed(header, me.public.fingerprint, inner))
    except InvalidSignature as exc:
        raise Rejected('BAD_SIGNATURE') from exc
    return sender, text


def receive(frame, me, now, pinned, seen):
    """Recipient decision, mirroring Kotlin SealedReceive: open, then dedup by verified
    (sender, id). `seen` maps (sender, id) -> until (expiry + grace). Returns
    ('DELIVERED', text), ('DUPLICATE', None) or raises Rejected; rejections never record."""
    sender, text = open_frame(frame, me, now, pinned)
    if (sender, frame.id) in seen:
        return 'DUPLICATE', None
    seen[(sender, frame.id)] = frame.expires + REPLAY_GRACE_MILLIS
    return 'DELIVERED', text
