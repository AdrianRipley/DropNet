# SPDX-License-Identifier: GPL-3.0-or-later
"""Binary wire codecs shared with android/core (Protocol.kt, Transfer.kt).

Version 1 formats (DNDT DATA, DNCS summary, DF fragment) are frozen and remain
decodable. Version 2 ("compact wire", 2026-12-07) is selected explicitly by the
sender, normally after `negotiate()` found it in both peers' capability sets.
Every v2 frame starts with a single tag byte that cannot begin a v1 frame
(v1 DATA/summary start with ASCII 'D' 0x44), so `decode_*_any` dispatches
without ambiguity.

DATA v2:   0xD2 | flags u8 | id[16] | src[16] | dst[16] | created varint (ms)
           | ttl varint (expires-created, ms, >0) | hops u8 | hopLimit u8
           | textLen varint (UTF-8 bytes, <=512) | body
           flags bit0 = body is raw DEFLATE (RFC 1951) of the text. Set only when
           the compressed body is strictly shorter than the text. Other bits = 0.
SUMMARY v2: 0xC2 | count varint | salt u64 | count x token u32, strictly increasing.
           token = SHA256(salt_be8 || UTF-8 ID)[:4] (the prefix of the v1 token).
FRAGMENT v2: 0xF2 | transferId u16 | index u8 | count u8 | chunk.

Varints are unsigned LEB128, canonical (no redundant trailing 0x00 group),
at most 9 bytes (63-bit values). Integers are big-endian.
Not encryption, authentication or integrity protection.
"""
from dataclasses import dataclass
import hashlib
import struct
import uuid
import zlib

V1, V2 = 1, 2
SUPPORTED_VERSIONS = (V1, V2)
MAX_TEXT_BYTES = 512


def negotiate(local, peer):
    """Highest common wire version; v1 when the peer advertised nothing."""
    common = set(local) & set(peer or (V1,)) & set(SUPPORTED_VERSIONS)
    if not common:
        raise ValueError('no common wire version')
    return max(common)


# ---------------------------------------------------------------- varints
MAX_VARINT_BYTES = 9


def encode_varint(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError('varint out of range')
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def decode_varint(data, offset):
    value = shift = 0
    for i in range(MAX_VARINT_BYTES):
        if offset + i >= len(data):
            raise ValueError('truncated varint')
        byte = data[offset + i]
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            if i and byte == 0:
                raise ValueError('non-canonical varint')
            return value, offset + i + 1
        shift += 7
    raise ValueError('varint too long')


# ---------------------------------------------------------------- DATA
@dataclass(frozen=True)
class WireMessage:
    """Mirror of Kotlin Message: UUIDs, epoch-millisecond integer times."""
    id: uuid.UUID
    source: uuid.UUID
    destination: uuid.UUID
    created: int
    expires: int
    text: str
    hops: int = 0
    hop_limit: int = 8

    def __post_init__(self):
        if not all(isinstance(v, uuid.UUID) for v in (self.id, self.source, self.destination)):
            raise ValueError('IDs must be UUIDs')
        if not (type(self.created) is int and type(self.expires) is int
                and 0 <= self.created < self.expires < 2**63):
            raise ValueError('Require 0 <= creation < expiry')
        if not (type(self.hop_limit) is int and type(self.hops) is int
                and 0 <= self.hop_limit <= 255 and 0 <= self.hops <= self.hop_limit):
            raise ValueError('Invalid hop bounds')
        if len(self.text.encode('utf-8')) > MAX_TEXT_BYTES:
            raise ValueError('Text exceeds 512 UTF-8 bytes')


DATA_V1 = struct.Struct('>4sBB16s16s16sqqBBH')
DATA_V1_MAGIC = b'DNDT'
DATA_V1_HEADER = DATA_V1.size  # 74
DATA_V2_TAG = 0xD2
FLAG_DEFLATE = 0x01
DATA_V2_MAX = 2 + 48 + 9 + 9 + 2 + 2 + MAX_TEXT_BYTES


def encode_data_v1(m):
    text = m.text.encode('utf-8')
    return DATA_V1.pack(DATA_V1_MAGIC, 1, 0, m.id.bytes, m.source.bytes, m.destination.bytes,
                        m.created, m.expires, m.hops, m.hop_limit, len(text)) + text


def decode_data_v1(frame):
    if not isinstance(frame, bytes) or not DATA_V1_HEADER <= len(frame) <= DATA_V1_HEADER + MAX_TEXT_BYTES:
        raise ValueError('Invalid DATA length')
    magic, ver, flags, i, s, d, created, expires, hops, limit, size = DATA_V1.unpack_from(frame)
    if (magic, ver, flags) != (DATA_V1_MAGIC, 1, 0):
        raise ValueError('Unsupported DATA header')
    if size > MAX_TEXT_BYTES or size != len(frame) - DATA_V1_HEADER:
        raise ValueError('DATA length mismatch')
    return WireMessage(uuid.UUID(bytes=i), uuid.UUID(bytes=s), uuid.UUID(bytes=d), created, expires,
                       frame[DATA_V1_HEADER:].decode('utf-8'), hops, limit)


def deflate_raw(data):
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 9, zlib.Z_DEFAULT_STRATEGY)
    return c.compress(data) + c.flush()


