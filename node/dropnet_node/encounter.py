# SPDX-License-Identifier: GPL-3.0-or-later
"""One encounter with one neighbour as a pure state machine (protocol/SPEC.md, sections 6 to 8).

The engine knows nothing about radios, sockets, threads or storage. A link feeds it frames and sends
what `poll` gives, asking for the next frame only when the previous one has left: silence is measured
by it. `node` answers questions about what is carried:

    inventory()              dict id -> (ENVELOPE or RECEIPT, expires), every id the node knows; live ones count
    room(via)                how many DATA it is ready to receive from this neighbour
    envelope(id)             envelope that is still alive, carried and not closed, or None
    receipt(id)              receipt, or None
    choose(ids, count)       at most `count` of these ids, in the order in which to offer them
    admit(envelope, via)     REFUSED, STORED (durably) or KNOWN
    consider(envelope)       try to open it; called after the answer has been queued
    learn(receipt, via)      take over a valid receipt; ignores one outside its time window
    taken(id)                a neighbour stored an envelope offered by this node
"""
import hashlib
import os
from collections import deque
from dataclasses import dataclass
from itertools import islice

from .envelope import ENVELOPE, MAX_AHEAD_HOURS, RECEIPT
from .frames import (BITMAP_BYTES, CUT, END, GO_ON, KNOWN, RECEIPTS_PER_FRAME, REFUSED, STORED, TOKENS_PER_LIST, Ack,
                     Data, Diff, Done, Hello, List, Missing, Receipts, Sketch, bitmap, bits, decode)

MAX_LISTED = 100_000
MAX_RECEIPTS = 256
MAX_ROOM = 256
WINDOW = 4
REFUSALS = 4
_LISTING = object()  # the lister's turn: no frame may arrive


@dataclass(frozen=True)
class Limits:
    listed: int = 10_240
    listing_seconds: float = 30
    hello_seconds: float = 8
    silence_seconds: float = 20
    total_seconds: float = 90
    linger_seconds: float = 5


def digest(nonce, inventory):
    h = hashlib.sha256(b'DropNet/inv/4' + nonce)
    for key in sorted(inventory):
        h.update(bytes([inventory[key][0]]) + key)
    return h.digest()[:8]


def link_salt(initiator_nonce, responder_nonce):
    return hashlib.sha256(b'DropNet/link/4' + initiator_nonce + responder_nonce).digest()[:16]


def token(salt, tag, key):
    return int.from_bytes(hashlib.sha256(salt + bytes([tag]) + key).digest()[:4], 'big')


def sketch(tokens, b):
    values = [0] * (1 << b)
    for t in tokens:
        values[t >> (32 - b)] ^= t
    return tuple(values)


