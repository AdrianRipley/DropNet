#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run every paired campaign condition, or replay one saved run's inputs.
Extended with policy comparison matrix, efficiency metrics, and statistical tests."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import statistics
import math

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet import Contact, Message
from dropnet.experiments import campaign, run_one


def t_test_paired(sample1, sample2):
    """Paired t-test for two samples. Returns (t_statistic, p_value_approx)."""
    n = len(sample1)
    if n != len(sample2) or n < 2:
        return None, None
    differences = [a - b for a, b in zip(sample1, sample2)]
    mean_diff = statistics.mean(differences)
    if n == 2:
        # For n=2, sample stdev is undefined (div by 0)
        return None, None
    sd_diff = statistics.stdev(differences)
    if sd_diff == 0:
        return 0.0, 1.0
    t_stat = mean_diff / (sd_diff / math.sqrt(n))
    # Approximate two-tailed p-value using normal approximation for large n
    # For small n, this is approximate
    return t_stat, 2 * (1 - 0.5 * (1 + math.erf(abs(t_stat) / math.sqrt(2))))


def efficiency_metrics(counters):
    """Compute per-policy efficiency metrics from counters."""
    delivered = counters.get('local_delivery', 0)
    attempts = counters.get('attempts', 0)
    attempted_bytes = counters.get('attempted_bytes', 0)
    control_bytes = counters.get('control_bytes', 0)
    total_bytes = attempted_bytes + control_bytes
    duplicates = counters.get('duplicates', 0)
    lost = counters.get('lost_transfers', 0)

    return {
        'delivery_ratio': delivered / counters.get('generated', 1) if counters.get('generated', 0) > 0 else 0,
        'bytes_per_delivery': attempted_bytes / delivered if delivered > 0 else None,
        'total_bytes_per_delivery': total_bytes / delivered if delivered > 0 else None,
        'control_overhead_ratio': control_bytes / total_bytes if total_bytes > 0 else 0,
        'duplicate_rate': duplicates / attempts if attempts > 0 else 0,
        'loss_rate': lost / attempts if attempts > 0 else 0,
        'forwarding_efficiency': delivered / attempts if attempts > 0 else 0,
    }