def inflate_raw_bounded(body, expected):
    """Inflate at most expected+1 bytes; reject bombs, short output, trailing data."""
    d = zlib.decompressobj(-15)
    try:
        out = d.decompress(body, expected + 1)
    except zlib.error as exc:
        raise ValueError('invalid DEFLATE body') from exc
    if len(out) != expected or not d.eof or d.unconsumed_tail or d.unused_data:
        raise ValueError('DEFLATE body length mismatch')
    return out


def encode_data_v2(m, compress=True):
    text = m.text.encode('utf-8')
    flags, body = 0, text
    if compress and text:
        packed = deflate_raw(text)
        if len(packed) < len(text):
            flags, body = FLAG_DEFLATE, packed
    return (bytes([DATA_V2_TAG, flags]) + m.id.bytes + m.source.bytes + m.destination.bytes
            + encode_varint(m.created) + encode_varint(m.expires - m.created)
            + bytes([m.hops, m.hop_limit]) + encode_varint(len(text)) + body)


def decode_data_v2(frame):
    if not isinstance(frame, bytes) or not 54 <= len(frame) <= DATA_V2_MAX:
        raise ValueError('Invalid DATA length')
    if frame[0] != DATA_V2_TAG or frame[1] & ~FLAG_DEFLATE:
        raise ValueError('Unsupported DATA header')
    ids = [uuid.UUID(bytes=frame[o:o+16]) for o in (2, 18, 34)]
    created, off = decode_varint(frame, 50)
    ttl, off = decode_varint(frame, off)
    if ttl == 0 or created + ttl >= 2**63:
        raise ValueError('Invalid lifetime')
    if off + 2 > len(frame):
        raise ValueError('Truncated DATA header')
    hops, limit = frame[off], frame[off + 1]
    size, off = decode_varint(frame, off + 2)
    if size > MAX_TEXT_BYTES:
        raise ValueError('DATA length mismatch')
    body = frame[off:]
    if frame[1] & FLAG_DEFLATE:
        if not 0 < len(body) < size:
            raise ValueError('Compressed body must be shorter than text')
        body = inflate_raw_bounded(body, size)
    elif len(body) != size:
        raise ValueError('DATA length mismatch')
    return WireMessage(*ids, created, created + ttl, body.decode('utf-8'), hops, limit)


def encode_data(m, version=V1, compress=True):
    if version == V1:
        return encode_data_v1(m)
    if version == V2:
        return encode_data_v2(m, compress)
    raise ValueError('unsupported wire version')


