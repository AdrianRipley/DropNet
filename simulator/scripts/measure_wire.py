# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte/fragment measurements for wire v1 vs compact wire v2 (2026-12-07).

Codec numbers are exact serialized byte counts from dropnet.wire (byte-identical
to android/core). Fragment counts use the ATT value sizes listed below; they are
not measured on radio hardware and say nothing about energy per byte.
The optional --sim section is a SMALL labelled simulator comparison, not the
2160-run campaign. Usage: python3 scripts/measure_wire.py [--sim] [--json PATH]
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import statistics
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dropnet import compact, core, wire  # noqa: E402
from dropnet.experiments import inputs, run_one  # noqa: E402

EPOCH_MS = 1765100000000  # 2025-12-07 UTC: realistic 6-byte varint timestamps
TTL_MS = 24 * 3600 * 1000
VALUE_SIZES = {'MTU23 (20 B)': 20, 'MTU185 (182 B)': 182, 'MTU247 (244 B)': 244, 'MTU517 (512 B)': 512}
# Hand-written synthetic corpus (no real user data); IT/EN short status texts.
CORPUS = [
    'ok',
    'Sto bene.',
    'Arrivo tra 10 minuti',
    'Where are you? Battery at 15%.',
    'Ci vediamo al cancello nord alle 18:00.',
    'Need water and a first aid kit at the school gym, 3 people.',
    'La strada principale e\' chiusa per allagamento, usate il ponte vecchio.',
    'Siamo in 4 al rifugio Monte Alto, tutti bene, nessun ferito. Domani scendiamo a valle.',
    'Power is out across the east side. Shelter open at the library on Via Roma until 22:00; '
    'bring blankets, phone chargers and any medication you need.',
    'Aggiornamento: il punto di raccolta e\' stato spostato dalla piazza del mercato al campo '
    'sportivo comunale. Portate documenti, acqua, torce e coperte. Gli anziani possono chiedere '
    'un passaggio ai volontari con la pettorina gialla vicino alla farmacia.',
    'Ciao! ' + 'Tutto ok qui. ' * 8,
    '🙂🙂 grazie mille, a domani 🙏',
    'x' * 512,
]


def msg(text, i=0):
    ns = uuid.UUID('6ba7b810-9dad-11d1-80b4-00c04fd430c8')
    return wire.WireMessage(uuid.uuid5(ns, f'id{i}'), uuid.uuid5(ns, 'src'), uuid.uuid5(ns, 'dst'),
                            EPOCH_MS + i, EPOCH_MS + i + TTL_MS, text, 1, 8)


def frags(frame, size, version):
    """None: frame exceeds the 1024-byte / 128-fragment transport bound."""
    try:
        return len(wire.fragment(frame, 1, size, version))
    except ValueError:
        return None


def codec_table():
    rows = []
    for i, text in enumerate(CORPUS):
        m = msg(text, i)
        v1 = wire.encode_data_v1(m)
        v2p = wire.encode_data_v2(m, compress=False)
        v2 = wire.encode_data_v2(m)
        row = dict(text_bytes=len(text.encode()), sim_model=core.METADATA_BYTES + len(text.encode()),
                   v1=len(v1), v2_plain=len(v2p), v2=len(v2), deflated=bool(v2[1] & 1))
        for label, size in VALUE_SIZES.items():
            row['frags_v1_' + str(size)] = frags(v1, size, 1)
            row['frags_v2_' + str(size)] = frags(v2, size, 2)
            row['air_v1_' + str(size)] = len(v1) + 12 * row['frags_v1_' + str(size)]
            row['air_v2_' + str(size)] = len(v2) + 5 * row['frags_v2_' + str(size)]
        rows.append(row)
    return rows


def summary_table():
    out = []
    for n in (0, 1, 5, 10, 20, 40, 100, 256):
        ids = [f'{uuid.uuid5(uuid.NAMESPACE_OID, str(i))}' for i in range(n)]
        v1 = compact.encode_summary(7, [compact.fingerprint(i, 7) for i in ids])
        v2 = wire.encode_summary_v2(7, [wire.fingerprint32(i, 7) for i in ids])
        inv = 8 + sum(2 + max(32, len(i.encode())) for i in ids)
        out.append(dict(ids=n, inventory_v02_model=inv, summary_v1=len(v1), summary_v2=len(v2),
                        digest_v2=len(wire.encode_digest_v2(ids, 7)),
                        frags20_v1=frags(v1, 20, 1) if n else 1, frags20_v2=frags(v2, 20, 2)))
    return out


def sim_comparison(seeds=5):
    """SMALL comparison: compact policy, legacy model vs v2-sized frames."""
    def v2_size(self):
        ns = uuid.NAMESPACE_URL
        w = wire.WireMessage(uuid.uuid5(ns, self.id), uuid.uuid5(ns, self.source),
                             uuid.uuid5(ns, self.destination), EPOCH_MS + round(self.created * 1000),
                             EPOCH_MS + round(self.expires * 1000), self.text, self.hops, self.hop_limit)
        return len(wire.encode_data_v2(w))

    def v1_size(self):
        return wire.DATA_V1_HEADER + len(self.text.encode())

    originals = (core.Message.size, core.plan_frames, core.decode_summary, core.fingerprint)
    variants = {
        'legacy_model (96 B metadata, DNCS v1)': {},
        'actual DNDT v1 + DNCS v1': dict(size=v1_size),
        'compact wire v2 (DATA v2 + DNCS v2)': dict(size=v2_size, v2=True),
    }
    results = {}
    try:
        for name, opt in variants.items():
            core.Message.size = property(opt['size']) if 'size' in opt else originals[0]
            if opt.get('v2'):
                core.plan_frames, core.decode_summary = wire.plan_frames_v2, wire.decode_summary_any
                core.fingerprint = wire.fingerprint32
            else:
                core.plan_frames, core.decode_summary, core.fingerprint = originals[1:]
            runs = []
            for count in (40, 100, 240):
                for seed in range(seeds):
                    messages, contacts = inputs(seed, count)
                    contacts = [replace(c, loss=0.25) for c in contacts]
                    for policy in ('epidemic', 'compact'):
                        r = run_one(messages, contacts, policy, 100000 + seed, 65536, 3600)
                        runs.append(dict(policy=policy, contacts=count, seed=seed,
                                         delivered=r['delivered'], total=r['total_attempted_bytes'],
                                         control=r['counters'].get('control_bytes', 0)))
            agg = {}
            for policy in ('epidemic', 'compact'):
                sel = [r for r in runs if r['policy'] == policy]
                agg[policy] = dict(runs=len(sel), delivered=sum(r['delivered'] for r in sel),
                                   total_bytes=sum(r['total'] for r in sel),
                                   control_bytes=sum(r['control'] for r in sel))
                agg[policy]['bytes_per_delivered'] = round(agg[policy]['total_bytes'] / agg[policy]['delivered'], 1)
            results[name] = agg
    finally:
        core.Message.size = originals[0]
        core.plan_frames, core.decode_summary, core.fingerprint = originals[1:]
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sim', action='store_true')
    ap.add_argument('--json')
    a = ap.parse_args()
    out = dict(codec=codec_table(), summaries=summary_table())
    c = out['codec']
    typical = [r for r in c if 9 <= r['text_bytes'] <= 280]
    out['typical_mean'] = {k: round(statistics.mean(r[k] for r in typical), 2)
                           for k in typical[0] if k != 'deflated'}
    if a.sim:
        out['small_sim'] = sim_comparison()
    text = json.dumps(out, indent=1)
    if a.json:
        Path(a.json).write_text(text + '\n', encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
