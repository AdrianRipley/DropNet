# SPDX-License-Identifier: GPL-3.0-or-later
"""A village of real nodes for some days, in a few minutes.

Databases, keys, encryption, encounters, limits and pauses are those of the program. Only people, movements,
clock and radio are invented: the town comes from simulator/dropnet/town.py, a link has one shared speed and
some connections fail. The figures describe this model, not a measurement of phones.

    python3 scripts/village.py --people 40 --days 4 --json village.json
"""
import argparse
import hashlib
import json
import os
import random
import resource
import sys
import tempfile
import time
from collections import Counter
from heapq import heappop, heappush
from itertools import count
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'node'), str(ROOT / 'simulator')]

from dropnet.town import HOUR, build                                        # noqa: E402
from dropnet_node.api import AddResult, Change, LinkKind, MessageState, Outcome, SendResult   # noqa: E402
from dropnet_node.links.pauses import ReconnectPause                        # noqa: E402
from dropnet_node.node import Node                                          # noqa: E402
from dropnet_node.policy import ALWAYS_ON, PHONE                            # noqa: E402

START = 1_796_083_200_000 // 3_600_000 * 3_600_000    # a full hour in December 2026
FRAME_OVERHEAD = 8                                    # GATT and fragment bytes around one frame


class Person:
    def __init__(self, village, number, fixed):
        self.village, self.number = village, number
        self.place, self.links = None, set()
        self.pauses, self.revision = ReconnectPause(), 0
        self.wake = None
        self.due = 0.0
        self.offset = village.rng.uniform(0, village.args.rotation)
        self.node = Node(village.folder / str(number), carrier=fixed, limits=ALWAYS_ON if fixed else PHONE,
                         wall=village.wall, elapsed=village.elapsed, rng=random.Random(f'{village.args.seed}/{number}'))
        self.node.on_change = self.changed
        self.arrived = False
        self.contacts = {}
        self.met = Counter()
        self.air = 0
        self.peak = 0

    def changed(self, change):
        if change == Change.OFFER:
            self.revision += 1
        elif change == Change.ARRIVED:
            self.arrived = True

    def address(self):
        """What a neighbour sees: random, and new every quarter of an hour."""
        epoch = int((self.village.now + self.offset) // self.village.args.rotation)
        return hashlib.sha256(f'{self.village.args.seed}/{self.number}/{epoch}'.encode()).hexdigest()[:32]


class Meeting:
    """One link. Both directions share the air; a side is asked for a frame only when its previous one has left."""

    def __init__(self, village, central, peripheral):
        self.village, self.people = village, (central, peripheral)
        self.address, self.revision = peripheral.address(), central.revision
        self.sessions, self.busy = [], [False, False]
        self.free = village.now
        self.up = True
        for person in self.people:
            person.links.add(self)
        village.after(village.args.connect, self.start)

    def start(self):
        if not self.up:
            return
        village = self.village
        central, peripheral = self.people
        if village.rng.random() < village.args.fail:
            return self.finish()
        labels = self.address, central.address()
        for person, label in zip(self.people, labels):
            session = person.node.open(person is central, label, LinkKind.BLUETOOTH)
            if session is None:
                return self.finish()
            self.sessions.append(session)
        for session in self.sessions:
            session.start()
        village.after(1, self.tick)
        self.pump()

    def pump(self):
        for side, session in enumerate(self.sessions):
            if self.busy[side]:
                continue
            frame = session.poll()
            if frame:
                size = len(frame) + FRAME_OVERHEAD
                self.busy[side] = True
                self.free = max(self.free, self.village.now) + size / self.village.args.speed
                self.people[side].air += size
                self.village.at(self.free, self.deliver, side, frame)
            elif session.closed:
                return self.finish()

    def deliver(self, side, frame):
        if self.up:
            self.busy[side] = False
            self.sessions[1 - side].received(frame)
            self.pump()

    def tick(self):
        if self.up:
            for session in self.sessions:
                session.tick()
            self.village.after(1, self.tick)
            self.pump()

    def finish(self):
        if not self.up:
            return
        self.up = False
        village, (central, peripheral) = self.village, self.people
        outcomes = [session.end() for session in self.sessions]
        outcome = outcomes[0] if len(outcomes) == 2 else Outcome.FAILED
        village.outcomes[outcome.value] += 1
        # Only who looks for neighbours knows the address to wait for.
        central.pauses.record(self.address, village.now, self.revision, outcome, village.rng.uniform(0, 3))
        central.met[outcome.value] += 1
        for person in self.people:
            person.links.discard(self)
            village.settle(person)
            village.scan(person, 1, 9)


class Village:
    def __init__(self, folder, args):
        self.folder, self.args = folder, args
        self.rng = random.Random(f'village/{args.seed}')
        self.now, self.events, self.order = 0.0, [], count()
        self.outcomes = Counter()
        self.town = build(args.people, args.seed, days=args.days, rate=args.rate, fixed=args.fixed,
                          measure=(args.warm * HOUR, args.warm * HOUR + 24 * HOUR))
        self.places = {}
        self.people = []
        for number in range(len(self.town.stays)):
            (folder / str(number)).mkdir(mode=0o700)
            self.people.append(Person(self, number, number >= args.people))
        self.first, self.refused, self.sent = {}, Counter(), {}
        for a, b in sorted({(m[1], m[2]) for m in self.town.messages}):
            self.befriend(a, b)
            self.befriend(b, a)
        for person, stays in zip(self.people, self.town.stays):
            for start, end, place in stays:
                self.at(start, self.arrive, person, place)
                self.at(end, self.leave, person)
            self.at(0, self.settle, person)
        for number, (created, source, target, size) in enumerate(self.town.messages):
            self.at(created, self.write, number, source, target, size)

    def wall(self):
        return START + int(self.now * 1000)

    def elapsed(self):
        return int(self.now * 1000)

    def at(self, when, action, *args):
        heappush(self.events, (when, next(self.order), action, args))

    def after(self, seconds, action, *args):
        self.at(self.now + seconds, action, *args)

    def befriend(self, a, b):
        a, b = self.people[a], self.people[b]
        if b.number not in a.contacts:
            result, contact = a.node.add_contact(f'p{b.number}', b.node.me.code(), True)
            assert result == AddResult.ADDED
            a.contacts[b.number] = contact.id

    def write(self, number, source, target, size):
        person = self.people[source]
        text = f'{number}:'.ljust({262: 40, 502: 250, 998: 700}[size], '.')
        result = person.node.send(person.contacts[target], text, 3)
        if result == SendResult.SAVED:
            self.sent[number] = (self.now, source, target)
        else:
            self.refused[result.value] += 1
        self.settle(person)
        self.scan(person, 1, 9)

    def settle(self, person):
        """What the program does between encounters: due work, then reading what has arrived."""
        if self.now >= person.due:
            person.due = self.now + (person.node.maintain() - self.wall()) / 1000
            self.at(person.due, self.settle, person)
        while person.arrived:
            person.arrived = False
            for chat in person.node.chats():
                if chat.unread:
                    for message in person.node.messages(chat.contact.id, 1000):
                        if message.state == MessageState.RECEIVED:
                            self.first.setdefault(int(message.text.partition(':')[0]), self.now)
                    person.node.mark_read(chat.contact.id)

    def arrive(self, person, place):
        person.place = place
        self.places.setdefault(place, set()).add(person)
        self.scan(person, 1, 30)

    def leave(self, person):
        for meeting in list(person.links):
            meeting.finish()
        self.places[person.place].discard(person)
        person.place = None

    def scan(self, person, low, high):
        if person.place is not None:
            person.wake = self.now + self.rng.uniform(low, high)
            self.at(person.wake, self.look, person, person.wake)

    def look(self, person, wake):
        if person.place is None or person.wake != wake:
            return
        if len(person.links) < (3 if person.number < self.args.people else 16):
            near = [other for other in self.places[person.place] if other is not person
                    and not any(other in meeting.people for meeting in person.links)
                    and not person.pauses.blocked(other.address(), self.now, person.revision)]
            if near:
                near.sort(key=lambda other: other.number)
                Meeting(self, person, self.rng.choice(near))
        self.scan(person, 1, 30)

    def run(self):
        sample = 0
        while self.events:
            when, _, action, args = heappop(self.events)
            if when >= self.town.horizon:
                break
            self.now = when
            action(*args)
            if when >= sample:
                sample += 6 * HOUR
                for person in self.people:
                    view = person.node.overview()
                    person.peak = max(person.peak, view.carried + view.travelling)
        self.now = self.town.horizon
        for person in self.people:
            for meeting in list(person.links):
                meeting.finish()
            person.due = 0
            self.settle(person)

    def check(self):
        """Every text exactly once at the person it was written for, and nowhere else."""
        problems, states = [], {}
        for person in self.people:
            if person.number >= self.args.people:
                continue
            names = {contact: number for number, contact in person.contacts.items()}
            seen = Counter()
            for contact, other in names.items():
                for message in person.node.messages(contact, 100_000):
                    number = int(message.text.partition(':')[0])
                    seen[number] += 1
                    if number not in self.sent:
                        problems.append(f'{number}: never sent')
                        continue
                    _, source, target = self.sent[number]
                    mine = message.state != MessageState.RECEIVED
                    if (source, target) != ((person.number, other) if mine else (other, person.number)):
                        problems.append(f'{number}: wrong conversation at {person.number}')
                    if mine:
                        states[number] = message.state.value
            problems += [f'{number}: shown {times} times at {person.number}' for number, times in seen.items() if times > 1]
        for number, state in states.items():
            if state == 'delivered' and number not in self.first:
                problems.append(f'{number}: delivered but never shown')
        return problems, states


def share(part, whole):
    return round(100 * part / whole, 1) if whole else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--people', type=int, default=40)
    parser.add_argument('--fixed', type=int, default=0, help='always-on nodes that only carry')
    parser.add_argument('--days', type=int, default=4)
    parser.add_argument('--warm', type=float, default=12, help='hours before the day whose messages are measured')
    parser.add_argument('--rate', type=float, default=4, help='messages per person per day')
    parser.add_argument('--speed', type=float, default=5000, help='bytes per second of one link, both directions')
    parser.add_argument('--connect', type=float, default=3, help='seconds to connect')
    parser.add_argument('--fail', type=float, default=0.2, help='share of connections that fail')
    parser.add_argument('--rotation', type=float, default=900, help='seconds between two addresses of a device')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--json', type=Path)
    args = parser.parse_args()
    began = time.perf_counter()
    base = '/dev/shm' if os.path.isdir('/dev/shm') else None
    with tempfile.TemporaryDirectory(prefix='village-', dir=base) as folder:
        village = Village(Path(folder), args)
        village.run()
        problems, states = village.check()
        lo, hi = village.town.measure
        chosen = [n for n, (when, _, _) in village.sent.items() if lo <= when < hi]
        delays = sorted(village.first[n] - village.sent[n][0] for n in chosen if n in village.first)
        people = village.people[:args.people]
        counters = Counter()
        for person in village.people:
            counters.update(person.node.counters())
        days = args.days
        result = {
            'arguments': {k: v for k, v in vars(args).items() if k != 'json'},
            'problems': problems,
            'messages': {'sent': len(village.sent), 'refused': dict(village.refused), 'measured': len(chosen)},
            'delivered_percent': share(len(delays), len(chosen)),
            'within_24_h_percent': share(sum(d <= 24 * HOUR for d in delays), len(chosen)),
            'median_hours': round(delays[len(delays) // 2] / HOUR, 2) if delays else None,
            'sender_knows_percent': share(sum(states.get(n) == 'delivered' for n in chosen), len(chosen)),
            'encounters': dict(village.outcomes),
            'encounters_started_per_person_per_day': round(sum(sum(p.met.values()) for p in people) / len(people) / days, 1),
            'kilobytes_sent_per_person_per_day': round(sum(p.air for p in people) / len(people) / days / 1000, 1),
            'most_envelopes_on_one_phone': max(p.peak for p in people),
            'counters': dict(sorted(counters.items())),
            'seconds': round(time.perf_counter() - began, 1),
            'megabytes': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        }
        for person in village.people:
            person.node.close()
    text = json.dumps(result, indent=1)
    if args.json:
        args.json.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