def decode_data_any(frame):
    if isinstance(frame, bytes) and frame[:1] == bytes([DATA_V2_TAG]):
        return decode_data_v2(frame)
    return decode_data_v1(frame)


# ---------------------------------------------------------------- SUMMARY v2
SUMMARY_V2_TAG = 0xC2
TOKEN32_BYTES = 4
MAX_TOKENS = 65535


def fingerprint32(message_id, salt):
    from .compact import fingerprint  # same validation and digest as v1
    return fingerprint(message_id, salt)[:TOKEN32_BYTES]


@dataclass(frozen=True)
class Summary32:
    salt: int
    tokens: frozenset

    def contains(self, message_id):
        return fingerprint32(message_id, self.salt) in self.tokens


def encode_summary_v2(salt, tokens):
    if type(salt) is not int or not 0 <= salt < 2**64:
        raise ValueError('salt must be an unsigned 64-bit integer')
    values = sorted(set(tokens))
    if any(not isinstance(t, bytes) or len(t) != TOKEN32_BYTES for t in values):
        raise ValueError('tokens must each be four bytes')
    if len(values) > MAX_TOKENS:
        raise ValueError('too many tokens')
    return (bytes([SUMMARY_V2_TAG]) + encode_varint(len(values)) + salt.to_bytes(8, 'big')
            + b''.join(values))


def decode_summary_v2(frame):
    if not isinstance(frame, bytes) or not 10 <= len(frame) <= 12 + 4 * MAX_TOKENS:
        raise ValueError('invalid summary frame size')
    if frame[0] != SUMMARY_V2_TAG:
        raise ValueError('unsupported summary header')
    count, off = decode_varint(frame, 1)
    if count > MAX_TOKENS or len(frame) != off + 8 + TOKEN32_BYTES * count:
        raise ValueError('summary count/length mismatch')
    salt = int.from_bytes(frame[off:off+8], 'big')
    off += 8
    tokens = [frame[i:i+4] for i in range(off, len(frame), 4)]
    if tokens != sorted(set(tokens)):
        raise ValueError('summary tokens must be strictly increasing')
    return Summary32(salt, frozenset(tokens))


def summary_v2_size(count):
    return 1 + len(encode_varint(count)) + 8 + TOKEN32_BYTES * count


def plan_frames_v2(ids, salt, quota):
    """Same schedule as compact.plan_frames, with 4-byte tokens and varint count."""
    if type(quota) is not int or quota < 0:
        raise ValueError('quota must be a nonnegative integer')
    tokens = sorted({fingerprint32(mid, salt) for mid in ids})
    fit = min(len(tokens), MAX_TOKENS)
    while fit and summary_v2_size(fit) > quota:
        fit -= 1
    if not tokens or not fit:
        return []
    packet = encode_summary_v2(salt, tokens[:fit])
    if len(tokens) <= fit and 2 * len(packet) <= quota:
        return [packet, packet]
    return [packet]


def decode_summary_any(frame):
    from .compact import decode_summary
    if isinstance(frame, bytes) and frame[:1] == bytes([SUMMARY_V2_TAG]):
        return decode_summary_v2(frame)
    return decode_summary(frame)


# ---------------------------------------------------------------- FRAGMENTS
FRAG_V1 = struct.Struct('>HBBiHH')  # 'DF', 1, 0, transferId, index, count
FRAG_V1_MAGIC = 0x4446
FRAG_V2 = struct.Struct('>BHBB')
FRAG_V2_TAG = 0xF2
MAX_FRAME_BYTES = 1024
MAX_FRAGMENTS = 128
MAX_VALUE_BYTES = 512


