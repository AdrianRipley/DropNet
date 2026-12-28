# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic town for the network design study: who is where, who writes to whom.

Contacts are never drawn as pairs: two nodes can link only while both are in the same
place. Every number here is an assumption, not a mobility measurement. The same
(people, days, seed) always gives the same movements, whatever the load or the design.
"""
from dataclasses import dataclass, field
import random

from .core import finite

HOUR = 3600.0
DAY = 24 * HOUR
TTL = 72 * HOUR
SIZES = ((262, 0.85), (502, 0.12), (998, 0.03))


@dataclass
class Scenario:
    """Input of one run. Messages are sorted by creation; an ID is the index in the list."""
    horizon: float
    stays: list                    # per node: [(start, end, place)], in order, not overlapping
    messages: list                 # [(created, source, destination, bytes)]
    phones: int                    # nodes [0, phones) are people, the others fixed nodes
    ios_rank: list = field(default_factory=list)      # per phone in [0, 1): iPhone when rank < share
    app_open: list = field(default_factory=list)      # per phone: [(start, end)] app in foreground
    measure: tuple = (0.0, float('inf'))              # creation window of the measured messages


def _pick(rng, items):
    return items[int(rng.random() * len(items))]


class _Town:
    """Homes, workplaces, classes and common places, plus the role of each person."""

    def __init__(self, people, rng):
        self.people = people
        self.home, self.role, self.base = [0] * people, [''] * people, [None] * people
        self.households = []
        person = place = 0
        while person < people:
            size = min(rng.choices((1, 2, 3, 4), (35, 30, 20, 15))[0], people - person)
            self.households.append(list(range(person, person + size)))
            for _ in range(size):
                self.home[person] = place
                person += 1
            place += 1
        order = list(range(people))
        rng.shuffle(order)
        workers = order[:round(people * 0.55)]
        students = order[len(workers):len(workers) + round(people * 0.20)]
        for p in order:
            self.role[p] = 'home'
        # 40 % of workers spend the working day out of town, away from every other node.
        away = round(len(workers) * 0.4)
        for p in workers:
            self.role[p] = 'worker'
        local = workers[away:]
        self.bases = []
        i = 0
        while i < len(local):
            size = min(int(rng.uniform(4, 11)), len(local) - i)
            for p in local[i:i + size]:
                self.base[p] = place
            self.bases.append((size, place))
            place += 1
            i += size
        for i in range(0, len(students), 20):
            group = students[i:i + 20]
            for p in group:
                self.role[p], self.base[p] = 'student', place
            self.bases.append((len(group), place))
            place += 1

        def several(count):
            nonlocal place
            made = list(range(place, place + count))
            place += count
            return made
        self.bars = several(max(2, people // 50))
        self.shops = several(max(1, people // 75))
        self.stops = several(max(2, people // 50))
        self.park = several(1)
        self.near = [(_pick(rng, self.bars), _pick(rng, self.shops), _pick(rng, self.stops)) for _ in range(people)]

    def busiest(self, count):
        """Where fixed nodes go: shops, bars and stops first, then the largest classes and workplaces."""
        common = [p for group in zip(self.shops + [None] * 99, self.bars, self.stops) for p in group if p is not None]
        common += [p for p in self.shops + self.bars + self.stops if p not in common]
        half = common[:max(1, (count + 1) // 2)] if count < 10 else common[:6]
        rest = [p for _, p in sorted(self.bases, reverse=True)]
        chosen = half + rest[:count - len(half)]
        chosen += [p for p in common + rest if p not in chosen][:count - len(chosen)]
        return chosen[:count]


def _friends(town, rng):
    """Five correspondents: about one at home, one or two at work or school, the others anywhere."""
    result = []
    mates = {}
    for p, base in enumerate(town.base):
        if base is not None:
            mates.setdefault(base, []).append(p)
    for p in range(town.people):
        chosen = []
        household = [q for q in range(town.people) if town.home[q] == town.home[p] and q != p] if town.people <= 1000 else []
        if household and rng.random() < 0.7:
            chosen.append(_pick(rng, household))
        colleagues = [q for q in mates.get(town.base[p], ()) if q != p and q not in chosen]
        rng.shuffle(colleagues)
        chosen += colleagues[:rng.choice((1, 2))]
        while len(chosen) < min(5, town.people - 1):
            q = int(rng.random() * town.people)
            if q != p and q not in chosen:
                chosen.append(q)
        rng.shuffle(chosen)
        result.append(chosen)
    return result


def _day(town, p, weekday, friends, rng):
    """Outings of one day as (start hour, hours, place); the rest of the day is spent at home."""
    bar, shop, stop = town.near[p]
    if rng.random() < 0.3:
        bar = _pick(rng, town.bars)
    out = []

    def visit(earliest, latest):
        kind = rng.random()
        start = rng.uniform(earliest, latest)
        if kind < 0.40:
            out.append((start, rng.uniform(0.2, 0.5), shop))
        elif kind < 0.75:
            out.append((start, rng.uniform(0.3, 1.2), bar))
        elif kind < 0.85:
            out.append((start, rng.uniform(0.5, 1.5), town.park[0]))
        else:
            out.append((start, rng.uniform(1.0, 2.0), town.home[_pick(rng, friends)]))

    if weekday and town.role[p] != 'home':
        student = town.role[p] == 'student'
        leave = rng.gauss(7.4 if student else 7.8, 0.25 if student else 0.5)
        if rng.random() < (0.5 if student else 0.3):
            out.append((leave, rng.uniform(0.08, 0.2), stop))
            leave += 0.45
        elif rng.random() < 0.25:
            out.append((leave, rng.uniform(0.15, 0.25), bar))
            leave += 0.4
        begin = max(leave + 0.2, 8.0 if student else leave + 0.2)
        finish = 13.5 + rng.uniform(0, 0.1) if student else rng.gauss(17.5, 0.8)
        if town.base[p] is None:
            out.append((begin, finish - begin, None))
        elif not student and rng.random() < 0.25:
            out += [(begin, 12.9 - begin, town.base[p]), (13.0, rng.uniform(0.4, 0.7), bar), (13.9, finish - 13.9, town.base[p])]
        else:
            out.append((begin, finish - begin, town.base[p]))
        if rng.random() < 0.45:
            visit(15.0 if student else finish + 0.2, 19.0 if student else finish + 1.5)
    else:
        if rng.random() < 0.7:
            visit(9.0, 11.5)
        if rng.random() < 0.6:
            visit(15.5, 20.0)
    return out


def build(people, seed, days=6, rate=4.0, fixed=0, start_day=None, measure=(48 * HOUR, 72 * HOUR)):
    """One seeded town. [rate] is the mean number of messages written per person per day."""
    if (type(people) is not int or people < 2 or type(days) is not int or days < 1
            or type(fixed) is not int or fixed < 0 or not finite(rate) or rate <= 0
            or people + fixed > 2**16 or rate > 2**24 / people / days):
        raise ValueError('invalid population, days, fixed count or message rate')
    world = random.Random(f'town/{people}/{seed}')
    horizon = days * DAY
    town = _Town(people, world)
    friends = _friends(town, world)
    first = seed % 7 if start_day is None else start_day    # 0 is Monday
    stays = []
    for p in range(people):
        outings = []
        for day in range(days):
            weekday = (first + day) % 7 < 5
            outings += [(day * DAY + s * HOUR, day * DAY + (s + max(d, 0.05)) * HOUR, place)
                        for s, d, place in _day(town, p, weekday, friends[p], world)]
        outings.sort(key=lambda item: item[0])
        mine, at = [], 0.0
        for start, end, place in outings:
            start, end = max(start, at), min(end, horizon)
            if end - start < 60:
                continue
            walk = world.uniform(3, 10) * 60
            if start - at > 2 * walk + 300:
                mine.append((at, start - walk, town.home[p]))
            if place is not None:
                mine.append((start, end, place))
            at = end + walk
        if horizon - at > 60:
            mine.append((at, horizon, town.home[p]))
        stays.append(mine)
    ranks = list(range(people))
    world.shuffle(ranks)
    app_open = []
    for p in range(people):
        # 24 three-minute sessions between 7 and 23: 5 % of the day.
        starts = sorted(day * DAY + world.uniform(7, 23) * HOUR for day in range(days) for _ in range(24))
        app_open.append([(s, s + 180.0) for s in starts])
    locations = town.busiest(fixed)
    if len(locations) != fixed:
        raise ValueError('too few distinct locations for fixed nodes')
    for place in locations:
        stays.append([(0.0, horizon, place)])

    text = random.Random(f'text/{people}/{seed}/{rate}')
    activity = [text.gammavariate(2.0, 0.5) for _ in range(people)]
    messages = []
    weights = [1 / (k + 1) for k in range(5)]
    for p in range(people):
        intensity = rate * activity[p] / (16 * HOUR)
        if activity[p] > 0 and not intensity:
            raise ValueError('message rate below clock resolution')
        for day in range(days):
            t = day * DAY + 7 * HOUR
            while activity[p] > 0:
                t += text.expovariate(intensity)
                if t >= day * DAY + 23 * HOUR:
                    break
                q = text.choices(friends[p], weights[:len(friends[p])])[0]
                size = text.choices([s for s, _ in SIZES], [w for _, w in SIZES])[0]
                messages.append((t, p, q, size))
    messages.sort()
    return Scenario(horizon, stays, messages, people, [r / people for r in ranks], app_open, measure)
