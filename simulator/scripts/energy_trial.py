#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One-hour synthetic trials using the sibling protocol 4 state machine. See ENERGY_TRIAL.md."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import random
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'node')]
from dropnet.energy import EnergyConfig, first_detection
from dropnet.experiments import inputs, interval
from dropnet_node import policy
from dropnet_node.api import Outcome
from dropnet_node.encounter import Encounter, KNOWN, REFUSED, STORED
from dropnet_node.envelope import ENVELOPE, ENVELOPE_SIZES, HEADER_BYTES, RECEIPT, Envelope, commit_of
from dropnet_node.links.pauses import ReconnectPause

SECONDS, SETUP, RATE = 8, 3, 2500
NETWORK_J = 62.64


@dataclass(frozen=True)
class Case:
    slots: int = policy.PHONE.envelopes
    forwarding: str = 'random'
    interval: float = 10
    advertising: float = .5
    helpers: str = ''


CASES = dict(base=Case(), cap4=Case(forwarding='cap4'), fewest=Case(forwarding='fewest'),
             store8=Case(slots=8), store32=Case(slots=32), fast_scan=Case(interval=3.7),
             fast_ad=Case(advertising=.25), fixed=Case(helpers='fixed'),
             fixed32=Case(helpers='fixed32'), mobile8=Case(helpers='mobile8'),
             mobile32=Case(helpers='mobile32'), combined=Case(helpers='mobile32', advertising=.25))


class Device:
    """One link at a time. All 40 IDs fit the receipt and remembered limits and live past the run."""

    def __init__(self, limits, forwarding='random'):
        self.budget = policy.Budget(limits)
        self.forwarding = forwarding
        self.pause = ReconnectPause()
        self.carry, self.inv, self.closed, self.sources = {}, {}, {}, {}
        self.private, self.delivered, self.due = {}, {}, {}
        self.copies = Counter()
        self.peak = self.evicted = self.revision = 0

    def inventory(self):
        return self.inv

    def room(self, via):
        self.remaining = self.budget.reserve(self.ms, via)
        return self.remaining

    def envelope(self, key):
        return self.carry.get(key)

    def receipt(self, key):
        return self.closed.get(key)

    def choose(self, ids, count):
        pool = [k for k in ids if k in self.carry]
        if self.forwarding == 'fewest':
            pool = policy.offers(pool, len(pool), self.rng)
            return sorted(pool, key=self.copies.__getitem__)[:count]
        return policy.offers(pool, min(count, 4) if self.forwarding == 'cap4' else count, self.rng)

    def taken(self, key):
        self.copies[key] += 1
        self.moved = True

    def victims(self):
        return self.sources.items()

    def store(self, env, via):
        if len(self.carry) >= self.budget.limits.envelopes:
            groups = Counter(label for label, _ in self.sources.values() if label is not None)
            if not groups:
                return False
            minimum, cutoff = policy.eviction(max(groups.values()), groups[via], self.ms)
            for key, (label, arrived) in self.victims():
                if label is not None and groups[label] >= minimum and (cutoff is None or arrived <= cutoff):
                    del self.carry[key], self.sources[key]  # evicted ID stays in inventory
                    self.evicted += 1
                    break
            else:
                return False
        self.carry[env.id] = env
        self.sources[env.id] = via, self.ms
        self.inv[env.id] = ENVELOPE, env.expires
        self.peak = max(self.peak, sum(len(e.raw) for e in self.carry.values()))
        self.revision += 1
        return True

    def admit(self, env, via):
        self.remaining -= 1
        if env.id in self.inv:
            self.budget.release(via, 1)
            self.status = KNOWN
        else:
            self.budget.consume(self.ms, via)
            self.status = REFUSED
            if self.budget.can_store(self.ms, via) and self.store(env, via):
                self.budget.record(self.ms, via)
                self.status = STORED
                self.moved = True
        return self.status

    def consider(self, env):
        if self.status != KNOWN and env.id in self.private:
            secret, delay_ms = self.private.pop(env.id)
            self.delivered[env.id] = self.ms
            self.due[env.id] = self.ms + delay_ms, env.receipt(secret)

    def learn(self, receipt, via):
        key = receipt.id
        if key in self.closed:
            return
        if via is not None:
            if not self.budget.receipt_room(self.ms):
                return
            self.budget.receipts.append(self.ms)
            self.moved = True
        self.closed[key] = receipt
        self.inv[key] = RECEIPT, receipt.expires
        self.carry.pop(key, None)
        self.sources.pop(key, None)
        self.due.pop(key, None)
        self.revision += 1

    def advance(self, ms):
        self.ms = ms
        for due, receipt in list(self.due.values()):
            if due <= ms:
                self.learn(receipt, None)


