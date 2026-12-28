#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Paired local policies on the offline protocol 4 adapter. See ENERGY_TRIAL.md."""
import argparse
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
import json
import math
from pathlib import Path
import random
import statistics
import sys

import energy_trial as base
from dropnet_node import policy

RADIO = base.EnergyConfig()
NETWORK_J = 20 * 3600 * (.12 * RADIO.scan_power_w + RADIO.adv_event_j / .25)
DENSITIES = ('sparse', 'medium', 'dense')
SEEDS = dict(explore=range(100, 130), confirm=range(1000, 1060))
POWERED = ('pc', 'carrier')
HOSTILE = ('flood', 'sink')


@dataclass(frozen=True)
class Rule:
    scan: str = 'normal'
    fair: bool = False
    retry: bool = False
    first: str = 'random'
    newest: bool = False
    later: bool = False
    mains: bool = False
    slots: int = policy.PHONE.envelopes
    carrier: str = ''
    cap: int = policy.ALWAYS_ON.envelopes
    bounded: bool = False


class Node(base.Device):
    """Policy decisions see only local clocks, inventory, outcomes and temporary labels."""

    def __init__(self, kind, rule):
        limits = policy.PHONE
        if kind in POWERED:
            limits = replace(policy.ALWAYS_ON, envelopes=rule.cap)
        elif kind not in HOSTILE:
            limits = replace(limits, envelopes=rule.slots)
        if rule.bounded:
            limits = replace(limits, room=4)
        super().__init__(limits, 'cap4' if rule.bounded else 'random')
        self.kind, self.rule = kind, rule
        self.fresh = self.seen = self.useful = -math.inf
        self.tried = {}
        self.admissions = []

    def store(self, env, via):
        if self.kind in HOSTILE and via is not None:
            return False
        if not super().store(env, via):
            return False
        self.fresh = self.ms / 1000
        if via is not None:
            self.admissions.append(env.id)
        return True

    def learn(self, receipt, via):
        if self.kind not in HOSTILE:
            super().learn(receipt, via)

    def victims(self):
        order = super().victims()
        return reversed(order) if self.rule.newest else order

    def choose(self, ids, count):
        if self.rule.first == 'small':
            pool = super().choose(ids, len(ids))
            return sorted(pool, key=lambda k: len(self.carry[k].raw))[:count]
        return super().choose(ids, count)

    def schedule(self, now):
        if self.kind in HOSTILE:
            return 10, .25
        powered = self.kind in POWERED
        ad = .25 if self.kind == 'android' else .5
        if self.rule.scan == 'fast' or (self.rule.scan == 'adaptive'
                                       and now - max(self.seen, self.fresh, self.useful) < 120):
            return (7.5 if self.kind == 'android' else 8), (.25 if powered else ad)
        if self.kind == 'android':
            return 10, ad
        recent = self.seen if powered else max(self.seen, self.fresh)
        if now - recent < 60:
            return 8, ad
        return (10 if powered else 11), ad

    def pick(self, sightings):
        """Wait only for a recent candidate. An older replacement can end the wait early."""
        fair = self.rule.fair or self.kind in POWERED
        stale = 180 if self.rule.fair else 60
        deadline = math.inf
        oldest = math.inf
        winner = None
        for time, peer in sorted(sightings):
            if time > deadline:
                break
            if self.pause.blocked(peer, time, self.revision):
                continue
            last = self.tried.get(peer, -math.inf)
            if last >= oldest:
                continue
            if not fair or time - last >= stale:
                return time, peer
            deadline = min(deadline, time + .5)
            oldest, winner = last, peer
        return (deadline, winner) if winner is not None else None

    def record(self, peer, finish, revision, outcome, jitter):
        self.pause.record(peer, finish, revision, outcome, jitter, hidden=self.rule.retry)


class Link(base.Encounter):
    """Move just one DATA ahead of the receipt batch. Do not change ACKs, DONE or framing."""

    def _pump(self, now):
        move = bool(self.node.rule.later and self._receipts and self._offers)
        super()._pump(now)
        if move:
            first = next((i for i, frame in enumerate(self.outbox) if frame[0] == 8), None)
            if first is not None:
                for i in range(first + 1, len(self.outbox)):
                    if self.outbox[i][0] == 6:
                        frame = self.outbox[i]
                        del self.outbox[i]
                        self.outbox.insert(first, frame)
                        break


