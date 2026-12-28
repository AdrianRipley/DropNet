#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sweep BLE scan duty cycle x forwarding policy; write CSV + markdown MODEL OUTPUT.

Energy values are ESTIMATES from datasheet/literature parameters (see
dropnet/energy.py PARAMETER_TABLE), not phone measurements.
"""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import statistics
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet.core import Simulator, Store
from dropnet.energy import EnergyConfig, discover_contacts, node_energy
from dropnet.experiments import inputs

POLICIES = ('direct', 'epidemic', 'inventory', 'compact')
HORIZON = 3600


def run(seed, duty, policy, contact_count):
    messages, encounters = inputs(seed, contact_count, HORIZON)
    config = EnergyConfig(duty_cycle=duty)
    contacts, stats = discover_contacts(encounters, config, seed)
    names = [f'N{i:02d}' for i in range(20)]
    with tempfile.TemporaryDirectory(prefix='dropnet-energy-') as tmp:
        stores = {n: Store(Path(tmp) / f'{n}.sqlite', n, 65536, 256) for n in names}
        try:
            sim = Simulator(stores, policy, seed, trace=True)
            sim.run(messages, contacts, HORIZON)
            delivered = len({row[0] for s in stores.values() for row in s.deliveries()})
            energy = node_energy(sim.trace, names, HORIZON, config)
        finally:
            for s in stores.values():
                s.close()
    totals = [e['total_j'] for e in energy.values()]

    def mean(key):
        return statistics.fmean(e[key] for e in energy.values())
    return dict(seed=seed, duty_cycle=duty, policy=policy, encounters=stats['encounters'],
                detected=stats['detected'], delivery_fraction=delivered / len(messages),
                mean_node_j=statistics.fmean(totals), max_node_j=max(totals),
                mean_scan_j=mean('scan_j'), mean_adv_j=mean('adv_j'),
                mean_connection_j=mean('connection_j'),
                mean_txrx_j=mean('tx_j') + mean('rx_j'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=5)
    parser.add_argument('--contacts', type=int, default=240)
    parser.add_argument('--duty', type=float, nargs='+', default=[0.01, 0.05, 0.1, 0.25, 1.0])
    parser.add_argument('--output', type=Path, help='new output directory')
    args = parser.parse_args()
    if args.seeds < 1 or args.contacts < 0 or len(set(args.duty)) != len(args.duty):
        parser.error('expected positive seeds, nonnegative contacts and distinct duty cycles')
    for duty in args.duty:
        EnergyConfig(duty_cycle=duty)
    if args.output is None:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        args.output = Path(__file__).resolve().parent / 'outputs' / 'energy' / stamp
    args.output.mkdir(parents=True, exist_ok=False)
    rows = [run(seed, duty, policy, args.contacts)
            for duty in args.duty for policy in POLICIES for seed in range(args.seeds)]
    with open(args.output / 'energy_sweep.csv', 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ['| duty | policy | detected/encounters | delivery | mean J/node/h | scan J | adv J | conn J | tx+rx J |',
             '|---|---|---|---|---|---|---|---|---|']
    for duty in args.duty:
        for policy in POLICIES:
            sel = [r for r in rows if r['duty_cycle'] == duty and r['policy'] == policy]

            def m(k):
                return statistics.fmean(r[k] for r in sel)
            lines.append(f"| {duty:g} | {policy} | {m('detected'):.1f}/{m('encounters'):.0f} | "
                         f"{m('delivery_fraction'):.3f} | {m('mean_node_j'):.2f} | {m('mean_scan_j'):.2f} | "
                         f"{m('mean_adv_j'):.3f} | {m('mean_connection_j'):.4f} | {m('mean_txrx_j'):.5f} |")
    table = '\n'.join(lines)
    print(table)
    (args.output / 'table.md').write_text(table + '\n')


if __name__ == '__main__':
    main()