def transfer(devices, peers, start, end, seed, engine_type=Encounter):
    """Serialize alternating frames on a shared byte budget. Charge an unfinished prefix once."""
    engines = []
    for device, via in zip(devices, peers):
        device.advance(int(start * 1000))
        device.moved = False
        device.rng = random.Random(f'{seed}/order/{via}')
        engines.append(engine_type(device, not engines, 0, via, device.rng.randbytes(8)))
        engines[-1].start(start)
    room = int((end - start) * RATE)
    used = side = 0
    now = start
    while not all(engine.complete for engine in engines):
        if not engines[side].ready:
            side = 1 - side
        raw = engines[side].poll(now)
        if not raw:
            raise RuntimeError([e.closed for e in engines])
        if raw[0] == 6:
            key = Envelope(raw[1:]).id
            if key not in devices[side].carry:
                engines[side].withdraw(key, now)
                continue
        if used + len(raw) > room:
            now, used = end, room
            break
        if raw[0] == 8:
            devices[side].moved = True
        used += len(raw)
        now = start + used / RATE
        side = 1 - side
        devices[side].ms = int(now * 1000)
        engines[side].receive(raw, now)
    for device, via in zip(devices, peers):
        device.budget.release(via, device.remaining)
    complete = all(e.complete for e in engines)
    outcome = Outcome.MOVED if devices[0].moved else Outcome.IDLE if complete else Outcome.FAILED
    return used, now, outcome, complete