def detect(scan, advert, duration):
    """One random phase per radio and minute, shared across all neighbours in range."""
    period, window, phase = scan
    interval, offset = advert
    start = phase - period
    while start < duration:
        event = offset + max(0, math.ceil((start - offset) / interval)) * interval
        if event < min(duration, start + window):
            return event
        start += period
    return None


def groups(seed, minute, density, carrier, hostile):
    """Star centres can see both leaves. A centre and its first leaf recur next minute."""
    rng = random.Random(f'{seed}/stars/{minute // 2}')
    a, b = list(range(10)), list(range(10, 20))
    rng.shuffle(a)
    rng.shuffle(b)
    if rng.random() < .25:
        a[2], b[2] = b[2], a[2]
    stars = [(g[k], g[k+1], g[k+2+minute%2]) for g in (a, b) for k in (0, 4)]
    rng.shuffle(stars)
    count = dict(sparse=int(minute % 3 != 2), medium=2, dense=4)[density]
    stars = stars[:count]
    if carrier and minute % 2 == 0:
        swap = int(carrier == 'mobile' and minute // 4 % 2)
        stars.extend([(a[8], 20 + swap), (b[8], 21 - swap)])
    if hostile:
        swap = minute % 2
        stars.extend([(a[9], 22 + swap), (b[9], 23 - swap)])
    return stars


@lru_cache(maxsize=2)
def traffic(seed):
    batches = [[] for _ in range(60)]
    for msg in base.inputs(seed, 0)[0]:
        minute = int(msg.created // 60)
        env, private = base.message(seed, msg, minute * 60)
        batches[minute].append((int(msg.source[1:]), int(msg.destination[1:]), env, private))
    return batches


def network(seed, rule, hostile):
    nodes = {}
    for i in range(20):
        kind = 'pc' if rule.mains and i in (0, 11) else ('apple' if i % 2 else 'android')
        nodes[i] = Node(kind, rule)
    if rule.carrier:
        nodes.update({i: Node('carrier', rule) for i in (20, 21)})
    if hostile:
        nodes[22], nodes[23] = Node('flood', Rule()), Node('sink', Rule())
        nodes[22].advance(0)
        rng = random.Random(f'{seed}/noise')
        for _ in range(80):
            raw = bytes([base.ENVELOPE]) + rng.randbytes(16) + (72).to_bytes(4, 'big') + rng.randbytes(480)
            nodes[22].store(base.Envelope(raw), None)
    return nodes


def connect(nodes, group, radios, start, duration):
    times = {i: [] for i in group}
    for leaf in group[1:]:
        for i, j in ((group[0], leaf), (leaf, group[0])):
            when = detect(radios[i][0], radios[j][1], duration)
            if when is not None:
                times[i].append((start + when, j))
    calls = [(pick[0], i, pick[1]) for i in group if (pick := nodes[i].pick(times[i]))]
    first = min(calls, default=None)
    stop = min(start + duration, first[0]) if first else start + duration
    for i, sightings in times.items():
        for t, _ in sightings:
            if t <= stop:
                nodes[i].seen = max(nodes[i].seen, t)
    return first if first and first[0] < start + duration else None


def budgets(nodes):
    weights = {i: 1.5 if n.kind in POWERED else 1 for i, n in nodes.items() if n.kind not in HOSTILE}
    fixed = NETWORK_J / 3600 / 20
    share = (NETWORK_J / 3600 - (len(nodes) - len(weights)) * fixed) / sum(weights.values())
    return {i: weights[i] * share if i in weights else fixed for i in nodes}


@lru_cache(maxsize=60)
def phases(seed, start):
    rng = random.Random(f'{seed}/phases/{start}')
    return [(rng.random(), rng.random()) for _ in range(24)]


def radio(node, power, start, phase):
    period, interval = node.schedule(start)
    duty = (power - RADIO.adv_event_j / interval) / RADIO.scan_power_w
    return (period, duty * period, phase[0] * period), (interval, phase[1] * interval)


def run(seed, density, fail, rule, hostile):
    nodes = network(seed, rule, hostile)
    power = budgets(nodes)
    created, sent = {}, {}
    adv = scan = 0.
    attempts = setup_failed = late = used = sink = cut = unsent = 0
    for minute, batch in enumerate(traffic(seed)):
        start = minute * 60
        for node in nodes.values():
            node.advance(start * 1000)
        for src, dst, env, private in batch:
            nodes[dst].private[env.id] = private
            created[env.id], sent[env.id] = start, src
            unsent += not nodes[src].store(env, None)
        offsets = phases(seed, start)
        radios = {}
        for i, node in nodes.items():
            radios[i] = radio(node, power[i], start, offsets[i])
            (period, window, _), (interval, _) = radios[i]
            adv += 60 * RADIO.adv_event_j / interval
            scan += 60 * window / period
        for group in groups(seed, minute, density, rule.carrier, hostile):
            label = f'{seed}/event/{minute}/{group[0]}'
            rng = random.Random(label)
            duration = rng.choice((5, 6, 8, 12))
            at = start + rng.uniform(0, 28)
            end = at + duration
            call = connect(nodes, group, radios, at, duration)
            if not call:
                continue
            time, i, j = call
            attempts += 1
            nodes[i].tried[j] = time
            revision = nodes[i].revision
            if rng.random() < fail or time + base.SETUP >= end:
                late += time + base.SETUP >= end
                size, finish, outcome = 0, min(time + base.SETUP, end), base.Outcome.FAILED
                setup_failed += 1
            else:
                size, finish, outcome, done = base.transfer(
                    (nodes[i], nodes[j]), (j, i), time + base.SETUP, end, label, Link)
                cut += not done
                used += size
                if 23 in (i, j):
                    sink += size
                for peer in (i, j):
                    if nodes[peer].moved:
                        nodes[peer].useful = finish
            nodes[i].record(j, finish, revision, outcome, rng.randrange(3000) / 1000)
            for peer in (i, j):
                # Symmetric per-byte costs. Pay even for failed setup from the final quiet 20 s.
                debit = (RADIO.connection_setup_j + size * RADIO.tx_j_per_byte) / RADIO.scan_power_w
                period, window, _ = radios[peer][0]
                if debit > 20 * window / period:
                    raise RuntimeError('insufficient scan budget')
                scan -= debit
    for node in nodes.values():
        node.advance(3600000)
    delays = {k: ms / 1000 - created[k] for n in nodes.values() for k, ms in n.delivered.items()}
    closed = sum(k in nodes[src].closed for k, src in sent.items())
    noise = nodes[22].inv if hostile else {}
    stored = sum(k in noise for n in nodes.values() for k in n.admissions)
    connection = 2 * attempts * RADIO.connection_setup_j
    data = used * (RADIO.tx_j_per_byte + RADIO.rx_j_per_byte)
    total = adv + scan * RADIO.scan_power_w + connection + data
    if not math.isclose(total, NETWORK_J, abs_tol=1e-8):
        raise RuntimeError('energy mismatch')
    return dict(seed=seed, generated=len(created), unsent=unsent, delivered=len(delays),
                delivery_pct=100 * len(delays) / len(created), confirmed_pct=100 * closed / len(created),
                wait_s=statistics.fmean(min(1800, delays.get(k, 1800)) for k in created),
                median_s=statistics.median(delays.values()) if delays else None,
                peak_bytes=max(n.peak for n in nodes.values() if n.kind not in HOSTILE),
                evicted=sum(n.evicted for n in nodes.values()), attempts=attempts, failed_setup=setup_failed,
                late=late, cut=cut, flood_stored=stored, sink_bytes=sink, bytes=used,
                bytes_per_generated=used / len(created), bytes_per_delivered=used / len(delays) if delays else None,
                advertising_j=adv, scan_s=scan, connection_j=connection, data_j=data, total_j=total)


def critical(n, comparisons):
    """Two-sided Bonferroni t critical value. Integrate cos(theta)^(n-2) by recurrence."""
    def area(x):
        c, s = math.cos(x), math.sin(x)
        result = s if n % 2 else x
        for power in range(2 + n % 2, n - 1, 2):
            result = (s * c**(power-1) + (power-1) * result) / power
        return result

    low, high = 0., math.pi / 2
    target = area(high) * (1 - .05 / comparisons)
    for _ in range(50):
        mid = (low + high) / 2
        if area(mid) < target:
            low = mid
        else:
            high = mid
    return math.sqrt(n-1) * math.tan(high)


def paired(rows, baseline, metric, t):
    ids = [r['seed'] for r in rows]
    if ids != [r['seed'] for r in baseline] or len(set(ids)) != len(ids):
        raise ValueError('unpaired or repeated seeds')
    changes = [r[metric] - b[metric] for r, b in zip(rows, baseline, strict=True)]
    delta, sd = statistics.fmean(changes), statistics.stdev(changes)
    half = t * sd / math.sqrt(len(ids))
    return dict(delta=delta, sd=sd, ci=[delta - half, delta + half])


MIX = Rule(mains=True, carrier='mobile')
BOUNDED = replace(MIX, bounded=True, scan='fast')
EXPLORE = dict(base=Rule(), adaptive=Rule(scan='adaptive'), fast=Rule(scan='fast'),
               fair=Rule(fair=True), retry=Rule(retry=True), small=Rule(first='small'),
               data_first=Rule(later=True), tight=Rule(slots=16), newest=Rule(slots=16, newest=True),
               mains=Rule(mains=True), fixed=replace(MIX, carrier='fixed'), mobile=MIX,
               mixed32=replace(MIX, cap=32), mixed8=replace(MIX, cap=8), bounded=BOUNDED,
               mixed_adaptive=replace(MIX, scan='adaptive'))
CONFIRM = {k: EXPLORE[k] for k in ('base', 'adaptive', 'fast', 'mobile', 'bounded')}
REFERENCES = dict(newest='tight', mixed32='mobile', mixed8='mobile', mixed_adaptive='mobile')
METRICS = ('delivery_pct', 'confirmed_pct', 'wait_s', 'flood_stored', 'sink_bytes')


def campaign(stage, fail, hostile):
    rules = EXPLORE if stage == 'explore' else CONFIRM
    seeds = SEEDS[stage]
    # One family per stage across all densities, failure rates, threats, contrasts and metrics.
    comparisons = 2 * len(DENSITIES) * (len(rules)-1) * (3 + 5)
    t = critical(len(seeds), comparisons)
    metrics = METRICS if hostile else METRICS[:3]
    hashes = base.source_hashes(Path(__file__).resolve())
    runs, summary = {}, {}
    for density in DENSITIES:
        rows = {name: [] for name in rules}
        for seed in seeds:
            for name, rule in rules.items():
                rows[name].append(run(seed, density, fail, rule, hostile))
        runs[density] = rows
        summary[density] = {}
        for name, sample in rows.items():
            ref = REFERENCES.get(name, 'base')
            means = {k: statistics.fmean(r[k] for r in sample) for k in metrics}
            delivery = base.interval([r['delivery_pct'] for r in sample])
            changes = {k: paired(sample, rows[ref], k, t) for k in metrics} if name != ref else {}
            summary[density][name] = dict(reference=ref, means=means, changes=changes, delivery=delivery)
    return dict(schema=1, python=sys.version.split()[0], stage=stage, seeds=list(seeds), fail=fail,
                hostile=hostile, rules={k: asdict(v) for k, v in rules.items()}, sha256=hashes,
                radio=asdict(RADIO), network_j=NETWORK_J, comparisons=comparisons, critical=t,
                runs=runs, summary=summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=SEEDS)
    parser.add_argument('--fail', type=float, required=True, choices=(.2, .5))
    parser.add_argument('--hostile', action='store_true')
    args = parser.parse_args()
    print(json.dumps(campaign(args.stage, args.fail, args.hostile), sort_keys=True, allow_nan=False))