def fragment(frame, transfer_id, max_value_bytes=20, version=V1):
    header = FRAG_V1 if version == V1 else FRAG_V2 if version == V2 else None
    if header is None:
        raise ValueError('unsupported wire version')
    if not isinstance(frame, bytes) or not 1 <= len(frame) <= MAX_FRAME_BYTES:
        raise ValueError('Frame exceeds transport limit')
    if not header.size + 1 <= max_value_bytes <= MAX_VALUE_BYTES:
        raise ValueError('Invalid ATT value size')
    if version == V1 and not -2**31 <= transfer_id < 2**31:
        raise ValueError('transfer id out of range')
    if version == V2 and not 0 <= transfer_id <= 0xFFFF:
        raise ValueError('v2 transfer id must fit 16 bits')
    chunk = max_value_bytes - header.size
    count = -(-len(frame) // chunk)
    if count > MAX_FRAGMENTS:
        raise ValueError('Too many fragments for negotiated value size')
    out = []
    for index in range(count):
        part = frame[index * chunk:(index + 1) * chunk]
        if version == V1:
            out.append(FRAG_V1.pack(FRAG_V1_MAGIC, 1, 0, transfer_id, index, count) + part)
        else:
            out.append(FRAG_V2.pack(FRAG_V2_TAG, transfer_id, index, count) + part)
    return out


def decode_fragment(value):
    """Returns (version, transfer_id, index, count, chunk)."""
    if not isinstance(value, bytes) or len(value) > MAX_VALUE_BYTES:
        raise ValueError('Invalid fragment length')
    if value[:1] == bytes([FRAG_V2_TAG]):
        if len(value) < FRAG_V2.size + 1:
            raise ValueError('Invalid fragment length')
        _, tid, index, count = FRAG_V2.unpack_from(value)
        version, body = V2, value[FRAG_V2.size:]
    else:
        if len(value) < FRAG_V1.size + 1:
            raise ValueError('Invalid fragment length')
        magic, ver, flags, tid, index, count = FRAG_V1.unpack_from(value)
        if (magic, ver, flags) != (FRAG_V1_MAGIC, 1, 0):
            raise ValueError('Unsupported fragment header')
        version, body = V1, value[FRAG_V1.size:]
    if not 1 <= count <= MAX_FRAGMENTS or index >= count:
        raise ValueError('Invalid fragment index/count')
    return version, tid, index, count, body


def value_bytes_for_mtu(mtu):
    """Usable ATT value bytes for a negotiated ATT MTU: min(MTU-3, 512)."""
    if type(mtu) is not int or mtu < 23:
        raise ValueError('ATT MTU must be >= 23')
    return min(mtu - 3, MAX_VALUE_BYTES)


# ---------------------------------------------------------------- DIGEST v2
# 0xC3 | count varint | salt u64 | digest[8], digest = SHA256(salt_be8 || sorted
# v1 8-byte tokens)[:8]. A peer whose own digest (same salt) is equal may skip
# the summary exchange; a mismatch falls back to summaries. A false "equal"
# requires a 64-bit truncated-hash collision (~2^-64 per comparison) or a
# v1-token collision inside the sets (already part of the v0.3 approximation).
DIGEST_V2_TAG = 0xC3


def inventory_digest(ids, salt):
    from .compact import fingerprint
    tokens = sorted({fingerprint(mid, salt) for mid in ids})
    return len(tokens), hashlib.sha256(salt.to_bytes(8, 'big') + b''.join(tokens)).digest()[:8]


def encode_digest_v2(ids, salt):
    count, digest = inventory_digest(ids, salt)
    return bytes([DIGEST_V2_TAG]) + encode_varint(count) + salt.to_bytes(8, 'big') + digest


def decode_digest_v2(frame):
    if not isinstance(frame, bytes) or not 18 <= len(frame) <= 20 or frame[0] != DIGEST_V2_TAG:
        raise ValueError('invalid digest frame')
    count, off = decode_varint(frame, 1)
    if count > MAX_TOKENS or len(frame) != off + 16:
        raise ValueError('digest length mismatch')
    return count, int.from_bytes(frame[off:off+8], 'big'), frame[off+8:]
