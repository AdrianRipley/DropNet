# SPDX-License-Identifier: GPL-3.0-or-later
"""Small adversarial flood scenario for the v0.6 local abuse limits.

One node (M) injects many long-lived messages addressed to a node (Z) that never
meets anyone, so honest relays can only carry them. Compares honest delivery and
honest store occupancy with limits off and on. Synthetic, small, not a campaign.
"""
import argparse
import json
from pathlib import Path
import random
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet import Contact, Message, Simulator, Store, StoreLimits  # noqa: E402

HONEST = [f'H{i:02d}' for i in range(10)]
LIMITS = StoreLimits(max_messages=64, max_ttl=7200, max_hop_limit=16, evict=True)
ENCOUNTER_MAX = 16


def scenario(seed, flood):
    rng = random.Random(seed)
    nodes = HONEST + ['M']
    contacts = []
    for _ in range(300):
        a, b = rng.sample(nodes, 2)
        contacts.append(Contact(rng.uniform(0, 3600), a, b, 30, 2000, 60000))
    contacts.sort(key=lambda c: c.start)
    messages = []
    for i in range(20):
        s, d = rng.sample(HONEST, 2)
        created = rng.uniform(0, 600)
        messages.append(Message(f'h{i}', s, d, created, created + 3600, 'honest', 0, 8))
    for i in range(flood):
        messages.append(Message(f'f{i}', 'M', 'Z', 0, 10 ** 7, 'x' * 200, 0, 255))
    return sorted(messages, key=lambda m: m.created), contacts


def run(seed, flood, limited, folder):
    """limited: False (all v0.6 limits off), 'no_shuffle' or 'shuffle' (limits on)."""
    stores = {n: Store(folder / f'{n}.sqlite', n, 65536, 256, LIMITS if limited else None) for n in HONEST}
    stores['M'] = Store(folder / 'M.sqlite', 'M', 10 ** 9, 10 ** 6)
    stores['Z'] = Store(folder / 'Z.sqlite', 'Z', 65536, 256)
    messages, contacts = scenario(seed, flood)
    sim = Simulator(stores, 'epidemic', seed, encounter_max_messages=ENCOUNTER_MAX if limited else None,
                    offer_shuffle_seed=seed if limited == 'shuffle' else None)
    counters = sim.run(messages, contacts, 4000)
    delivered = {mid for n in HONEST for mid, _, _ in stores[n].deliveries() if mid.startswith('h')}
    row = dict(seed=seed, flood=flood, limited=limited, honest_delivered=len(delivered),
               honest_generated=20,
               max_honest_peak_bytes=max(stores[n].peak for n in HONEST),
               max_honest_end_count=max(len(stores[n].messages(4000)) for n in HONEST),
               flood_copies_held=sum(m.id.startswith('f') for n in HONEST for m in stores[n].messages(4000)),
               storage_rejected=counters['storage_rejected'],
               encounter_budget_rejected=counters['encounter_budget_rejected'],
               evicted=sum(stores[n].evicted for n in HONEST))
    for s in stores.values():
        s.close()
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seeds', type=int, default=5)
    parser.add_argument('--flood', type=int, default=2000)
    args = parser.parse_args()
    rows = []
    for seed in range(1, args.seeds + 1):
        for flood in (0, args.flood):
            for limited in (False, 'no_shuffle', 'shuffle'):
                with tempfile.TemporaryDirectory() as tmp:
                    rows.append(run(seed, flood, limited, Path(tmp)))
    print(json.dumps(rows, indent=1))


if __name__ == '__main__':
    main()
