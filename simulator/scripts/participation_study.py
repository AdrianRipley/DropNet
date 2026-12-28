#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Campaign behind PARTICIPATION_STUDY.md. MODEL OUTPUT, not radio measurements.

  python3 scripts/participation_study.py run [--only KIND ...] [--seeds 10] [--jobs 3]
  python3 scripts/participation_study.py report

Every seed is an invented town of 400 people. All runs of a town have the same movements and the same 120
messages between the same twenty pairs; only what the other phones do changes:

  direct        this percentage of the town takes part, but nobody carries for others
  share         this percentage of the town takes part and carries; larger groups contain the smaller ones
  writing       as share, plus the other messages that the town writes between people who take part
  loss-random   everybody takes part; at the end of the day of writing this percentage of the phones, chosen at
                random but never a recipient's, goes silent for good
  loss-busiest  as loss-random, starting from the phones that meet most people

`run` appends one line per run to scripts/outputs/participation/runs.jsonl, skips what is already there and
compares everything with the published PARTICIPATION_RESULTS.jsonl. `report` prints the tables of the study.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from math import inf, isclose
from pathlib import Path
import random
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
from dropnet.netdesign import Design, simulate
from dropnet.town import DAY, HOUR, Scenario, build
from network_design import half_width

RUNS = ROOT / 'scripts/outputs/participation/runs.jsonl'
RESULTS = ROOT / 'PARTICIPATION_RESULTS.jsonl'

PEOPLE, DAYS, PAIRS, EACH = 400, 6, 20, 6
MIDNIGHT = 3 * DAY                     # end of the third day, the one in which the messages are written
RULES = dict(hop_limit=None, hidden=True, receipts=(120.0, 1200.0), queue=2048, summary='delta')

TABLES = {
    'More people carry': [('direct', 100, 'Nobody: author and recipient must meet')] + [
        ('share', v, label) for v, label in ((10, 'One in ten'), (20, 'One in five'), (30, 'Three in ten'),
                                             (50, 'Half the town'), (75, 'Three in four'), (100, 'Everybody'))],
    'The same groups, with other messages too': [
        ('writing', v, label) for v, label in ((10, 'One in ten'), (20, 'One in five'), (50, 'Half the town'),
                                               (100, 'Everybody'))],
    'Phones go silent for good': [('loss-random', 0, 'None')] + [
        ('loss-random', v, f'{v} %, at random') for v in (25, 50, 75)] + [
        ('loss-busiest', v, f'{v} %, starting from those that meet most people') for v in (10, 25, 50)],
}
# (reference, variant, label): same towns, movements and messages, so the difference is taken inside each town.
CHANGES = [
    (('direct', 100), ('share', 10), 'One in ten carry, instead of nobody'),
    (('direct', 100), ('share', 20), 'One in five carry, instead of nobody'),
    (('share', 50), ('share', 75), 'Three in four carry, instead of half'),
    (('share', 75), ('share', 100), 'Everybody carries, instead of three in four'),
    (('share', 100), ('writing', 100), 'Everybody carries, with other messages too'),
    (('loss-random', 0), ('loss-random', 25), '25 % go silent at random, instead of none'),
    (('loss-random', 0), ('loss-random', 50), '50 % go silent at random, instead of none'),
    (('loss-random', 25), ('loss-busiest', 25), '25 %: those that meet most people, instead of at random'),
    (('loss-random', 50), ('loss-busiest', 50), '50 %: those that meet most people, instead of at random'),
]


