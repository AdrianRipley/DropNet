#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Paired campaign behind NETWORK_DESIGN_STUDY.md. MODEL OUTPUT, not radio measurements.

  python3 scripts/network_design.py run [--group NAME ...] [--seeds 10] [--jobs 3]
  python3 scripts/network_design.py report

`run` appends one line per run to scripts/outputs/network-design/runs.jsonl and skips
what is already there, so it can be stopped and repeated. `report` writes a timestamped
summary next to runs.jsonl and prints the tables. Both commands replay the historical model.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
import gc
import json
from math import sqrt
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dropnet.netdesign import Design, simulate
from dropnet.town import build

RUNS = ROOT / 'scripts/outputs/network-design/runs.jsonl'
RESULTS = RUNS.parent / 'NETWORK_DESIGN_RESULTS.json'

FAST, SLOW = (120.0, 1200.0), (600.0, 3600.0)
BAD_RADIO = dict(fail=0.5, rate=2500.0, scan_active=(1.0, 30.0), scan_idle=(1.0, 120.0))
RULES = {
    'today': dict(),
    'nohop': dict(hop_limit=None),
    'hidden': dict(hop_limit=None, hidden=True),
    'receipts': dict(hop_limit=None, hidden=True, receipts=FAST),
    'receipts-slow': dict(hop_limit=None, hidden=True, receipts=SLOW),
    'receipts-hop11': dict(hidden=True, receipts=FAST),
    'receipts-visible': dict(hop_limit=None, receipts=FAST),
    'direct': dict(hop_limit=None, relay=False),
}


def case(people, rate, rules, queue=512, fixed=0, ios=0.0, summary='full', memory=None, bad=False):
    name = f'{people}p {rate:g}/day {rules} q{queue}'
    name += (f' fixed{fixed}' if fixed else '') + (f' ios{round(ios * 100)}' if ios else '')
    name += (f' memory{memory}' if memory else '') + (' delta' if summary == 'delta' else '')
    name += ' bad-radio' if bad else ''
    return name, dict(people=people, rate=rate, fixed=fixed), dict(
        RULES[rules], queue=queue, ios=ios, summary=summary, memory=memory, **(BAD_RADIO if bad else {}))


# In order of importance: the first groups answer every question at 150 people.
GROUPS = {
    'rules': [case(150, 4, r) for r in RULES],
    'fixed': [case(150, 4, 'receipts', 2048, fixed=f) for f in (0, 1, 3, 10)],
    'ios': [case(150, 4, 'receipts', 2048, fixed=f, ios=i) for f in (0, 3) for i in (0.3, 0.6)],
    'queue': [case(150, r, 'receipts', q) for r in (4, 10) for q in (512, 2048, 8192)],
    'load': [case(150, r, 'receipts', 2048) for r in (1, 4, 10, 20)] + [case(60, r, 'receipts', 2048) for r in (1, 4, 10, 25, 50, 100)],
    'small': [case(60, 4, r) for r in ('today', 'nohop', 'hidden', 'receipts')]
             + [case(60, 4, 'receipts', 2048, fixed=f) for f in (1, 3, 10)]
             + [case(60, 4, 'receipts', 2048, ios=0.6)],
    'delta': [case(150, r, 'receipts', q, summary='delta') for r, q in ((4, 2048), (10, 2048), (20, 2048), (20, 8192))],
    # Is it the receipt, or only the room? Same rules without receipts, with more memory or more queue.
    'memory': [case(150, 4, 'hidden', memory=4096), case(150, 4, 'hidden', 2048)],
    'radio': [case(150, r, 'receipts', 2048, bad=True) for r in (4, 10)],
    'large': [case(400, 1, r) for r in ('today', 'nohop', 'receipts')]
             + [case(400, 1, 'receipts', fixed=f) for f in (3, 10)] + [case(400, 4, 'receipts', 2048)],
}


def execute(name, scene, rules, seed):
    gc.disable()                       # no reference cycles worth collecting; about 10 % faster
    started = time.perf_counter()
    metrics = simulate(build(seed=seed, **scene), Design(**rules), seed, replay=True)
    return dict(case=name, seed=seed, seconds=round(time.perf_counter() - started, 1), **metrics)


