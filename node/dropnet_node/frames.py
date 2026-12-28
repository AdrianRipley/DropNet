# SPDX-License-Identifier: GPL-3.0-or-later
"""Frames of an encounter and how links carry them (protocol/SPEC.md, sections 7 and 9)."""
from dataclasses import dataclass

from .envelope import ENVELOPE_SIZES, RECEIPT_BYTES, Envelope, Receipt

VERSION = 4
MAX_FRAME_BYTES = 1024
MAX_VALUE_BYTES = 512
MAX_HELLO_BYTES = 64
TOKENS_PER_LIST = 255
BITMAP_BYTES = 1022
RECEIPTS_PER_FRAME = 19
GO_ON, END, CUT = 0, 1, 2
REFUSED, STORED, KNOWN = 0, 1, 2
FILE_MAGIC = b'DropNet4'
MAX_FILE_ITEMS = 100_000


@dataclass(frozen=True)
class Hello:
    """`size` is the number of significant bits of the number of entries in the inventory."""
    nonce: bytes
    hour: int
    size: int
    room: int
    digest: bytes

    def encode(self):
        return (bytes([1, VERSION, 0]) + self.nonce + self.hour.to_bytes(4, 'big')
                + bytes([self.size]) + self.room.to_bytes(2, 'big') + self.digest)


@dataclass(frozen=True)
class Sketch:
    values: tuple

    def encode(self):
        return bytes([2, len(self.values).bit_length() - 1]) + _u32s(self.values)


@dataclass(frozen=True)
class Diff:
    bits: bytes

    def encode(self):
        return b'\x03' + self.bits


@dataclass(frozen=True)
class List:
    """`end` is GO_ON, END or CUT; after CUT the entries above the last token wait for another encounter."""
    end: int
    tokens: tuple

    def encode(self):
        return bytes([4, self.end]) + _u32s(self.tokens)


@dataclass(frozen=True)
class Missing:
    end: int
    bits: bytes

    def encode(self):
        return bytes([5, self.end]) + self.bits


@dataclass(frozen=True)
class Data:
    envelope: Envelope

    def encode(self):
        return b'\x06' + self.envelope.raw


@dataclass(frozen=True)
class Ack:
    id: bytes
    status: int

    def encode(self):
        return b'\x07' + self.id + bytes([self.status])


@dataclass(frozen=True)
class Receipts:
    receipts: tuple

    def encode(self):
        return b'\x08' + b''.join(r.raw for r in self.receipts)


@dataclass(frozen=True)
class Done:
    def encode(self):
        return b'\x09'


def _u32s(values):
    return b''.join(v.to_bytes(4, 'big') for v in values)


def _split_u32s(data):
    return tuple(int.from_bytes(data[i:i + 4], 'big') for i in range(0, len(data), 4))


def decode(frame):
    """Returns the frame object or raises ValueError."""
    if not 1 <= len(frame) <= MAX_FRAME_BYTES:
        raise ValueError('frame size')
    kind, body = frame[0], frame[1:]
    if kind == 1:
        if not 25 <= len(body) < MAX_HELLO_BYTES or body[0] != VERSION or body[14] > 32:
            raise ValueError('HELLO')
        return Hello(body[2:10], int.from_bytes(body[10:14], 'big'), body[14], int.from_bytes(body[15:17], 'big'),
                     body[17:25])
    if kind == 2:
        if not body or body[0] > 7 or len(body) != 1 + (4 << body[0]):
            raise ValueError('SKETCH')
        return Sketch(_split_u32s(body[1:]))
    if kind == 3:
        if not 1 <= len(body) <= 16:
            raise ValueError('DIFF')
        return Diff(body)
    if kind == 4:
        tokens = _split_u32s(body[1:])
        if not body or body[0] > CUT or len(body) % 4 != 1 or len(tokens) > TOKENS_PER_LIST \
                or body[0] == GO_ON and len(tokens) != TOKENS_PER_LIST or body[0] == CUT and not tokens \
                or any(a >= b for a, b in zip(tokens, tokens[1:])):
            raise ValueError('LIST')
        return List(body[0], tokens)
    if kind == 5:
        if not body or body[0] > END or len(body) > 1 + BITMAP_BYTES \
                or body[0] == GO_ON and len(body) != 1 + BITMAP_BYTES:
            raise ValueError('MISSING')
        return Missing(body[0], body[1:])
    if kind == 6:
        return Data(Envelope(body))
    if kind == 7:
        if len(body) != 17 or body[16] > KNOWN:
            raise ValueError('ACK')
        return Ack(body[:16], body[16])
    if kind == 8 and body:
        return Receipts(tuple(Receipt(body[i:i + RECEIPT_BYTES]) for i in range(0, len(body), RECEIPT_BYTES)))
    if kind == 9 and not body:
        return Done()
    raise ValueError('unknown frame')


def bitmap(flags):
    out = bytearray((len(flags) + 7) // 8)
    for i, flag in enumerate(flags):
        if flag:
            out[i // 8] |= 0x80 >> i % 8
    return bytes(out)


def bits(data, count):
    """The first `count` bits; ValueError unless the size is exact and the padding zero."""
    if len(data) != (count + 7) // 8 or count % 8 and data[-1] & (0xFF >> count % 8):
        raise ValueError('bitmap')
    return [bool(data[i // 8] & 0x80 >> i % 8) for i in range(count)]


class Splitter:
    """Cuts frames into GATT values; one per direction and link."""

    def __init__(self):
        self._counter = 0

    def split(self, frame, value_size):
        if not 1 <= len(frame) <= MAX_FRAME_BYTES or not 2 <= value_size <= MAX_VALUE_BYTES:
            raise ValueError('frame or value size')
        room = value_size - 1
        values = []
        for at in range(0, len(frame), room):
            last = at + room >= len(frame)
            values.append(bytes([self._counter | (0x80 if last else 0)]) + frame[at:at + room])
            self._counter = (self._counter + 1) % 128
        return values


class Joiner:
    """Rebuilds frames from GATT values; ValueError means that the link must be closed."""

    def __init__(self):
        self._counter = 0
        self._frame = bytearray()

    def add(self, value):
        if not 2 <= len(value) <= MAX_VALUE_BYTES or value[0] & 0x7F != self._counter \
                or len(self._frame) + len(value) - 1 > MAX_FRAME_BYTES:
            raise ValueError('value')
        self._counter = (self._counter + 1) % 128
        self._frame += value[1:]
        if not value[0] & 0x80:
            if len(self._frame) == MAX_FRAME_BYTES:
                raise ValueError('no room for another value')
            return None
        frame, self._frame = bytes(self._frame), bytearray()
        return frame


def write_file(items):
    return FILE_MAGIC + b''.join(len(i.raw).to_bytes(2, 'big') + i.raw for i in items)


def read_file(data):
    """Yields the envelopes and receipts of a .dropnet file; ValueError at the first damaged item, after the good ones.

    Items of other sizes belong to later versions and are skipped.
    """
    if data[:8] != FILE_MAGIC:
        raise ValueError('not a DropNet file')
    at = 8
    for _ in range(MAX_FILE_ITEMS):
        if at == len(data):
            return
        size = int.from_bytes(data[at:at + 2], 'big')
        item = data[at + 2:at + 2 + size]
        if not 1 <= size <= MAX_FRAME_BYTES or len(item) != size:
            raise ValueError('damaged file')
        if size == RECEIPT_BYTES:
            yield Receipt(item)
        elif size in ENVELOPE_SIZES:
            yield Envelope(item)
        at += 2 + size
