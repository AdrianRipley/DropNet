# SPDX-License-Identifier: GPL-3.0-or-later
"""Fast in-memory model of one DropNet town, to compare protocol rules before fixing them.

It models the older 0.6.0-dev queue, encounter and pause rules on top of town.py.
Message sets are integer bit masks: bit i is message i, in creation order. All
messages live 72 h, so creation order is also expiry order. Nothing here is a radio
measurement; the assumptions are listed in NETWORK_DESIGN_STUDY.md.
"""
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from itertools import compress
import random

from .core import finite
from .town import DAY, HOUR, TTL

MAX_LINKS = 3
MAX_OFFERS = 56
MAX_STORED = 32
MAX_REFUSALS = 4
COVER = 8
WINDOW = 600.0
WINDOW_STORED = 128
WINDOW_RESERVED = 8
WINDOW_CEILING = 512
MAX_STAY = 48 * 3600
MIN_STAY = 2 * 3600
ENCOUNTER_SECONDS = 90.0
LINK_BYTES = 65536
PAUSE, IDLE_MAX, FAILED_MAX, JITTER = 10.0, 300.0, 60.0, 3.0
ACK_BYTES = 23                   # ACK packet plus its fragment header, per message frame
CONTROL_BYTES = 64               # HELLO, DIGEST, READY, DONE of one side
TOKEN_BYTES, TOKENS, TOKEN_HEADER = 4, 253, 17
RECEIPT_BYTES = 70
RECEIPTS_PER_LINK = 256          # per direction
PURGE = 600.0

MOVED, IDLE, FAILED = 0, 1, 2
_LEAVE, _ARRIVE, _CREATE, _RECEIPT, _OPEN, _SAMPLE, _WAKE = range(7)
_BITS = bytes.maketrans(b'01', b'\0\1')


@dataclass(frozen=True)
class Design:
    """One set of protocol rules. Defaults: rules of 0.6.0-dev."""
    hop_limit: int | None = 11            # None: no hop counter
    hidden: bool = False                  # the recipient carries its copy like everyone else
    receipts: tuple | None = None         # (min, max) seconds before the recipient emits one
    queue: int = 512
    fixed_queue: int = 20000
    memory: int | None = None             # remembered IDs; None: twice the queue
    ios: float = 0.0                      # share of phones that are iPhones
    summary: str = 'full'                 # 'full': 4 bytes per known ID; 'delta': only the difference
    relay: bool = True                    # False: only sender-to-recipient encounters
    fail: float = 0.2                     # connections that fail
    rate: float = 5000.0                  # useful bytes per second, both directions together
    connect: float = 3.0
    scan_active: tuple = (1.0, 9.0)       # seconds to find a neighbour after recent activity
    scan_idle: tuple = (1.0, 30.0)
    jitter: float = JITTER

    def __post_init__(self):
        for value in (self.queue, self.fixed_queue, self.memory, self.hop_limit):
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError('invalid queue, memory or hop limit')
        if (self.queue is None or self.fixed_queue is None or self.summary not in ('full', 'delta')
                or not all(finite(v) for v in (self.ios, self.fail, self.rate, self.connect, self.jitter))
                or not 0 <= self.ios <= 1 or not 0 <= self.fail <= 1 or self.rate <= 0
                or self.connect < 0 or self.jitter < 0):
            raise ValueError('invalid design')
        for bounds in (self.scan_active, self.scan_idle, (1, 1) if self.receipts is None else self.receipts):
            if (not isinstance(bounds, (tuple, list)) or len(bounds) != 2
                    or not all(finite(v) for v in bounds) or not 0 < bounds[0] <= bounds[1]):
                raise ValueError('invalid time range')


def bits(mask):
    """Set bit positions, ascending."""
    if mask < 0:
        raise ValueError('negative message mask')
    if mask.bit_count() > 24:
        text = format(mask, 'b').encode().translate(_BITS)
        return list(compress(range(len(text) - 1, -1, -1), text))[::-1]
    found = []
    while mask:
        low = mask & -mask
        found.append(low.bit_length() - 1)
        mask ^= low
    return found


