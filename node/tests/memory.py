# SPDX-License-Identifier: GPL-3.0-or-later
"""A node kept in memory, without policy, for tests of the encounter engine."""
import random

from dropnet_node.envelope import ENVELOPE, ENVELOPE_SIZES, HEADER_BYTES, RECEIPT, Envelope, commit_of
from dropnet_node.frames import KNOWN, REFUSED, STORED

HOUR = 494_000


def fake_envelope(rng, token, expires=HOUR + 72, size=ENVELOPE_SIZES[0]):
    """An envelope that nobody can open: enough for everything that carriers do."""
    header = bytes([ENVELOPE]) + commit_of(token) + expires.to_bytes(4, 'big')
    return Envelope(header + rng.randbytes(size - HEADER_BYTES))


class MemoryNode:
    """`space` is the number of envelopes of others it still stores before it refuses them."""

    def __init__(self, room=64, space=10**9):
        self.envelopes, self.receipts, self.remembered = {}, {}, {}
        self.room_left, self.space = room, space
        self.considered, self.taken_ids = [], []

    def add(self, envelope):
        self.envelopes[envelope.id] = envelope

    def remember(self, envelope):
        self.remembered[envelope.id] = envelope.expires

    def close(self, receipt):
        self.receipts[receipt.id] = receipt
        self.envelopes.pop(receipt.id, None)
        self.remembered.pop(receipt.id, None)

    def inventory(self):
        return {**{k: (ENVELOPE, expires) for k, expires in self.remembered.items()},
                **{k: (ENVELOPE, e.expires) for k, e in self.envelopes.items()},
                **{k: (RECEIPT, r.expires) for k, r in self.receipts.items()}}

    def room(self, via):
        return self.room_left

    def envelope(self, key):
        return self.envelopes.get(key)

    def receipt(self, key):
        return self.receipts.get(key)

    def choose(self, ids, count):
        return sorted(ids)[:count]

    def admit(self, envelope, via):
        if envelope.id in self.inventory():
            return KNOWN
        if not self.space:
            return REFUSED
        self.space -= 1
        self.add(envelope)
        return STORED

    def consider(self, envelope):
        self.considered.append(envelope.id)

    def learn(self, receipt, via):
        self.close(receipt)

    def taken(self, key):
        self.taken_ids.append(key)


def run(a, b, now=0.0, limit=100_000, rng=None):
    """Carries frames between two engines, one at a time in random order. Returns the frames delivered."""
    rng = rng or random.Random(0)
    a.start(now)
    b.start(now)
    log = []
    for _ in range(limit):
        ready = [side for side in (a, b) if side.ready]
        if not ready:
            break
        side = rng.choice(ready)
        frame = side.poll(now)
        log.append(('I' if side.initiator else 'R', frame))
        (b if side is a else a).receive(frame, now)
        if a.closed not in (None, 'done') or b.closed not in (None, 'done'):
            break
    return log