def load():
    rows = {}
    if RUNS.exists():
        for line in RUNS.read_text().splitlines():
            row = json.loads(line)
            if (row['case'], row['seed']) in rows:
                raise ValueError('duplicate case and seed')
            rows[row['case'], row['seed']] = row
    return rows


def run(groups, seeds, jobs):
    done = load()
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    todo = {}
    for group in groups:
        for name, scene, rules in GROUPS[group]:
            for seed in range(seeds):
                if (name, seed) not in done:
                    todo[name, seed] = (name, scene, rules, seed)
    print(f'{len(todo)} runs to do', flush=True)
    with ProcessPoolExecutor(jobs, max_tasks_per_child=1) as pool, RUNS.open('a') as out:
        for i, future in enumerate(as_completed([pool.submit(execute, *item) for item in todo.values()]), 1):
            row = future.result()
            out.write(json.dumps(row) + '\n')
            out.flush()
            print(i, row['case'], row['seed'], f"{row['seconds']} s", flush=True)


# Two-sided 95 % Student t for n - 1 degrees of freedom.
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201,
       12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093}

# (variant, reference): same seeds, movements and messages.
PAIRS = [
    ('150p 4/day nohop q512', '150p 4/day today q512'),
    ('150p 4/day hidden q512', '150p 4/day nohop q512'),
    ('150p 4/day receipts q512', '150p 4/day hidden q512'),
    ('150p 4/day receipts-slow q512', '150p 4/day hidden q512'),
    ('150p 4/day receipts-slow q512', '150p 4/day receipts q512'),
    ('150p 4/day hidden q512 memory4096', '150p 4/day hidden q512'),
    ('150p 4/day hidden q2048', '150p 4/day hidden q512'),
    ('150p 4/day receipts q2048', '150p 4/day hidden q2048'),
    ('150p 4/day receipts-hop11 q512', '150p 4/day receipts q512'),
    ('150p 4/day receipts q512', '150p 4/day receipts-visible q512'),
    ('150p 4/day receipts q512', '150p 4/day today q512'),
    ('60p 4/day nohop q512', '60p 4/day today q512'),
    ('60p 4/day hidden q512', '60p 4/day nohop q512'),
    ('60p 4/day receipts q512', '60p 4/day hidden q512'),
    ('400p 1/day nohop q512', '400p 1/day today q512'),
    ('400p 1/day receipts q512', '400p 1/day today q512'),
] + [(f'{p}p {r}/day receipts q{q} fixed{f}', f'{p}p {r}/day receipts q{q}')
     for p, r, q, counts in ((150, 4, 2048, (1, 3, 10)), (60, 4, 2048, (1, 3, 10)), (400, 1, 512, (3, 10))) for f in counts] + [
    (f'150p {r}/day receipts q{q}', f'150p {r}/day receipts q512') for r in (4, 10) for q in (2048, 8192)] + [
    ('150p 4/day receipts q2048 ios30', '150p 4/day receipts q2048'),
    ('150p 4/day receipts q2048 ios60', '150p 4/day receipts q2048'),
    ('150p 4/day receipts q2048 fixed3 ios30', '150p 4/day receipts q2048 ios30'),
    ('150p 4/day receipts q2048 fixed3 ios60', '150p 4/day receipts q2048 ios60'),
    ('60p 4/day receipts q2048 ios60', '60p 4/day receipts q2048'),
    ('150p 4/day receipts q2048 bad-radio', '150p 4/day receipts q2048'),
    ('150p 10/day receipts q2048 bad-radio', '150p 10/day receipts q2048'),
] + [(f'150p {r}/day receipts q2048 delta', f'150p {r}/day receipts q2048') for r in (4, 10, 20)]
PAIRED = ('delivered', 'delivered_24h', 'latency_p50_h', 'informed', 'data_kb', 'total_kb', 'airtime_min', 'queue_mean')


def half_width(values):
    """Keep the original rounding through 20 runs. Use conservative df=19 beyond it."""
    if len(values) < 2:
        return None
    return T95[min(len(values) - 1, 19)] * statistics.stdev(values) / sqrt(len(values))


