# Energy model sweep (2026-12-07) — MODEL OUTPUT, NOT MEASUREMENTS

Everything below is output of the offline simulator with an optional energy
model (`simulator/dropnet/energy.py`). Energy parameters are **estimates**
from radio-chip datasheets and published BLE papers, not smartphone
measurements. Phones add OS, CPU wake-up and radio-stack overheads that are not
modelled, so absolute joules are optimistic; use the numbers only to compare
settings with each other.

Reproduce: `cd simulator && python3 scripts/energy_sweep.py`
(writes `energy_sweep.csv` and `table.md` here).

## Setup

- Inputs: existing synthetic generator `experiments.inputs(seed, 240)`; 20 nodes,
  40 messages, 240 encounters of 8 s each in 3600 s; seeds 0-4; loss 0;
  capacity 65536 B; policies direct, epidemic, inventory, compact.
- Discovery: both nodes scan with window `duty x 10 s` every 10 s (random phase)
  and advertise every 0.5 s. A window overlapping the encounter by `L` seconds
  detects the peer with probability `min(1, L/0.5)`. The first detection by
  either side opens the contact; the remaining duration and a proportional byte
  budget are used. Undetected encounters are dropped. Duty 1.0 reproduces the
  baseline contacts exactly (tested).
- Energy per node: scan `duty x P_scan x horizon` + advertising events +
  connection setup per opened contact + TX/RX per attempted byte.

## Parameters (ESTIMATES)

| Parameter | Default | Unit | Derivation (ESTIMATE) | Sources |
|---|---|---|---|---|
| `scan_power_w` | 0.0162 | W | RX 5.4 mA x 3.0 V while scan window open (chip radio only) | nrf52832 |
| `adv_event_j` | 3e-05 | J | 3-channel advertising event: 3 x ~0.4 ms TX at 5.3 mA x 3 V plus ramp/RX-switch overhead, rounded up | nrf52832, swra347, core |
| `connection_setup_j` | 0.001 | J | CONNECT_IND + ~20 connection events for GATT discovery and MTU exchange; order of magnitude | swra347, siekkinen, gomez |
| `tx_j_per_byte` | 3e-07 | J/byte | 8 us/byte at 1M PHY x 16 mW = 0.13 uJ, x~2.3 for protocol overhead | nrf52832, core, siekkinen |
| `rx_j_per_byte` | 3e-07 | J/byte | symmetric to TX | nrf52832, core |

- **nrf52832**: Nordic Semiconductor, nRF52832 Product Specification v1.4 (2017).
- **swra347**: Texas Instruments, "Measuring Bluetooth Low Energy Power Consumption", SWRA347a (2012).
- **siekkinen**: M. Siekkinen et al., "How low energy is Bluetooth Low Energy?", IEEE WCNC Workshops 2012.
- **gomez**: C. Gomez, J. Oller, J. Paradells, "Overview and Evaluation of Bluetooth Low Energy", Sensors 12(9), 2012.
- **core**: Bluetooth Core Specification 5.x, Vol 6 Part B.

Values are the authors' derivations from these documents and were not re-measured.

## Results (mean of 5 seeds; model output)

| duty | policy | detected/encounters | delivery | mean J/node/h | scan J | adv J | conn J | tx+rx J |
|---|---|---|---|---|---|---|---|---|
| 0.01 | direct | 69.8/240 | 0.145 | 0.81 | 0.58 | 0.216 | 0.0070 | 0.00004 |
| 0.01 | epidemic | 69.8/240 | 0.155 | 0.81 | 0.58 | 0.216 | 0.0069 | 0.00069 |
| 0.01 | inventory | 69.8/240 | 0.120 | 0.81 | 0.58 | 0.216 | 0.0069 | 0.00069 |
| 0.01 | compact | 69.8/240 | 0.145 | 0.81 | 0.58 | 0.216 | 0.0069 | 0.00069 |
| 0.05 | direct | 230.2/240 | 0.405 | 3.16 | 2.92 | 0.216 | 0.0230 | 0.00012 |
| 0.05 | epidemic | 230.2/240 | 0.450 | 3.16 | 2.92 | 0.216 | 0.0219 | 0.00316 |
| 0.05 | inventory | 230.2/240 | 0.400 | 3.16 | 2.92 | 0.216 | 0.0220 | 0.00299 |
| 0.05 | compact | 230.2/240 | 0.500 | 3.16 | 2.92 | 0.216 | 0.0220 | 0.00303 |
| 0.1 | direct | 232.4/240 | 0.400 | 6.07 | 5.83 | 0.216 | 0.0232 | 0.00011 |
| 0.1 | epidemic | 232.4/240 | 0.465 | 6.07 | 5.83 | 0.216 | 0.0221 | 0.00344 |
| 0.1 | inventory | 232.4/240 | 0.435 | 6.07 | 5.83 | 0.216 | 0.0221 | 0.00326 |
| 0.1 | compact | 232.4/240 | 0.550 | 6.07 | 5.83 | 0.216 | 0.0222 | 0.00327 |
| 0.25 | direct | 240.0/240 | 0.435 | 14.82 | 14.58 | 0.216 | 0.0240 | 0.00013 |
| 0.25 | epidemic | 240.0/240 | 0.540 | 14.82 | 14.58 | 0.216 | 0.0225 | 0.00420 |
| 0.25 | inventory | 240.0/240 | 0.510 | 14.82 | 14.58 | 0.216 | 0.0225 | 0.00397 |
| 0.25 | compact | 240.0/240 | 0.685 | 14.82 | 14.58 | 0.216 | 0.0225 | 0.00397 |
| 1 | direct | 240.0/240 | 0.440 | 58.56 | 58.32 | 0.216 | 0.0240 | 0.00013 |
| 1 | epidemic | 240.0/240 | 0.610 | 58.56 | 58.32 | 0.216 | 0.0221 | 0.00541 |
| 1 | inventory | 240.0/240 | 0.645 | 58.56 | 58.32 | 0.216 | 0.0223 | 0.00516 |
| 1 | compact | 240.0/240 | 0.830 | 58.56 | 58.32 | 0.216 | 0.0223 | 0.00488 |

## Reading (within this model only)

- Scanning dominates the energy at every duty cycle above 1% by one to four
  orders of magnitude over connection and payload costs. Policy choice barely
  moves energy; duty cycle sets it almost linearly.
- With 8 s encounters and a 10 s scan interval, a 5% duty cycle already detects
  ~96% of encounters, but delivery still falls compared with continuous
  scanning (compact 0.50 vs 0.83) because detection is late and leaves less
  contact time and budget. The curve flattens between 0.25 and 1.0 for direct.
- 1% duty detects only ~29% of encounters and collapses delivery to 12-16%.
- These conclusions depend on the assumed 8 s encounters, 10 s scan interval
  and 0.5 s advertising interval; they must be validated with phone
  measurements before choosing production settings. Only 5 seeds were run, so
  differences of a few percentage points are within noise.
