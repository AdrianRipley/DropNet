# SPDX-License-Identifier: GPL-3.0-or-later
"""Local limits (SPEC 8 and 11). All clock arguments are milliseconds."""
from collections import Counter, deque
from dataclasses import dataclass

HOUR = 3_600_000
WINDOW = 600_000


@dataclass(frozen=True)
class Limits:
    envelopes: int
    receipts: int
    remembered: int
    room: int
    stored: int
    share: int
    ceiling: int
    tries: int
    links: int
    file_items: int
    peer_tries: int
    new_receipts: int
    incoming: int
    per_contact: int = 10_000
    travelling: int = 200
    delivered: int = 100_000


PHONE = Limits(2048, 4096, 4096, 64, 256, 8, 512, 512, 3, 4096, 256, 1024, 2)
ALWAYS_ON = Limits(20_000, 40_000, 40_000, 256, 2048, 32, 4096, 4096, 16, 40_000, 2048, 8192, 12)


def expiry(now, days, rng):
    if days not in (1, 3, 7):
        raise ValueError('invalid lifetime')
    spread = (6 if days == 1 else 12) * HOUR
    return (now + days * 24 * HOUR + rng.randint(-spread, spread) + HOUR - 1) // HOUR


def offers(ids, count, rng):
    pool = list(ids)
    return rng.sample(pool, min(count, len(pool)))


def eviction(largest, mine, now):
    """Minimum occupancy and latest eligible arrival, or no age restriction for a larger group."""
    if mine is None or largest > mine + 1:
        return largest, None
    return mine, now - 2 * HOUR


class Budget:
    """Reservations count against both windows until consumed or returned."""

    def __init__(self, limits):
        self.limits = limits
        self.reserved = 0
        self.attempts = deque()
        self.charged = Counter()
        self.receipts = deque()
        self.stored = deque()
        self.by_label = Counter()

    def reserve(self, now, label):
        while self.attempts and self.attempts[0][0] <= now - WINDOW:
            _, old = self.attempts.popleft()
            self._free(old, 1)
        free = self.limits.tries - len(self.attempts) - self.reserved
        room = min(self.limits.room, free, self.limits.peer_tries - self.charged[label])
        room = 1 << (room.bit_length() - 1) if room >= 4 else 0
        self.reserved += room
        if room:
            self.charged[label] += room
        return room

    def _free(self, label, n):
        self.charged[label] -= n
        if not self.charged[label]:
            del self.charged[label]

    def release(self, label, n):
        self.reserved -= n
        if n:
            self._free(label, n)

    def consume(self, now, label):
        self.reserved -= 1
        self.attempts.append((now, label))

    def receipt_room(self, now):
        while self.receipts and self.receipts[0] <= now - WINDOW:
            self.receipts.popleft()
        return self.limits.new_receipts - len(self.receipts)

    def can_store(self, now, label):
        while self.stored and self.stored[0][0] <= now - WINDOW:
            _, old = self.stored.popleft()
            self.by_label[old] -= 1
            if not self.by_label[old]:
                del self.by_label[old]
        used = len(self.stored)
        return used < self.limits.stored or (used < self.limits.ceiling and self.by_label[label] < self.limits.share)

    def record(self, now, label):
        self.stored.append((now, label))
        self.by_label[label] += 1