def interval(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    half = half_width(values)
    return [float(f'{statistics.fmean(values):.4g}'), None if half is None else float(f'{half:.2g}')]


def cell(value, scale, sign=''):
    if value is None:
        return ''
    mean, half = value
    return f'{mean * scale:{sign}.3g}' + (f' ± {half * scale:.2g}' if half is not None else '')


def table(cases, names, columns):
    print('| Case | ' + ' | '.join(columns) + ' |\n|---|' + '---:|' * len(columns))
    for name in names:
        if name in cases:
            cells = []
            for column in columns:
                value = cases[name]['metrics'].get(column)
                scale = 100 if column in SHARES else 1
                cells.append(cell(value, scale))
            print(f'| {name} | ' + ' | '.join(cells) + ' |')
    print()


SHARES = ('delivered', 'delivered_24h', 'delivered_6h', 'informed', 'queue_full')
COLUMNS = {
    'main': ('per_day', 'delivered', 'delivered_24h', 'latency_p50_h', 'informed', 'informed_p50_h', 'queue_mean', 'queue_full'),
    'traffic': ('data_kb', 'receipt_kb', 'summary_kb', 'control_kb', 'total_kb', 'copies', 'airtime_min', 'hops_p95', 'hops_max',
                'receipts_peak', 'fixed_queue_peak'),
}


def report():
    rows = load()
    if not rows:
        raise ValueError('no runs to report')
    cases = {}
    for group in GROUPS.values():
        for name, scene, rules in group:
            mine = [rows[key] for key in sorted(rows) if key[0] == name]
            if mine and name not in cases:
                metrics = {k: interval([r[k] for r in mine]) for k in mine[0] if k not in ('case', 'seed', 'seconds')}
                cases[name] = dict(scene=scene, rules=rules, seeds=len(mine), seconds_max=max(r['seconds'] for r in mine),
                                   seed_ids=[r['seed'] for r in mine],
                                   metrics={k: v for k, v in metrics.items() if v is not None},
                                   delivered_by_seed=[round(r['delivered'], 4) for r in mine])
    pairs = []
    for name, reference in PAIRS:
        seeds = sorted(s for c, s in rows if c == name and (reference, s) in rows)
        if len(seeds) > 1:
            pairs.append(dict(case=name, reference=reference, seeds=len(seeds), seed_ids=seeds, difference={
                k: interval([rows[name, s][k] - rows[reference, s][k] for s in seeds
                             if rows[name, s][k] is not None and rows[reference, s][k] is not None]) for k in PAIRED}))
    note = ('Historical model replay. Values are [mean, 95 % Student half width over seeds]. '
            'One value has no interval. Degrees of freedom are capped at 19.')
    result = RESULTS.with_name(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ-') + RESULTS.name)
    with result.open('x', encoding='utf-8') as out:
        json.dump(dict(note=note, cases=cases, paired=pairs), out, separators=(',', ':'))
        out.write('\n')
    for title, columns in COLUMNS.items():
        for group, items in GROUPS.items():
            print(f'### {group}: {title}\n')
            table(cases, [name for name, _, _ in items], columns)
    print('### paired differences\n\n| Case | Reference | Seeds | ' + ' | '.join(PAIRED) + ' |\n|---|---|---:|' + '---:|' * len(PAIRED))
    for pair in pairs:
        cells = [cell(v, 100 if k in SHARES else 1, '+') for k, v in pair['difference'].items()]
        print(f"| {pair['case']} | {pair['reference']} | {pair['seeds']} | " + ' | '.join(cells) + ' |')
    print(f'\n{len(rows)} runs, {result.relative_to(ROOT)}, {result.stat().st_size} bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('run', 'report'))
    parser.add_argument('--group', nargs='+', choices=GROUPS, default=list(GROUPS))
    parser.add_argument('--seeds', type=int, default=10)
    parser.add_argument('--jobs', type=int, default=3, choices=(1, 2, 3))
    args = parser.parse_args()
    if args.command == 'run':
        run(args.group, args.seeds, args.jobs)
    else:
        report()