def summary_bytes(count):
    return TOKEN_BYTES * count + TOKEN_HEADER * (-(-count // TOKENS))


class Node:
    """Queue, memory and quotas of one device."""
    __slots__ = ('cap', 'memory', 'have', 'own', 'seen', 'known', 'stuck', 'receipts', 'info', 'fifo', 'seenq',
                 'count', 'gfifo', 'gheap', 'window', 'used', 'by', 'purged', 'revision', 'pauses', 'links',
                 'place', 'until', 'wake', 'active', 'ios', 'opens', 'replay', 'expired', 'inflight')

    def __init__(self, cap, memory, replay=False):
        self.cap, self.memory = cap, memory
        self.replay, self.expired, self.inflight = replay, 0, []
        self.have = self.own = self.seen = self.known = self.stuck = self.receipts = 0
        # id -> stored second << 32 | via << 16 | shown hops << 8 | real hops; real hops are 0 only for own messages.
        self.info = {}
        self.fifo = deque()         # relayed copies, stored second << 24 | id, may hold stale entries
        self.seenq = deque()
        self.count = {}             # relayed copies per neighbour
        self.gfifo = self.gheap = None
        self.window, self.used, self.by = -WINDOW, 0, {}
        self.purged = 0.0
        self.revision = 0
        self.pauses = {}
        self.links = []
        self.place = None
        self.until = 0.0
        self.wake = float('inf')
        self.active = -1e9
        self.ios = False
        self.opens = ()

    def remove(self, i):
        entry = self.info.pop(i)
        bit = 1 << i
        self.have ^= bit
        if self.stuck:
            self.stuck &= ~bit
        if entry & 255:
            self.count[entry >> 16 & 0xFFFF] -= 1
        else:
            self.own ^= bit

    def refresh(self):
        self.known = self.have | self.seen | self.receipts

    def purge(self, now, expired):
        """Drop expired state and copies carried for others longer than 48 h."""
        fifo, info = self.fifo, self.info
        limit = int(now) - MAX_STAY
        dropped = False
        while fifo and fifo[0] >> 24 <= limit:
            entry = fifo.popleft()
            i = entry & 0xFFFFFF
            if i in info and info[i] >> 32 == entry >> 24 and info[i] & 255:
                self.remove(i)
                dropped = True
        if (now - self.purged >= PURGE if self.replay else expired > self.expired):
            self.purged = now
            self.expired = expired
            for i in bits(self.have & ((1 << expired) - 1)):
                self.remove(i)
            self.seen = self.seen >> expired << expired
            self.receipts = self.receipts >> expired << expired
            dropped = True
        if dropped:
            self.refresh()

    def _groups(self):
        """Per-neighbour order, needed only once the queue has been full."""
        self.gfifo, self.gheap = {}, {}
        for entry in self.fifo:
            i = entry & 0xFFFFFF
            stored = self.info.get(i)
            if stored is not None and stored >> 32 == entry >> 24 and stored & 255:
                via = stored >> 16 & 0xFFFF
                self.gfifo.setdefault(via, deque()).append(entry)
                self.gheap.setdefault(via, []).append(i)
        for heap in self.gheap.values():
            heapify(heap)

    def _soonest(self, via):
        heap = self.gheap[via]
        while True:
            i = heap[0]
            entry = self.info.get(i)
            if entry is not None and entry >> 16 & 0xFFFF == via and entry & 255:
                return i
            heappop(heap)

    def _oldest(self, via):
        fifo = self.gfifo[via]
        while True:
            entry = fifo[0]
            stored = self.info.get(entry & 0xFFFFFF)
            if stored is not None and stored >> 32 == entry >> 24 and stored >> 16 & 0xFFFF == via and stored & 255:
                return entry
            fifo.popleft()

    def victim(self, via, now):
        """EvictionPolicy.plan for one relayed copy; None refuses the incoming one."""
        if self.gfifo is None:
            self._groups()
        mine = self.count.get(via, 0)
        size = max(self.count.values(), default=0)
        if not size:
            return None
        if size > mine + 1:
            return self._soonest(next(key for key, n in self.count.items() if n == size))
        fifo = self.fifo
        while True:
            entry = fifo[0]
            stored = self.info.get(entry & 0xFFFFFF)
            if stored is not None and stored >> 32 == entry >> 24 and stored & 255:
                break
            fifo.popleft()
        if now - (entry >> 24) < MIN_STAY:
            return None
        if self.count[stored >> 16 & 0xFFFF] >= mine:
            return entry & 0xFFFFFF
        oldest = 1 << 62
        info, gfifo = self.info, self.gfifo
        for key, n in self.count.items():
            if n and n >= mine and gfifo[key][0] >> 24 <= oldest >> 24:
                entry = gfifo[key][0]
                stored = info.get(entry & 0xFFFFFF)
                if stored is None or stored >> 32 != entry >> 24 or stored >> 16 & 0xFFFF != key or not stored & 255:
                    entry = self._oldest(key)
                if entry < oldest:
                    oldest = entry
        return oldest & 0xFFFFFF if now - (oldest >> 24) >= MIN_STAY else None

    def store(self, i, via, shown, real, now):
        """Queue a relayed copy; masks other than [stuck] are updated by the caller. False: refused."""
        if len(self.info) >= self.cap:
            loser = self.victim(via, now)
            if loser is None:
                return False
            self.remove(loser)
        second = int(now)
        self.info[i] = second << 32 | via << 16 | shown << 8 | real
        entry = second << 24 | i
        self.fifo.append(entry)
        self.count[via] = self.count.get(via, 0) + 1
        if self.gfifo is not None:
            self.gfifo.setdefault(via, deque()).append(entry)
            heappush(self.gheap.setdefault(via, []), i)
        return True

    def create(self, i, now):
        """A message written here displaces the relayed copy closest to expiry; own copies never leave."""
        if len(self.info) >= self.cap:
            if self.gfifo is None:
                self._groups()
            tops = [self._soonest(via) for via, n in self.count.items() if n]
            if not tops:
                return False
            self.remove(min(tops))
        self.info[i] = int(now) << 32
        self.have |= 1 << i
        self.own |= 1 << i
        self.remember([i], 0)
        self.revision += 1
        return True

    def remember(self, ids, expired):
        if not self.replay and expired:
            self.seen = self.seen >> expired << expired
        mask = 0
        for i in ids:
            mask |= 1 << i
        fresh = mask & ~self.seen
        self.seenq.extend(ids if fresh == mask else bits(fresh))
        self.seen |= mask
        if len(self.seenq) > self.memory:
            count = self.seen.bit_count()
            while count > self.memory:
                i = self.seenq.popleft()
                if i >= expired and self.seen >> i & 1:
                    self.seen ^= 1 << i
                    count -= 1
        self.refresh()

    def available(self, mask, now):
        """A simultaneous incoming link cannot take a copy that has yet to arrive."""
        if self.inflight:
            self.inflight = [(end, ids) for end, ids in self.inflight if end > now]
            for _, ids in self.inflight:
                mask &= ~ids
        return mask

    def quota(self, now, via):
        """Copies this neighbour may still store in the present ten-minute window."""
        if now - self.window >= WINDOW:
            self.window, self.used = now, 0
            self.by.clear()
        reserved = min(WINDOW_RESERVED - self.by.get(via, 0), WINDOW_CEILING - self.used)
        return max(WINDOW_STORED - self.used, reserved, 0)


def simulate(town, design=Design(), seed=0, trace=None, *, replay=False):
    """Run one town. Use replay only to reproduce the original published studies."""
    rng = random.Random(f'net/{seed}')
    uniform, chance = rng.uniform, rng.random
    phones, horizon, messages = town.phones, town.horizon, town.messages
    created = [m[0] for m in messages]
    if (not finite(horizon) or horizon <= 0 or type(phones) is not int
            or not 0 < phones <= len(town.stays) <= 2**16
            or len(messages) > 2**24 or any(t < s for s, t in zip(created, created[1:]))
            or any(not finite(t) or not 0 <= t < horizon or type(a) is not int or type(b) is not int
                   or not 0 <= a < phones or not 0 <= b < phones
                   or type(length) is not int or length < 1 for t, a, b, length in messages)):
        raise ValueError('invalid horizon, node count or message sequence')
    source = [m[1] for m in messages]
    target = [m[2] for m in messages]
    size = [m[3] for m in messages]
    memory = design.memory
    nodes = []
    for n in range(len(town.stays)):
        cap = design.queue if n < phones else design.fixed_queue
        node = Node(cap, memory or 2 * cap, replay)
        if n < phones and town.ios_rank and town.ios_rank[n] < design.ios:
            node.ios, node.opens = True, town.app_open[n]
        nodes.append(node)
    towards = [0] * len(nodes)
    if not design.relay:
        for i, n in enumerate(target):
            towards[n] |= 1 << i
    delivered, hops, informed, refused_own = {}, {}, {}, 0
    receipt_arrivals = {}
    present = {}
    lo, hi = town.measure
    steady = min(lo, horizon)                # traffic and queues are averaged from here on
    traffic = {'data': 0, 'receipt': 0, 'summary': 0, 'control': 0}
    counts = {'encounters': 0, 'idle': 0, 'failed': 0, 'copies': 0, 'refused': 0, 'receipts': 0}
    airtime = [0.0] * len(nodes)
    fixed_bytes = 0
    samples, full, peak, peak_receipts, sampled_fixed = 0, 0, 0, 0, []
    occupancy = 0

    heap = []
    for n, stays in enumerate(town.stays):
        previous = 0
        for start, end, place in stays:
            if not finite(start) or not finite(end) or not previous <= start < end:
                raise ValueError('invalid or overlapping stay')
            previous = end
            if start < horizon:
                heap.append((start, _ARRIVE, n, place, end))
                heap.append((end, _LEAVE, n, 0, 0))
        if nodes[n].ios:
            heap.extend((s, _OPEN, n, 0, 0) for s, _ in nodes[n].opens)
    heap.extend((t, _CREATE, m[1], i, 0) for i, (t, m) in enumerate(zip(created, messages)))
    heap.extend((h * HOUR, _SAMPLE, 0, 0, 0) for h in range(1, int(horizon // HOUR)))
    heapify(heap)

    def is_open(node, now):
        k = bisect_right(node.opens, (now, float('inf')))
        # Sessions may overlap; two back is enough for three-minute sessions.
        return any(node.opens[j][1] > now for j in range(max(0, k - 3), k))

    def arm(n, at):
        node = nodes[n]
        if at < node.wake:
            node.wake = at
            heappush(heap, (at, _WAKE, n, 0, 0))

    def scan(node, now):
        return uniform(*(design.scan_active if now - node.active < 60 else design.scan_idle))

    def pause(node, other, end, outcome):
        old = node.pauses.get(other)
        streak = 0
        if outcome != MOVED and old is not None and old[0] == outcome and old[4] == node.revision:
            streak = old[1] + 1 if old[1] < 16 else 16
        jitter = uniform(0, design.jitter)
        length = min(PAUSE * (1 << streak), IDLE_MAX if outcome == IDLE else FAILED_MAX)
        node.pauses[other] = (outcome, streak, end + PAUSE + jitter, end + length + jitter, node.revision)

    def drop(node, mask):
        for i in bits(node.have & mask):
            node.remove(i)

    def give(a, b, now, start, budget, expired):
        """Messages a -> b on one link, whose first frame leaves at [start]. Returns (bytes, copies taken)."""
        x, y = nodes[a], nodes[b]
        wanted = x.have & ~y.known & ~x.stuck
        if not replay:
            wanted = x.available(wanted, now)
        if not design.relay:
            wanted &= towards[b]
        wanted = wanted >> expired << expired
        if not wanted:
            return 0, 0
        count = wanted.bit_count()
        quota = min(y.quota(now, a), MAX_STORED)
        mine = wanted & x.own
        if count <= quota and count * (998 + ACK_BYTES) <= budget and len(y.info) + count <= y.cap:
            order, own = bits(wanted), bits(mine) if mine else ()    # everything fits: the order cannot matter
        else:
            own = bits(mine)
            relays = bits(wanted ^ mine)
            n = len(relays)
            for j in range(min(n, MAX_OFFERS)):        # a partial shuffle is enough for one link
                k = j + int(chance() * (n - j))
                relays[j], relays[k] = relays[k], relays[j]
            del relays[MAX_OFFERS:]
            head = own + relays[:len(own) + COVER]
            head.sort(key=lambda _: chance())
            order = (head + relays[len(own) + COVER:])[:MAX_OFFERS]
        spent = stored = taken = refusals = sent = 0
        no_room = False                                # nothing changes after a refusal, so the next ones follow
        got = []
        limit = design.hop_limit
        for i in order:
            if refusals >= MAX_REFUSALS and i not in own:
                continue
            cost = size[i] + ACK_BYTES
            if spent + cost > budget:
                break
            spent += cost
            sent += 1
            finish = start + spent / design.rate
            if not replay and finish >= created[i] + TTL:
                continue
            entry = x.info[i]
            shown, real = entry >> 8 & 255, (entry & 255) + 1
            if i in own:
                shown = 1 + int(chance() * 4) if limit is not None else 1
                shown = min(shown, limit) if limit is not None else shown
            elif not (limit is not None and shown > 0 and chance() < 0.25):
                shown = min(shown + 1, 255)
            final = target[i] == b
            if final and not design.hidden:
                if i not in delivered:
                    delivered[i] = start + spent / design.rate
                    hops[i] = real
                got.append(i)
                taken += 1
                refusals = 0
                continue
            if stored >= quota:
                refusals += 1
                counts['refused'] += now >= steady
                continue
            if final and i not in delivered:            # opened before deciding whether to carry it
                delivered[i] = start + spent / design.rate
                hops[i] = real
                if design.receipts:
                    heappush(heap, ((now if replay else finish) + uniform(*design.receipts), _RECEIPT, b, i, 0))
            if no_room or not y.store(i, a, shown, min(real, 255), now):
                no_room = True
                refusals += 1
                counts['refused'] += now >= steady
                if final:
                    got.append(i)
                continue
            if limit is not None and shown >= limit:
                y.stuck |= 1 << i
            y.have |= 1 << i
            if not replay:
                y.inflight.append((finish, 1 << i))
            stored += 1
            taken += 1
            refusals = 0
            got.append(i)
        if stored:
            y.used += stored
            y.by[a] = y.by.get(a, 0) + stored
            y.revision += 1
        if got:
            y.remember(got, expired)
        if final_receipts and got:
            for i in got:
                if target[i] == b and i not in pending:
                    pending.add(i)
                    origin = now if replay else delivered[i]
                    heappush(heap, (origin + uniform(*design.receipts), _RECEIPT, b, i, 0))
        if now >= steady:
            counts['copies'] += sent
            traffic['data'] += spent
        return spent, taken

    # Receipts also work with a visible recipient, which keeps no copy: emit from the delivery itself.
    final_receipts = design.receipts is not None and not design.hidden
    pending = set()

    def tell(x, y, now, budget, expired, offset):
        """Receipts x -> y. A receipt removes the copy, blocks it and tells the author."""
        news = (x.receipts & ~y.receipts) >> expired << expired
        if not replay:
            news = x.available(news, now)
        if not news:
            return 0
        room = min(RECEIPTS_PER_LINK, int(budget // RECEIPT_BYTES))
        if news.bit_count() > room:
            news = sum(1 << i for i in bits(news)[-room:]) if room else 0
        n = news.bit_count()
        finish = now + design.connect + (offset + n * RECEIPT_BYTES) / design.rate
        if not replay:
            # Receipts are one abstract batch here. Charge even entries that expire in flight.
            live = bisect_right(created, finish - TTL)
            news = news >> live << live
            if news:
                y.inflight.append((finish, news))
        drop(y, news)
        y.receipts |= news
        y.refresh()
        for i in bits(news):
            if nodes[source[i]] is y:
                informed.setdefault(i, now)
                receipt_arrivals.setdefault(i, now if replay else finish)
        if now >= steady:
            counts['receipts'] += news.bit_count()
        return n * RECEIPT_BYTES

    def meet(a, b, now):
        x, y = nodes[a], nodes[b]
        x.active = y.active = now
        counted = now >= steady
        counts['encounters'] += counted
        window = min(ENCOUNTER_SECONDS, x.until - now, y.until - now)
        if not replay:
            window = min(window, horizon - now)
        if chance() < design.fail or window <= design.connect:
            setup = design.connect if replay else min(window, design.connect)
            end = now + setup
            pause(x, b, end, FAILED)
            x.links.append(end)
            counts['failed'] += counted
            if counted:
                airtime[a] += setup
                airtime[b] += setup
            arm(a, end + scan(x, now))
            return
        expired = bisect_right(created, now - TTL)
        x.purge(now, expired)
        y.purge(now, expired)
        budget = min((window - design.connect) * design.rate, 2.0 * LINK_BYTES)
        control = 2 * CONTROL_BYTES
        listing = 0
        difference = (x.known ^ y.known | x.receipts ^ y.receipts) >> expired
        if difference:
            listing = summary_bytes(x.known.bit_count()) + summary_bytes(y.known.bit_count())
            if design.summary == 'delta':
                # Set reconciliation: about 16 bytes per differing ID over both directions, 64 fixed.
                listing = min(listing, 64 + 16 * difference.bit_count())
        spent = control + listing
        moved = 0
        cut = spent > budget
        if cut:
            spent = budget
            if not replay:
                control = min(control, int(budget))
                listing = int(budget) - control
        elif difference:
            receipts = 0
            if x.receipts != y.receipts:
                receipts = tell(x, y, now, (budget - spent) / 2, expired, spent)
                receipts += tell(y, x, now, budget - spent - receipts, expired, spent + receipts)
                spent += receipts
                if counted:
                    traffic['receipt'] += receipts
            first, got = give(a, b, now, now + design.connect + spent / design.rate, min((budget - spent) / 2, LINK_BYTES), expired)
            moved = got
            spent += first
            second, got = give(b, a, now, now + design.connect + spent / design.rate, min(budget - spent, LINK_BYTES), expired)
            moved += got
            spent += second
        end = now + design.connect + spent / design.rate
        if counted:
            traffic['control'] += control
            traffic['summary'] += listing
            airtime[a] += end - now
            airtime[b] += end - now
            counts['idle'] += not moved
        outcome = MOVED if moved else FAILED if cut else IDLE
        pause(x, b, end, outcome)
        pause(y, a, end, outcome)
        x.links.append(end)
        y.links.append(end)
        arm(a, end + scan(x, now))
        arm(b, end + scan(y, now))

    def wake(n, now):
        node = nodes[n]
        if node.place is None:
            return
        if node.links:
            node.links = [e for e in node.links if e > now]
            if node.links:
                arm(n, max(node.links) + scan(node, now))
                return
        ready, soonest = [], float('inf')
        revision, pauses = node.revision, node.pauses
        phone_open = node.ios and is_open(node, now)
        for m in present[node.place]:
            if m == n:
                continue
            other = nodes[m]
            if node.ios and other.ios and not phone_open and not is_open(other, now):
                continue
            state = pauses.get(m)
            if state is not None:
                until = state[3] if state[0] == FAILED or state[4] == revision else state[2]
                if until > now:
                    if until < soonest:
                        soonest = until
                    continue
            if len(other.links) >= MAX_LINKS:
                other.links = [e for e in other.links if e > now]
                if len(other.links) >= MAX_LINKS:
                    soonest = min(soonest, min(other.links))
                    continue
            ready.append(m)
        if ready:
            meet(n, ready[int(chance() * len(ready))] if len(ready) > 1 else ready[0], now)
        elif soonest < float('inf'):
            arm(n, soonest + scan(node, now))

    while heap:
        now, kind, n, extra, until = heappop(heap)
        if now >= horizon:
            break
        node = nodes[n]
        if kind == _WAKE:
            if node.wake == now:
                node.wake = float('inf')
                wake(n, now)
        elif kind == _ARRIVE:
            node.place, node.until = extra, until
            group = present.setdefault(extra, [])
            group.append(n)
            for m in group:
                arm(m, now + scan(nodes[m], now))
        elif kind == _LEAVE:
            if node.place is not None:
                present[node.place].remove(n)
                node.place = None
                node.wake = float('inf')
        elif kind == _CREATE:
            if not replay:
                node.purge(now, bisect_right(created, now - TTL))
            if source[extra] == target[extra]:
                delivered[extra], hops[extra] = now, 0
            elif node.create(extra, now):
                arm(n, now + scan(node, now))
            else:
                refused_own += 1
        elif kind == _RECEIPT:
            if now < created[extra] + TTL:
                bit = 1 << extra
                drop(node, bit)
                node.receipts |= bit
                node.refresh()
        elif kind == _OPEN:
            arm(n, now + scan(node, now))
        elif kind == _SAMPLE:
            if now >= steady:
                expired = bisect_right(created, now - TTL)
                for m, each in enumerate(nodes):
                    each.purge(now, expired)
                    held = len(each.info)
                    if m < phones:
                        samples += 1
                        occupancy += held
                        full += held >= each.cap
                        peak = max(peak, held)
                    else:
                        sampled_fixed.append(held)
                    peak_receipts = max(peak_receipts, each.receipts.bit_count())

    if trace is not None:
        # Keep the original contact-start trace field for callers of the historical model.
        trace.update(delivered=delivered, hops=hops, informed=informed, receipt_arrivals=receipt_arrivals,
                     held=[sorted(n.info) for n in nodes])
    measured = [i for i, t in enumerate(created) if lo <= t < hi]
    waits = sorted(delivered[i] - created[i] for i in measured if i in delivered)
    known = sorted(receipt_arrivals[i] - created[i] for i in measured if i in receipt_arrivals)
    after = sorted(receipt_arrivals[i] - delivered[i] for i in measured if i in receipt_arrivals)
    steps = sorted(hops[i] for i in measured if i in delivered)
    node_days = max(phones * (horizon - steady) / DAY, 1e-9)

    def rank(values, q):
        return values[min(int(q * len(values)), len(values) - 1)] if values else None

    def hours(value):
        return None if value is None else value / HOUR

    total = len(measured)
    return {
        'messages': total,
        'per_day': len(messages) / (horizon / DAY),
        'delivered': len(waits) / total if total else None,
        'delivered_24h': sum(w <= DAY for w in waits) / total if total else None,
        'delivered_6h': sum(w <= 6 * HOUR for w in waits) / total if total else None,
        'latency_p50_h': hours(rank(waits, 0.5)),
        'latency_p90_h': hours(rank(waits, 0.9)),
        'informed': len(known) / total if total else None,
        'informed_p50_h': hours(rank(known, 0.5)),
        'informed_p90_h': hours(rank(known, 0.9)),
        'receipt_after_p50_h': hours(rank(after, 0.5)),
        'hops_p50': rank(steps, 0.5), 'hops_p95': rank(steps, 0.95), 'hops_max': steps[-1] if steps else None,
        # Traffic per phone and day counts bytes once, on the link, whoever sends them.
        'data_kb': traffic['data'] / 1000 / node_days,
        'receipt_kb': traffic['receipt'] / 1000 / node_days,
        'summary_kb': traffic['summary'] / 1000 / node_days,
        'control_kb': traffic['control'] / 1000 / node_days,
        'total_kb': sum(traffic.values()) / 1000 / node_days,
        'copies': counts['copies'] / node_days,
        'refused': counts['refused'] / node_days,
        'encounters': 2 * counts['encounters'] / node_days,
        'airtime_min': sum(airtime[:phones]) / 60 / node_days,
        'queue_mean': occupancy / samples if samples else None,
        'queue_peak': peak,
        'queue_full': full / samples if samples else None,
        'fixed_queue_mean': sum(sampled_fixed) / len(sampled_fixed) if sampled_fixed else None,
        'fixed_queue_peak': max(sampled_fixed) if sampled_fixed else None,
        'receipts_peak': peak_receipts,
        'own_refused': refused_own,
    }