def prepare(seed):
    """The town, its people in the order in which they join, and the 120 messages."""
    town = build(PEOPLE, seed, DAYS, rate=2.0)
    rng = random.Random(f'pairs/{seed}')
    pairs = []
    # Drawn from the messages that the town would write: some pairs live or work together, others never meet.
    for _, author, recipient, _ in rng.sample(town.messages, len(town.messages)):
        if (author, recipient) not in pairs:
            pairs.append((author, recipient))
        if len(pairs) == PAIRS:
            break
    correspondents = sorted({person for pair in pairs for person in pair})
    others = [person for person in range(PEOPLE) if person not in correspondents]
    rng.shuffle(others)
    messages = []
    for author, recipient in pairs:
        for _ in range(EACH):
            written = 2 * DAY + rng.uniform(7, 23) * HOUR
            messages.append((written, author, recipient, rng.choices((262, 502, 998), (85, 12, 3))[0]))
    return town, correspondents + others, sorted(messages)


def company(stays):
    """How many different people each person is ever in the same place with."""
    places, met = {}, [set() for _ in stays]
    for person, mine in enumerate(stays):
        for start, end, place in mine:
            places.setdefault(place, []).append((start, end, person))
    for visits in places.values():
        visits.sort()
        for i, (_, end, person) in enumerate(visits):
            for start, _, other in visits[i + 1:]:
                if start >= end:
                    break
                if other != person:
                    met[person].add(other)
                    met[other].add(person)
    return [len(people) for people in met]


def scene(kind, value, seed):
    """One case: the town with the stays and messages of this case, who takes part, and the 120 messages."""
    town, order, measured = prepare(seed)
    stays, messages, active = town.stays, list(measured), set(range(PEOPLE))
    count = round(PEOPLE * value / 100)
    if kind in ('direct', 'share', 'writing'):
        correspondents = {person for message in measured for person in message[1:3]}
        active = set(order[:max(count, len(correspondents))])
        stays = [mine if person in active else [] for person, mine in enumerate(stays)]
        if kind == 'writing':
            messages += [m for m in town.messages if m[1] in active and m[2] in active]
    elif kind.startswith('loss'):
        recipients = {message[2] for message in measured}
        silent = [person for person in order if person not in recipients]
        random.Random(f'loss/{seed}').shuffle(silent)
        if kind == 'loss-busiest':
            met = company(stays)
            silent.sort(key=lambda person: -met[person])
        silent = set(silent[:count])
        stays = [[(start, min(end, MIDNIGHT), place) for start, end, place in mine if start < MIDNIGHT]
                 if person in silent else mine for person, mine in enumerate(stays)]
    case = Scenario(town.horizon, stays, sorted(messages), PEOPLE, town.ios_rank, town.app_open, town.measure)
    return case, active, measured


