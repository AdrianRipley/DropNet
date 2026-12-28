# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional, OFF-by-default BLE duty-cycle discovery filter and energy estimate.

Nothing here is imported by the core simulator or the campaign; existing runs,
fixtures and baselines are unaffected. Usage is two independent steps:

1. ``discover_contacts(contacts, config, seed)`` turns encounters into the
   contacts that a duty-cycled scanner would actually detect (possibly later,
   with a proportionally reduced byte budget), or drops them.
2. ``node_energy(trace, nodes, horizon, config)`` charges each node for
   scanning, advertising, connection setup and bytes sent/received, using the
   simulator's trace (``Simulator(..., trace=True)``).

ALL ENERGY PARAMETERS ARE ESTIMATES derived from public radio-chip datasheets
and published BLE measurement papers (see ``PARAMETER_TABLE``); they are NOT
smartphone measurements. Phone radios and OS overheads cost more; use the output
to rank settings relative to each other, not as absolute battery predictions.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
import math
import random

from .core import Contact, finite

SOURCES = {
    'nrf52832': 'Nordic Semiconductor, nRF52832 Product Specification v1.4 (2017), '
                'radio current consumption tables (TX 0 dBm / RX 1 Mbps, DC/DC on).',
    'swra347': 'Texas Instruments, "Measuring Bluetooth Low Energy Power Consumption", '
               'Application Note SWRA347a (2012), advertising/connection event profiles.',
    'siekkinen': 'M. Siekkinen et al., "How low energy is Bluetooth Low Energy? '
                 'Comparative measurements with ZigBee/802.15.4", IEEE WCNC Workshops 2012.',
    'gomez': 'C. Gomez, J. Oller, J. Paradells, "Overview and Evaluation of Bluetooth '
             'Low Energy: An Emerging Low-Power Wireless Technology", Sensors 12(9), 2012.',
    'core': 'Bluetooth Core Specification 5.x, Vol 6 Part B (advertising interval '
            '20 ms-10.24 s, advDelay 0-10 ms, LE 1M PHY = 8 us/byte).',
}

# name: (default, unit, derivation, source keys). ESTIMATES, not phone measurements.
PARAMETER_TABLE = {
    'scan_power_w': (0.0162, 'W',
                     'RX 5.4 mA x 3.0 V while scan window open (chip radio only)',
                     ('nrf52832',)),
    'adv_event_j': (30e-6, 'J',
                    '3-channel advertising event: 3 x ~0.4 ms TX at 5.3 mA x 3 V plus '
                    'ramp/RX-switch overhead, rounded up; same order as profiles in SWRA347a',
                    ('nrf52832', 'swra347', 'core')),
    'connection_setup_j': (1e-3, 'J',
                           'CONNECT_IND + ~20 connection events for GATT discovery and '
                           'MTU exchange, ~15-50 uJ each; order-of-magnitude estimate',
                           ('swra347', 'siekkinen', 'gomez')),
    'tx_j_per_byte': (0.3e-6, 'J/byte',
                      '8 us/byte at 1M PHY x 16 mW TX = 0.13 uJ, x~2.3 for headers, '
                      'empty PDUs, ACK turnaround',
                      ('nrf52832', 'core', 'siekkinen')),
    'rx_j_per_byte': (0.3e-6, 'J/byte',
                      'symmetric to TX (RX 5.4 mA vs TX 5.3 mA at 0 dBm)',
                      ('nrf52832', 'core')),
}


@dataclass(frozen=True)
class EnergyConfig:
    """Duty cycle = scan_window / scan_interval. duty_cycle=1.0 means continuous
    scanning, which detects every encounter at its start (baseline behaviour)."""
    duty_cycle: float = 1.0
    scan_interval_s: float = 10.0
    adv_interval_s: float = 0.5
    scan_power_w: float = PARAMETER_TABLE['scan_power_w'][0]
    adv_event_j: float = PARAMETER_TABLE['adv_event_j'][0]
    connection_setup_j: float = PARAMETER_TABLE['connection_setup_j'][0]
    tx_j_per_byte: float = PARAMETER_TABLE['tx_j_per_byte'][0]
    rx_j_per_byte: float = PARAMETER_TABLE['rx_j_per_byte'][0]

    def __post_init__(self):
        values = [getattr(self, f) for f in self.__dataclass_fields__]
        if (not all(finite(v) for v in values) or not 0 < self.duty_cycle <= 1
                or self.scan_interval_s <= 0 or self.adv_interval_s <= 0 or self.scan_window_s <= 0
                or any(v < 0 for v in values)):
            raise ValueError('invalid energy config')

    @property
    def scan_window_s(self):
        return self.duty_cycle * self.scan_interval_s