class Encounter:
    def __init__(self, node, initiator, hour, via=None, nonce=None, limits=Limits(), *, live_snapshot=None):
        self.node, self.initiator, self.via, self.limits = node, initiator, via, limits
        self.outbox = deque()
        self.closed = None  # reason once the link must be closed; 'done' after a complete encounter
        self.peer = None
        self.received = 0  # DATA frames so far, to give back the rest of the room
        # A store can share an immutable snapshot already filtered for this hour.
        if live_snapshot is None:
            live_snapshot = {key: entry for key, entry in node.inventory().items()
                             if hour < entry[1] <= hour + MAX_AHEAD_HOURS}
        self._inventory = live_snapshot
        self._room = node.room(via)
        nonce = os.urandom(8) if nonce is None else nonce
        self._hello = Hello(nonce, hour, len(self._inventory).bit_length(), self._room, digest(nonce, self._inventory))
        self._waiting = Hello  # the only kind of frame that may arrive; None from the transfer on
        self._started = self._active = self._completed = None
        self._receipts_in = self._refusals = 0
        self._queued = deque()
        self._unanswered = set()
        self._receipts, self._offers = deque(), deque()
        self._done_sent = self._done_received = False

    # Events

    def start(self, now):
        self._started = self._active = now
        if self.initiator:
            self._send(self._hello)

    def receive(self, raw, now):
        if self.closed:
            return
        self._active = now
        try:
            frame = decode(raw)
            if self._waiting is not None:
                if type(frame) is not self._waiting:
                    raise ValueError('unexpected frame')
                self._PREPARE[type(frame)](self, frame)
            elif type(frame) in self._TRANSFER:
                self._TRANSFER[type(frame)](self, frame)
            else:
                raise ValueError('unexpected frame')
            self._pump(now)
        except ValueError as exc:
            self._abandon(f'error: {exc}')

    def poll(self, now):
        """The next frame to send, or None. When `closed` is set, close the link after sending what is left."""
        if not self.ready:
            return None
        if not self.outbox:
            self._list(now)
        self._active = now
        frame = self.outbox.popleft()
        if frame[0] == 6:
            # Queued DATA occupies the window, but cannot be acknowledged until handed to the link.
            self._unanswered.add(self._queued.popleft())
        return frame

    @property
    def ready(self):
        """True while `poll` has a frame to give."""
        return bool(self.outbox) or self._waiting is _LISTING and not self.closed

    def withdraw(self, key, now):
        """The envelope that `poll` has just given does not leave after all: another one may take its place."""
        self._unanswered.discard(key)
        self._pump(now)

    def tick(self, now):
        if self.closed or self._started is None:
            return
        if self._completed is not None:
            if now - self._completed >= self.limits.linger_seconds:
                self.closed = 'done'
        elif now - self._started >= self.limits.total_seconds:
            self._abandon('time over')
        elif self.peer is None and now - self._started >= self.limits.hello_seconds \
                or now - self._active >= self.limits.silence_seconds:
            self._abandon('silence')

    def _abandon(self, reason):
        self.release_comparison()
        self.closed = reason
        self.outbox.clear()
        self._queued.clear()

    # Comparing inventories

    def release_comparison(self):
        """A transfer or a disconnected session no longer needs the two inventories."""
        self._inventory = self._entries = self._listed = self._to_list = self._bitmap = None

    def _on_hello(self, hello):
        self.peer = hello
        if not self.initiator:
            self._send(self._hello)
        inventory, self._inventory = self._inventory, None
        if digest(hello.nonce, inventory) == hello.digest:
            self._waiting = None
            return
        nonces = (self._hello.nonce, hello.nonce)
        self._salt = link_salt(*(nonces if self.initiator else reversed(nonces)))
        hours = (self._hello.hour, hello.hour)
        self._entries = sorted((token(self._salt, tag, key), tag, key) for key, (tag, expires) in inventory.items()
                               if max(hours) < expires <= min(hours) + MAX_AHEAD_HOURS)
        if (self._hello.size, not self.initiator) < (hello.size, self.initiator):
            self._b = next(b for b in range(8) if b == 7 or len(self._entries) <= 16 << b)
            self._send(Sketch(sketch((t for t, _, _ in self._entries), self._b)))
            self._waiting = Diff
        else:
            self._waiting = Sketch

    def _on_sketch(self, frame):
        self._b = len(frame.values).bit_length() - 1
        own = sketch((t for t, _, _ in self._entries), self._b)
        self._differs = [a != b for a, b in zip(own, frame.values)]
        self._send(Diff(bitmap(self._differs)))
        self._listed = []
        self._waiting = List

    def _on_diff(self, frame):
        differs = bits(frame.bits, 1 << self._b)
        self._to_list = sorted({t for t, _, _ in self._entries if differs[t >> (32 - self._b)]})
        self._listed = []
        self._waiting = _LISTING

    def _list(self, now):
        """The next frame of the list, made only when it can leave: a slow link gets a shorter list."""
        at, whole = len(self._listed), len(self._to_list)
        late = now - self._started >= self.limits.listing_seconds
        stop = min(at + TOKENS_PER_LIST, whole, self.limits.listed)
        end = END if stop == whole else CUT if late or stop == self.limits.listed else GO_ON
        self._listed += self._to_list[at:stop]
        self._send(List(end, tuple(self._to_list[at:stop])))
        if end != GO_ON:
            self._bitmap = b''
            self._waiting = Missing

    def _on_list(self, frame):
        if self._listed and (not frame.tokens or frame.tokens[0] <= self._listed[-1]) \
                or len(self._listed) + len(frame.tokens) > MAX_LISTED:
            raise ValueError('LIST')
        self._listed += frame.tokens
        if frame.end == GO_ON:
            return
        limit = self._listed[-1] if frame.end == CUT else 0xFFFFFFFF
        listed, offers = set(self._listed), []
        missing_tokens = listed.copy()
        for t, tag, key in self._entries:
            missing_tokens.discard(t)
            if tag == RECEIPT and missing_tokens:
                missing_tokens.discard(token(self._salt, ENVELOPE, key))
            if t in listed or t > limit or not self._differs[t >> (32 - self._b)]:
                continue
            if tag == RECEIPT:
                self._receipts.append(key)
            elif not listed or token(self._salt, RECEIPT, key) not in listed:
                offers.append(key)
        missing = bitmap([t in missing_tokens for t in self._listed])
        for at in range(0, len(missing) or 1, BITMAP_BYTES):
            self._send(Missing(END if at + BITMAP_BYTES >= len(missing) else GO_ON, missing[at:at + BITMAP_BYTES]))
        self._transfer(offers)

    def _on_missing(self, frame):
        self._bitmap += frame.bits
        size = (len(self._listed) + 7) // 8
        if self._listed and not frame.bits or len(self._bitmap) > size:
            raise ValueError('MISSING')
        if frame.end == GO_ON:
            if len(self._bitmap) == size:
                raise ValueError('MISSING')
            return
        missing = {t for t, flag in zip(self._listed, bits(self._bitmap, len(self._listed))) if flag}
        wanted = [(tag, key) for t, tag, key in self._entries if t in missing]
        self._receipts.extend(key for tag, key in wanted if tag == RECEIPT)
        self._transfer([key for tag, key in wanted if tag == ENVELOPE])

    # Transfer

    def _transfer(self, offers):
        self.release_comparison()
        self._offers.extend(self.node.choose(offers, min(self.peer.room, MAX_ROOM)))
        self._waiting = None

    def _on_data(self, frame):
        self.received += 1
        if self._done_received or self.received > self._room:
            raise ValueError('DATA')
        self._send(Ack(frame.envelope.id, self.node.admit(frame.envelope, self.via)))
        self.node.consider(frame.envelope)

    def _on_ack(self, frame):
        if frame.id not in self._unanswered:
            raise ValueError('ACK')
        self._unanswered.remove(frame.id)
        self._refusals = self._refusals + 1 if frame.status == REFUSED else 0
        if self._refusals >= REFUSALS:
            self._offers.clear()
        if frame.status == STORED:
            self.node.taken(frame.id)

    def _on_receipts(self, frame):
        self._receipts_in += len(frame.receipts)
        if self._done_received or self._receipts_in > MAX_RECEIPTS:
            raise ValueError('RECEIPTS')
        for receipt in frame.receipts:
            self.node.learn(receipt, self.via)

    def _on_done(self, frame):
        if self._done_received:
            raise ValueError('DONE')
        self._done_received = True

    _PREPARE = {Hello: _on_hello, Sketch: _on_sketch, Diff: _on_diff, List: _on_list, Missing: _on_missing}
    _TRANSFER = {Data: _on_data, Ack: _on_ack, Receipts: _on_receipts, Done: _on_done}

    def _pump(self, now):
        if self._waiting is not None:
            return
        if self._receipts:
            held = list(islice((r for r in map(self.node.receipt, self._receipts) if r is not None), MAX_RECEIPTS))
            self._receipts.clear()
            for at in range(0, len(held), RECEIPTS_PER_FRAME):
                self._send(Receipts(tuple(held[at:at + RECEIPTS_PER_FRAME])))
        while self._offers and len(self._queued) + len(self._unanswered) < WINDOW:
            envelope = self.node.envelope(self._offers.popleft())
            if envelope is not None:
                self._queued.append(envelope.id)
                self._send(Data(envelope))
        if not self._done_sent and not self._offers and not self._queued and not self._unanswered:
            self._send(Done())
            self._done_sent = True
        if self._done_sent and self._done_received and self._completed is None:
            self._completed = now
            if self.initiator:
                self.closed = 'done'

    def _send(self, frame):
        self.outbox.append(frame.encode())

    @property
    def complete(self):
        """Both sides said DONE; the responder waits for the initiator to close the link."""
        return self._completed is not None


__all__ = ['Encounter', 'Limits', 'KNOWN', 'REFUSED', 'STORED', 'digest', 'link_salt', 'sketch', 'token']