def median(waits):
    """With 120 messages the wait of the 61st to arrive, or None if fewer than 61 arrive."""
    middle = sorted(waits)[len(waits) // 2]
    return None if middle == inf else middle


def execute(kind, value, seed):
    started = time.perf_counter()
    case, active, measured = scene(kind, value, seed)
    trace, chosen = {}, set(measured)
    simulate(case, Design(**RULES, relay=kind != 'direct'), seed, trace, replay=True)
    arrivals = [(message[0], trace['delivered'].get(i, inf)) for i, message in enumerate(case.messages) if message in chosen]
    waits = [(arrived - written) / HOUR for written, arrived in arrivals]    # what never arrives waits for ever
    total = len(waits)

    def within(hours):
        return sum(wait <= hours for wait in waits) / total
    return dict(kind=kind, value=value, seed=seed, people=len(active), messages=total, all_messages=len(case.messages),
                delivered=within(72), delivered_24h=within(24), delivered_12h=within(12),
                delivered_first_day=sum(arrived <= MIDNIGHT for _, arrived in arrivals) / total,
                median_h=median(waits), seconds=round(time.perf_counter() - started, 1))


def load(path):
    rows = map(json.loads, path.read_text().splitlines()) if path.exists() else ()
    loaded = {}
    for row in rows:
        key = row['kind'], row['value'], row['seed']
        if key in loaded:
            raise ValueError('duplicate case and seed')
        loaded[key] = row
    return loaded


def same(a, b):
    """Equal but for the time taken; other machines may round the last digits of a wait differently."""
    return a.keys() == b.keys() and all(
        a[k] == b[k] or isinstance(a[k], float) and isinstance(b[k], float) and isclose(a[k], b[k], rel_tol=1e-6)
        for k in a if k != 'seconds')


def run(kinds, seeds, jobs):
    done, published = load(RUNS), load(RESULTS)
    cases = [(kind, value, seed) for seed in range(seeds) for rows in TABLES.values() for kind, value, _ in rows]
    todo = [case for case in cases if case not in done and case[0] in kinds]
    print(f'{len(todo)} runs to do', flush=True)
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(jobs) as pool, RUNS.open('a') as out:
        for i, future in enumerate(as_completed([pool.submit(execute, *case) for case in todo]), 1):
            row = future.result()
            out.write(json.dumps(row) + '\n')
            out.flush()
            print(i, row['kind'], row['value'], 'town', row['seed'], f"{row['seconds']} s", flush=True)
    done = load(RUNS)
    known = [case for case in done if case in published]
    equal = sum(same(done[case], published[case]) for case in known)
    print(f'{len(done)} runs in {RUNS.relative_to(ROOT)}; {equal} of the {len(known)} also in {RESULTS.name} are equal')


def spread(values, unit, sign=''):
    half = half_width(values)
    error = '' if half is None else f' ± {half:.1f}'
    return f'{statistics.fmean(values):{sign}.1f}{error} {unit}'.replace('-', '−')


def tables(rows):
    """Markdown tables: means and 95 % Student intervals over the towns."""
    def of(case):
        return [row for (kind, value, _), row in sorted(rows.items()) if (kind, value) == case]
    text = []
    for title, cases in TABLES.items():
        columns = {'delivered': 'In 72 h', 'delivered_24h': 'In 24 h'}
        if cases[0][0] == 'loss-random':
            columns = {'delivered_first_day': 'By that midnight', **columns}
        text += [f'### {title}', '', '| | People | ' + ' | '.join(columns.values()) + ' | Median wait |',
                 '|---|---:|' + '---:|' * len(columns) + '---:|']
        for kind, value, label in cases:
            towns = of((kind, value))
            medians = [row['median_h'] for row in towns]
            never = medians.count(None)
            cells = [spread([100 * row[column] for row in towns], '%') for column in columns]
            cells.append(f'no median in {never} of {len(towns)} towns' if never else spread(medians, 'h'))
            if kind == 'writing':
                label += f", {statistics.fmean(row['all_messages'] for row in towns) / DAYS:.0f} messages a day"
            text.append(f"| {label} | {towns[0]['people']} | " + ' | '.join(cells) + ' |')
        text.append('')
    text += ['### Differences inside each town', '', '| Change | In 72 h | In 24 h | Median wait |', '|---|---:|---:|---:|']
    for reference, variant, label in CHANGES:
        pairs = list(zip(of(reference), of(variant), strict=True))
        if any(a['seed'] != b['seed'] for a, b in pairs):
            raise ValueError('mismatched seeds in paired comparison')
        cells = [spread([100 * (b[k] - a[k]) for a, b in pairs], 'points', '+') for k in ('delivered', 'delivered_24h')]
        waits = [(a['median_h'], b['median_h']) for a, b in pairs]
        cells.append('no median' if any(None in pair for pair in waits) else spread([b - a for a, b in waits], 'h', '+'))
        text.append(f'| {label} | ' + ' | '.join(cells) + ' |')
    return text


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('run', 'report'))
    every = list(dict.fromkeys(kind for rows in TABLES.values() for kind, _, _ in rows))
    parser.add_argument('--only', nargs='+', choices=every, default=every, metavar='KIND')
    parser.add_argument('--seeds', type=int, default=10)
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args()
    if args.command == 'run':
        run(args.only, args.seeds, args.jobs)
    else:
        print('\n'.join(tables(load(RESULTS))))
