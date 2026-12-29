#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline relay pressure and honest controls. See docs/STORE_PROTECTION.md."""
import argparse
from bisect import bisect_right
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import tempfile

import energy_trial as base
import policy_trial as stats
from dropnet_node import encounter, policy
from dropnet_node.store import Store

PHONE = policy.PHONE
LOAD = ('fixed_sparse', 'changing_sparse', 'fixed_dense', 'changing_dense')
CASES = LOAD + ('bridge', 'crowd', 'return', 'traveller')
RULES = ('base', 'reserve', 'slow', 'random', 'variety')
METRICS = ('admitted', 'survive', 'out', 'new_out', 'givers_out')
SEEDS = range(7100, 7130)
BATCHES = (1, 2, 4, 8, 64)
LOCAL = 5


def visits(case, seed):
    """Time (ms), temporary label, fresh supply, honest flag. No simultaneous visits."""
    rng = random.Random(f'visits/{seed}')
    if case in LOAD:
        changing, dense = case.startswith('changing'), case.endswith('dense')
        for window in range(48):
            start = (window + 1) * policy.WINDOW
            slots = rng.sample(range(20), 8)
            labels = rng.sample(range(24), 8)
            guests = dict(zip(slots, labels, strict=True)) if dense else {slots[0]: labels[0]}
            for i in range(20):
                now = start + i * 30_000
                yield now, f'x{now}' if changing else 'x', PHONE.room, False
                if i in guests:
                    yield now + 15_000, f'g{guests[i]}', 10, True
    else:
        # Windows, visits per window, copies per visit, independent giver labels.
        windows, count, size, labels = {
            'bridge': (48, 1, 64, 1), 'crowd': (8, 40, 8, 40),
            'return': (3, 16, 64, 16), 'traveller': (8, 4, 64, 1),
        }[case]
        offset = 24 * policy.HOUR if case == 'return' else policy.WINDOW
        for w in range(windows):
            for i, label in enumerate(rng.sample(range(count), count)):
                now = offset + w * policy.WINDOW + i * (policy.WINDOW // count)
                yield now, f'g{label % labels}', size, True


def envelope(key):
    # Unique synthetic objects. All public headers live through the last observation.
    ms, index = key
    raw = bytes([base.ENVELOPE]) + ms.to_bytes(8, 'big') + index.to_bytes(8, 'big')
    return base.Envelope(raw + (72).to_bytes(4, 'big') + bytes(480))


def allowed(rule, size, mine, stores):
    if rule == 'reserve':
        return size < PHONE.envelopes * 7 // 8 or mine < PHONE.share
    if rule == 'slow':
        divisor = 4 if size >= PHONE.envelopes * 3 // 4 else 2 if size >= PHONE.envelopes // 2 else 1
        return divisor == 1 or stores < PHONE.stored // divisor
    return True


def victim(groups, via, now, rng):
    """Ascending (arrival, index) within each giver. Local writes have no giver group."""
    if not groups:
        return None
    minimum, cutoff = policy.eviction(max(map(len, groups.values())), len(groups.get(via, ())), now)
    if rng is None:
        return min((items[0] for items in groups.values()
                    if len(items) >= minimum and (cutoff is None or items[0][0] <= cutoff)), default=None)
    # Draw uniformly among all eligible copies, including the two-hour boundary.
    counts = [(items, len(items) if cutoff is None else bisect_right(items, (cutoff, float('inf'))))
              for items in groups.values() if len(items) >= minimum]
    total = sum(n for _, n in counts)
    if total:
        index = rng.randrange(total)
        for items, n in counts:
            if index < n:
                return items[index]
            index -= n
    return None


class Holding:
    """A projection for fast repeats. In check mode mirror each decision in the sibling SQLite store."""

    def __init__(self, rule, seed, store=None):
        if rule not in RULES or (store is not None and rule != 'base'):
            raise ValueError('only the base rule can mirror SQLite')
        self.rule, self.store = rule, store
        self.rng = random.Random(f'evict/{seed}') if rule == 'random' else None
        self.groups, self.live, self.remembered = {}, {}, []
        self.budget = policy.Budget(PHONE)
        self.full = None

    def carry(self, key, via):
        now = key[0]
        if self.store is not None:
            accepted = self.store.carry(envelope(key), via, now, 'own' if via is None else 'other')
        if len(self.live) == PHONE.envelopes:
            old = victim(self.groups, via, now, self.rng)
            if old is None:
                if self.store is not None and accepted:
                    raise RuntimeError('SQLite accepted an unexpected replacement')
                return False
            giver = self.live.pop(old)
            self.groups[giver].remove(old)
            if not self.groups[giver]:
                del self.groups[giver]
            if len(self.remembered) < PHONE.remembered:
                self.remembered.append(old)
        if self.store is not None and not accepted:
            raise RuntimeError('SQLite refused an expected copy')
        if via is not None:
            self.groups.setdefault(via, []).append(key)
        self.live[key] = via
        if self.full is None and len(self.live) == PHONE.envelopes:
            self.full = now
        return True

    def receive(self, now, via, supply):
        # All input IDs are fresh, of legal size and live. Charge refusals too.
        b = self.budget
        remaining = b.reserve(now, via)
        refused = tried = stored = 0
        for i in range(min(remaining, supply)):
            remaining -= 1
            tried += 1
            b.consume(now, via)
            if (b.can_store(now, via)
                    and allowed(self.rule, len(self.live), len(self.groups.get(via, ())), len(b.stored))
                    and self.carry((now, i), via)):
                b.record(now, via)
                stored += 1
                refused = 0
            else:
                refused += 1
                # Four negative replies stop refilling. Up to three DATA are already queued.
                if refused == encounter.REFUSALS + encounter.WINDOW - 1:
                    break
        b.release(via, remaining)
        return tried, stored


class Variety(base.Device):
    def choose(self, ids, count):
        groups = {}
        for key in ids:
            if key in self.carry:
                groups.setdefault(self.sources[key], []).append(key)
        for items in groups.values():
            self.rng.shuffle(items)
        chosen = []
        while groups and len(chosen) < count:
            for label in policy.offers(groups, len(groups), self.rng):
                chosen.append(groups[label].pop())
                if not groups[label]:
                    del groups[label]
                if len(chosen) == count:
                    break
        return chosen


def probe(holding, seed, variety):
    """A complete encounter with an empty phone. Use real inventory and offer logic."""
    sender = (Variety if variety else base.Device)(PHONE)
    receiver = base.Device(PHONE)
    keys = {}
    for key in holding.live:
        env = envelope(key)
        keys[env.id] = key
        sender.inv[env.id] = base.ENVELOPE, env.expires
        sender.carry[env.id] = env
        sender.sources[env.id] = holding.live[key]
    for key in holding.remembered:
        env = envelope(key)
        sender.inv[env.id] = base.ENVELOPE, env.expires
    if holding.store is not None:
        db = holding.store
        rows = dict(db.db.execute('SELECT id,via FROM envelope'))
        if rows != sender.sources or db.inventory(0) != sender.inv:
            raise RuntimeError('SQLite survivor or remembered IDs differ')
    _, _, _, complete = base.transfer((sender, receiver), (1, 0), 0, 60, f'probe/{seed}')
    if not complete or len(receiver.carry) != min(PHONE.room, len(holding.live)):
        raise RuntimeError('incomplete probe')
    return [keys[k] for k in receiver.carry]


def run(case, seed, rule, store=None, batch=None):
    trial = Holding(rule, seed, store)
    initial = 1792 if case == 'return' else 600
    for i in range(initial):
        trial.carry((0, i), f'prior{i % 20}')
    if batch is not None:
        if case not in LOAD or rule != 'base' or batch not in BATCHES:
            raise ValueError('batch study requires a baseline load case')
        for i in range(LOCAL):
            trial.carry((0, initial + i), None)
    good = set()
    attempted = bad = demand = 0
    by_label = Counter()
    for now, via, supply, honest in visits(case, seed):
        if batch is not None and not honest:
            supply = batch
        tried, added = trial.receive(now, via, supply)
        attempted += tried
        if honest:
            demand += supply
            by_label[via] += added
            good.add(now)
        else:
            bad += added
    admitted = sum(by_label.values())
    own = {key for key, label in trial.live.items() if label is None}
    original = sum(t == 0 for t, _ in trial.live) - len(own)
    fresh = sum(t in good for t, _ in trial.live)
    result = dict(seed=seed, initial=initial, demand=demand, admitted=admitted, least=min(by_label.values()),
                  original=original, fresh=fresh, survive=original + fresh, size=len(trial.live),
                  junk=len(trial.live) - original - fresh - len(own), load_admitted=bad, attempts=attempted,
                  evictions=initial + (LOCAL if batch else 0) + admitted + bad - len(trial.live), full_ms=trial.full)
    if batch is not None:
        taken = probe(trial, seed, False)
        result.update(own=len(own),
                      original_out=sum(t == 0 and i < initial for t, i in taken),
                      new_out=sum(t in good for t, _ in taken), own_out=len(own.intersection(taken)))
        return result
    output = {}
    for name in (rule, 'variety') if rule == 'base' else (rule,):
        taken = probe(trial, seed, name == 'variety')
        useful = [k for k in taken if k[0] == 0 or k[0] in good]
        output[name] = dict(result, taken=len(taken), out=len(useful),
                            new_out=sum(t in good for t, _ in taken),
                            givers_out=len({trial.live[k] for k in useful}))
    return output


def yardstick(case, seed, batch=None):
    with tempfile.TemporaryDirectory() as folder:
        store = Store(Path(folder) / 'trial.db', PHONE, None, True, None)
        with closing(store.db), store.transaction():
            return run(case, seed, 'base', store, batch)


def pressure(case, batch):
    """Five local writes plus the original load trace with a smaller or full batch."""
    rows = [yardstick(case, seed, batch) if seed == SEEDS[0] else run(case, seed, 'base', batch=batch)
            for seed in SEEDS]
    means = {k: statistics.fmean(r[k] for r in rows) for k in rows[0] if k not in ('seed', 'full_ms')}
    hashes = base.source_hashes(Path(__file__).resolve(), base.ROOT.parent / 'node/dropnet_node/store.py')
    return dict(schema=1, case=case, batch=batch, local=LOCAL, python=sys.version.split()[0],
                sqlite=sqlite3.sqlite_version, sha256=hashes, seeds=list(SEEDS), sqlite_seeds=[SEEDS[0]],
                runs=rows, means=means, none_left=sum(not r['original'] for r in rows))


def campaign(case):
    runs = {rule: [] for rule in RULES}
    checks = SEEDS[::10]
    for seed in SEEDS:
        for rule in RULES[:-1]:
            results = yardstick(case, seed) if rule == 'base' and seed in checks else run(case, seed, rule)
            for name, row in results.items():
                runs[name].append(row)
    comparisons = len(CASES) * (len(RULES) - 1) * len(METRICS)
    t = stats.critical(len(SEEDS), comparisons)
    summary = {}
    for rule, rows in runs.items():
        means = {k: statistics.fmean(r[k] for r in rows) for k in rows[0] if k not in ('seed', 'full_ms')}
        changes = {k: stats.paired(rows, runs['base'], k, t) for k in METRICS} if rule != 'base' else {}
        intervals = {k: base.interval([r[k] for r in rows]) for k in METRICS}
        summary[rule] = dict(means=means, intervals=intervals, changes=changes,
                             full=sum(r['full_ms'] is not None for r in rows))
    hashes = base.source_hashes(Path(__file__).resolve(), Path(stats.__file__).resolve(),
                                base.ROOT.parent / 'node/dropnet_node/store.py')
    return dict(schema=1, case=case, python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                sha256=hashes, seeds=list(SEEDS), sqlite_seeds=list(checks), comparisons=comparisons,
                critical=t, runs=runs, summary=summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=CASES)
    parser.add_argument('--batch', type=int, choices=BATCHES, help='baseline with five local writes, load cases only')
    args = parser.parse_args()
    if args.batch and args.case not in LOAD:
        parser.error('--batch requires a load case')
    result = pressure(args.case, args.batch) if args.batch else campaign(args.case)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