def pairs(seed, minute, dense, helpers):
    rng = random.Random(f'{seed}/pairs/{minute}')
    a, b = list(range(10)), list(range(10, 20))
    rng.shuffle(a)
    rng.shuffle(b)
    if rng.random() < .25:
        a[3], b[3] = b[3], a[3]
    links = [(g[i], g[i+1]) for g in (a, b) for i in (0, 2)]
    rng.shuffle(links)
    if not dense:
        links = links[:int(minute % 3 != 2)]
    if helpers and minute % 2 == 0:
        swap = int(helpers.startswith('mobile') and minute // 4 % 2)
        links.extend([(a[4], 20 + swap), (b[4], 21 - swap)])
    return links


def message(seed, msg, start):
    rng = random.Random(f'{seed}/{msg.id}')
    secret = rng.randbytes(16)
    expires = policy.expiry(start * 1000, 3, rng)
    header = bytes([ENVELOPE]) + commit_of(secret) + expires.to_bytes(4, 'big')
    env = Envelope(header + rng.randbytes(ENVELOPE_SIZES[rng.random() < .2] - HEADER_BYTES))
    return env, (secret, rng.randint(600000, 3600000))


def run(seed, dense, case, fail=.2):
    devices = [Device(replace(policy.PHONE, envelopes=case.slots), case.forwarding) for _ in range(20)]
    if case.helpers:
        limits = policy.ALWAYS_ON if case.helpers == 'fixed' else replace(
            policy.PHONE, envelopes=8 if case.helpers == 'mobile8' else 32)
        devices.extend(Device(limits, case.forwarding) for _ in range(2))
    cfg = EnergyConfig(scan_interval_s=case.interval, adv_interval_s=case.advertising)
    adv = len(devices) * 3600 * cfg.adv_event_j / case.advertising
    cfg = replace(cfg, duty_cycle=(NETWORK_J - adv) / (len(devices) * 3600 * cfg.scan_power_w))
    scan_s = len(devices) * 3600 * cfg.duty_cycle
    stats = dict(encounters=0, attempts=0, failed_setup=0, cut=0, bytes=0, unsent=0)
    created = {}
    messages, _ = inputs(seed, 0)
    for minute in range(60):
        start = minute * 60
        for device in devices:
            device.advance(start * 1000)
        for msg in messages:
            if msg.created // 60 != minute:
                continue
            env, private = message(seed, msg, start)
            created[env.id] = start * 1000
            devices[int(msg.destination[1:])].private[env.id] = private
            if not devices[int(msg.source[1:])].store(env, None):
                stats['unsent'] += 1
        for a, b in pairs(seed, minute, dense, case.helpers):
            stats['encounters'] += 1
            label = f'{seed}/{minute}/{a}/{b}'
            end = start + SECONDS
            times = []
            for i, j in ((a, b), (b, a)):
                time = first_detection(start, end, cfg, random.Random(f'{label}/scan/{i}'))
                if time is not None and not devices[i].pause.blocked(j, time, devices[i].revision):
                    times.append((time, i, j))
            if not times:
                continue
            stats['attempts'] += 1
            time, i, j = min(times)
            revision = devices[i].revision
            rng = random.Random(label)
            if rng.random() < fail or time + SETUP >= end:
                used, finish, outcome = 0, min(time + SETUP, end), Outcome.FAILED
                stats['failed_setup'] += 1
            else:
                used, finish, outcome, done = transfer(
                    (devices[i], devices[j]), (j, i), time + SETUP, end, label)
                stats['cut'] += int(not done)
                stats['bytes'] += used
            devices[i].pause.record(j, finish, revision, outcome, rng.randrange(3000) / 1000)
            # Each device has at most one opportunity per minute. Pay from its quiet tail.
            for rate in (cfg.tx_j_per_byte, cfg.rx_j_per_byte):
                debit = (cfg.connection_setup_j + used * rate) / cfg.scan_power_w
                if debit > (60 - SECONDS) * cfg.duty_cycle:
                    raise RuntimeError('insufficient scan time to pay for link')
                scan_s -= debit
    delivered = {k: (t - created[k]) / 1000 for d in devices for k, t in d.delivered.items()}
    connection = 2 * stats['attempts'] * cfg.connection_setup_j
    data = stats['bytes'] * (cfg.tx_j_per_byte + cfg.rx_j_per_byte)
    return dict(seed=seed, **stats, generated=len(created), delivered=len(delivered),
                delivery_pct=100 * len(delivered) / len(created),
                wait_s=statistics.mean(min(1800, delivered.get(k, 1800)) for k in created),
                median_s=statistics.median(delivered.values()) if delivered else None,
                peak_bytes=max(d.peak for d in devices), evicted=sum(d.evicted for d in devices),
                bytes_per_generated=stats['bytes'] / len(created),
                bytes_per_delivered=stats['bytes'] / len(delivered) if delivered else None,
                scan_s=scan_s, advertising_j=adv, connection_j=connection, data_j=data,
                total_j=adv + scan_s * cfg.scan_power_w + connection + data)


def campaign(seeds, fail):
    runs, summary = {}, {}
    for density in ('sparse', 'dense'):
        runs[density], summary[density] = {}, {}
        for name, case in CASES.items():
            rows = [run(seed, density == 'dense', case, fail) for seed in range(seeds)]
            runs[density][name] = rows
            group = {}
            for metric in rows[0].keys() - {'seed'}:
                values = [r[metric] for r in rows if r[metric] is not None]
                group[metric] = interval(values) if values else None
            for metric in ('delivery_pct', 'wait_s'):
                group['delta_' + metric] = interval([r[metric] - b[metric]
                                                     for r, b in zip(rows, runs[density]['base'], strict=True)])
            summary[density][name] = group
    return dict(schema=1, python=sys.version.split()[0], fail=fail, cases={k: asdict(v) for k, v in CASES.items()},
                assumptions=dict(seconds=SECONDS, setup_s=SETUP, bytes_per_s=RATE, network_j=NETWORK_J,
                                 hours=1, seeds=seeds, radio=asdict(EnergyConfig())),
                sha256=source_hashes(), runs=runs, summary=summary)


def source_hashes(*extra):
    files = [Path(__file__).resolve(), *extra, *[ROOT / 'dropnet' / f'{m}.py'
                                        for m in ('energy', 'experiments', 'core', 'compact')],
             *[ROOT.parent / 'node' / 'dropnet_node' / f'{m}.py'
               for m in ('policy', 'encounter', 'envelope', 'api', 'frames', 'links/pauses')]]
    return {str(p.relative_to(ROOT.parent)): sha256(p.read_bytes()).hexdigest() for p in files}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=30)
    parser.add_argument('--fail', type=float, default=.2)
    args = parser.parse_args()
    if args.seeds < 1 or not 0 <= args.fail <= 1:
        parser.error('expected positive seed count and failure probability in [0, 1]')
    print(json.dumps(campaign(args.seeds, args.fail), sort_keys=True, allow_nan=False))