def policy_comparison_matrix(results, policies):
    """Generate policy comparison matrix with statistical significance."""
    matrix = {}
    for i, p1 in enumerate(policies):
        for p2 in policies[i+1:]:
            key = f"{p1}_vs_{p2}"
            # Collect paired results by seed
            by_seed = {}
            for r in results:
                if r['policy'] in (p1, p2):
                    by_seed.setdefault(r['seed'], {})[r['policy']] = r

            paired = [v for v in by_seed.values() if p1 in v and p2 in v]
            if len(paired) < 2:
                matrix[key] = {'error': 'insufficient paired samples'}
                continue

            # Delivery fraction comparison
            d1 = [v[p1]['delivery_fraction'] for v in paired]
            d2 = [v[p2]['delivery_fraction'] for v in paired]
            t_del, p_del = t_test_paired(d1, d2)

            # Bytes per generated comparison
            b1 = [v[p1]['bytes_per_generated'] for v in paired]
            b2 = [v[p2]['bytes_per_generated'] for v in paired]
            t_bytes, p_bytes = t_test_paired(b1, b2)

            # Total bytes per generated (includes control)
            tb1 = [v[p1].get('total_bytes_per_generated', 0) for v in paired]
            tb2 = [v[p2].get('total_bytes_per_generated', 0) for v in paired]
            t_tbytes, p_tbytes = t_test_paired(tb1, tb2)

            # Median latency comparison
            l1 = [v[p1].get('median_latency', 0) for v in paired if v[p1].get('median_latency') is not None]
            l2 = [v[p2].get('median_latency', 0) for v in paired if v[p2].get('median_latency') is not None]
            t_lat, p_lat = (t_test_paired(l1, l2) if l1 and l2 else (None, None))

            matrix[key] = {
                'delivery_fraction': {
                    'mean_diff': statistics.mean(d1) - statistics.mean(d2),
                    't_statistic': t_del,
                    'p_value_approx': p_del,
                    'significant_95': p_del is not None and p_del < 0.05,
                },
                'bytes_per_generated': {
                    'mean_diff': statistics.mean(b1) - statistics.mean(b2),
                    't_statistic': t_bytes,
                    'p_value_approx': p_bytes,
                    'significant_95': p_bytes is not None and p_bytes < 0.05,
                },
                'total_bytes_per_generated': {
                    'mean_diff': statistics.mean(tb1) - statistics.mean(tb2),
                    't_statistic': t_tbytes,
                    'p_value_approx': p_tbytes,
                    'significant_95': p_tbytes is not None and p_tbytes < 0.05,
                },
                'median_latency': {
                    'mean_diff': (statistics.mean(l1) - statistics.mean(l2)) if l1 and l2 else None,
                    't_statistic': t_lat,
                    'p_value_approx': p_lat,
                    'significant_95': p_lat is not None and p_lat < 0.05,
                },
                'n_paired': len(paired),
            }
    return matrix


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seeds', type=int, default=30)
    parser.add_argument('--output', type=Path, help='new output folder (must not exist)')
    parser.add_argument('--replay', type=Path, help='saved inputs JSON')
    parser.add_argument('--policy', choices=['direct', 'epidemic', 'inventory', 'compact', 'prophet', 'spray_and_wait', 'bubble_rap'], default='epidemic')
    parser.add_argument('--loss', type=float, default=0)
    parser.add_argument('--capacity', type=int, default=65536)
    parser.add_argument('--compare', action='store_true', help='run policy comparison matrix')
    parser.add_argument('--efficiency', action='store_true', help='output efficiency metrics')
    args = parser.parse_args()

    if args.replay:
        data = json.loads(args.replay.read_text(encoding='utf-8'))
        metrics = run_one([Message(**m) for m in data['messages']],
                          [Contact(**(c | {'loss': args.loss})) for c in data['contacts']],
                          args.policy, 100000 + data['seed'], args.capacity, 3600)
        if args.efficiency:
            metrics['efficiency'] = efficiency_metrics(metrics['counters'])
        print(json.dumps(metrics, indent=2))
    elif args.compare:
        # Run comparison campaign
        folder = args.output or Path(__file__).resolve().parent / 'outputs' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        print(f"Running comparison campaign in {folder}...")
        campaign_folder = campaign(folder, args.seeds)

        # Load results and compute comparison matrix
        runs = json.loads((campaign_folder / 'runs.json').read_text(encoding='utf-8'))
        policies = ['direct', 'epidemic', 'inventory', 'compact', 'prophet', 'spray_and_wait', 'bubble_rap']
        matrix = policy_comparison_matrix(runs, policies)

        # Also compute efficiency metrics per policy
        by_policy = {}
        for r in runs:
            p = r['policy']
            by_policy.setdefault(p, []).append(r)

        efficiency = {}
        for p, runs_p in by_policy.items():
            effs = [efficiency_metrics(r['counters']) for r in runs_p]
            efficiency[p] = {
                'delivery_ratio': statistics.mean(e['delivery_ratio'] for e in effs),
                'bytes_per_delivery': statistics.mean([e['bytes_per_delivery'] for e in effs if e['bytes_per_delivery'] is not None]) if any(e['bytes_per_delivery'] is not None for e in effs) else None,
                'total_bytes_per_delivery': statistics.mean([e['total_bytes_per_delivery'] for e in effs if e['total_bytes_per_delivery'] is not None]) if any(e['total_bytes_per_delivery'] is not None for e in effs) else None,
                'control_overhead_ratio': statistics.mean(e['control_overhead_ratio'] for e in effs),
                'duplicate_rate': statistics.mean(e['duplicate_rate'] for e in effs),
                'loss_rate': statistics.mean(e['loss_rate'] for e in effs),
                'forwarding_efficiency': statistics.mean(e['forwarding_efficiency'] for e in effs),
            }

        output = {
            'comparison_matrix': matrix,
            'efficiency_metrics': efficiency,
            'policies_compared': policies,
            'conditions': len({(r['contacts'], r['loss'], r['capacity']) for r in runs}),
            'seeds': args.seeds,
        }

        (campaign_folder / 'policy_comparison.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
        print(f"Comparison matrix saved to {campaign_folder / 'policy_comparison.json'}")
        print(json.dumps(output, indent=2))
    else:
        folder = args.output or Path(__file__).resolve().parent / 'outputs' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        print(campaign(folder, args.seeds).resolve())


if __name__ == '__main__':
    main()