def first_detection(start, end, config, rng):
    """Earliest time one scanner detects the peer's advertising, or None.

    Scan windows of length W repeat every T with uniform random phase. A window
    overlapping the encounter by length L catches an advertisement with
    probability min(1, L / adv_interval) (adv events are periodic; jitter
    ignored); detection is placed at the window's overlap start plus a uniform
    fraction of the useful overlap.
    """
    if not finite(start) or not finite(end) or not 0 <= start <= end:
        raise ValueError('invalid discovery window')
    if config.duty_cycle >= 1:
        return start
    T, W, A = config.scan_interval_s, config.scan_window_s, config.adv_interval_s
    if end + T == end or not math.isfinite(end / T):
        raise ValueError('scan period is too small for this clock')
    phase = rng.uniform(0, T)
    k = math.floor((start - phase) / T)
    while True:
        w0 = phase + k * T
        if w0 >= end:
            return None
        lo, hi = max(w0, start), min(w0 + W, end)
        if hi > lo:
            overlap = hi - lo
            if rng.random() < min(1.0, overlap / A):
                return lo + rng.uniform(0, min(overlap, A))
        k += 1


def discover_contacts(contacts, config, seed):
    """Return (detected contacts sorted by start, stats). Both nodes scan and
    advertise symmetrically; the first detection by either side opens the link.
    The byte budget scales with the remaining duration. Deterministic in seed."""
    rng = random.Random(seed)
    detected, missed, lost_seconds = [], 0, 0.0
    for c in contacts:
        end = c.start + c.duration
        times = [first_detection(c.start, end, config, rng) for _ in (c.a, c.b)]
        times = [t for t in times if t is not None]
        if not times:
            missed += 1
            lost_seconds += c.duration
            continue
        t = min(times)
        if t == c.start:
            detected.append(c)
            continue
        remaining = end - t
        lost_seconds += t - c.start
        budget = int(c.budget * remaining / c.duration) if c.duration else c.budget
        detected.append(replace(c, start=t, duration=remaining, budget=budget))
    detected.sort(key=lambda c: c.start)
    return detected, dict(encounters=len(contacts), detected=len(detected),
                          missed=missed, lost_contact_seconds=lost_seconds)


def node_energy(trace, nodes, horizon, config):
    """Per-node estimated energy in joules from a Simulator trace.

    Scanning and advertising are charged for the whole horizon; connection
    setup for every contact the simulator actually opened (busy-declined
    contacts are not logged and not charged); attempted bytes (data and control,
    including later-lost ones) charge sender TX and receiver RX.
    """
    if trace is None:
        raise ValueError('run the Simulator with trace=True')
    if not finite(horizon) or horizon < 0:
        raise ValueError('invalid energy horizon')
    out = {n: defaultdict(float) for n in nodes}
    for n in out:
        out[n]['scan_j'] = config.duty_cycle * config.scan_power_w * horizon
        out[n]['adv_j'] = (horizon / config.adv_interval_s) * config.adv_event_j
        out[n]['connection_j'] = 0.0
        out[n]['tx_j'] = 0.0
        out[n]['rx_j'] = 0.0
    for event in trace:
        if event['event'] == 'contact':
            for n in (event['a'], event['b']):
                out[n]['connection_j'] += config.connection_setup_j
        elif event['event'] in ('attempt', 'control_attempt'):
            out[event['sender']]['tx_j'] += event['bytes'] * config.tx_j_per_byte
            out[event['receiver']]['rx_j'] += event['bytes'] * config.rx_j_per_byte
    result = {}
    for n, parts in out.items():
        parts = dict(parts)
        parts['total_j'] = sum(parts.values())
        result[n] = parts
    return result


def parameter_table_markdown():
    lines = ['| Parameter | Default | Unit | Derivation (ESTIMATE) | Sources |',
             '|---|---|---|---|---|']
    for name, (value, unit, how, refs) in PARAMETER_TABLE.items():
        lines.append(f'| `{name}` | {value:g} | {unit} | {how} | {", ".join(refs)} |')
    lines.append('')
    for key, text in SOURCES.items():
        lines.append(f'- **{key}**: {text}')
    return '\n'.join(lines)
