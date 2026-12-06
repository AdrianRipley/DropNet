<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet Developer Guide

Complete guide for environment setup, debugging, simulator internals, adding policies, and running campaigns at scale.

---

## Table of Contents

1. [Environment Setup](#environment-setup)
   - [Linux (Ubuntu/Debian)](#linux-ubuntudebian)
   - [macOS](#macos)
   - [Windows (WSL2)](#windows-wsl2)
   - [Android Development](#android-development)
2. [Debugging Android BLE](#debugging-android-ble)
   - [adb logcat Filters](#adb-logcat-filters)
   - [PCAP Capture](#pcap-capture)
   - [Bluetooth HCI Snoop](#bluetooth-hci-snoop)
3. [Simulator Internals](#simulator-internals)
   - [Event Queue](#event-queue)
   - [RNG and Loss Model](#rng-and-loss-model)
   - [SQLite Schema](#sqlite-schema)
4. [Adding New Policies](#adding-new-policies-step-by-step)
5. [Running Campaigns at Scale](#running-campaigns-at-scale)
   - [Full Campaign](#full-campaign)
   - [Replay Single Condition](#replay-single-condition)
   - [Validation](#validation)
   - [Output Structure](#output-structure)

---

## Environment Setup

### Linux (Ubuntu/Debian)

```bash
# System dependencies
sudo apt update && sudo apt install -y \
    python3.11 python3.11-venv \
    openjdk-17-jdk \
    git curl unzip

# Android SDK (command line tools)
mkdir -p ~/Android/Sdk/cmdline-tools
cd ~/Android/Sdk/cmdline-tools
wget https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
unzip commandlinetools-linux-11076708_latest.zip
mv cmdline-tools latest

export ANDROID_HOME=~/Android/Sdk
export PATH=$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools

yes | sdkmanager --licenses
sdkmanager "platforms;android-36" "build-tools;36.1.0" "platform-tools" "emulator"

# Verify
cd /home/pietro/Documenti/ChatGPT/DropNet/publication/DropNet
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME=~/Android/Sdk

# Python simulator (no deps needed)
cd simulator
python3 -m unittest discover -s tests -v

# Android build
cd ../android
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest
```

### macOS

```bash
# Homebrew
brew install python@3.11 openjdk@17 git

# Android SDK
brew install --cask android-commandlinetools
# Or download from developer.android.com

export ANDROID_HOME=$HOME/Library/Android/sdk
export PATH=$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools

# Java
export JAVA_HOME=$(/usr/libexec/java_home -v 17)

# Python
cd simulator
python3 -m unittest discover -s tests -v

# Android
cd ../android
sh gradlew :core:test :app:assembleDebug
```

### Windows (WSL2)

```bash
# In WSL2 Ubuntu
sudo apt update && sudo apt install -y \
    python3.11 python3.11-venv \
    openjdk-17-jdk \
    git curl unzip

# Android SDK in WSL (or use Windows SDK with adb from WSL)
mkdir -p ~/Android/Sdk/cmdline-tools
cd ~/Android/Sdk/cmdline-tools
wget https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
unzip commandlinetools-linux-11076708_latest.zip
mv cmdline-tools latest

export ANDROID_HOME=~/Android/Sdk
export PATH=$PATH:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools

yes | sdkmanager --licenses
sdkmanager "platforms;android-36" "build-tools;36.1.0" "platform-tools"

# Use Windows adb from WSL if needed
# export PATH=$PATH:/mnt/c/Users/<user>/AppData/Local/Android/Sdk/platform-tools

cd /mnt/c/.../DropNet  # Adjust path
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64

# Python
cd simulator
python3 -m unittest discover -s tests -v

# Android
cd ../android
sh gradlew :core:test :app:assembleDebug
```

### Android Development

**Requirements**
- JDK 17 (exact)
- Android SDK Platform `android-36` (API 36)
- Build Tools `36.1.0`
- Gradle 9.4.1 (via wrapper)

**Build Commands**
```bash
cd android

# Core tests (JVM, no device)
sh gradlew :core:test

# Debug APK
sh gradlew :app:assembleDebug

# Instrumentation APK (for emulator/device tests)
sh gradlew :app:assembleDebugAndroidTest

# All together
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest
```

**Install & Test on Device/Emulator**
```bash
# Install APKs
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk

# Run instrumentation test (native persistence, codec, restart)
adb shell am instrument -w -r \
    org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation

# Expected output includes: dropnet_status=passed
```

---

## Debugging Android BLE

### adb logcat Filters

```bash
# DropNet app logs (tag: DropNet)
adb logcat -s DropNet:* *:S

# Bluetooth stack
adb logcat -s BluetoothAdapter:V BluetoothManager:V BluetoothGatt:V BluetoothGattServer:V *:S

# GATT operations
adb logcat -s BluetoothGatt:V *:S | grep -E "(writeCharacteristic|onCharacteristicWrite|onCharacteristicChanged|notifyCharacteristicChanged)"

# Advertising/Scanning
adb logcat -s BluetoothLeAdvertiser:V BluetoothLeScanner:V *:S

# All BLE related (verbose)
adb logcat -V time -s Bluetooth*:V *:S 2>&1 | tee ble.log
```

**Key Log Tags in BleTransport.kt**
- `BleTransport` — App-level events (HELLO, SUMMARY, DATA, ACK, contact start/end)
- `BluetoothGatt` — GATT callbacks
- `BluetoothGattServer` — Server callbacks

### PCAP Capture

**Android 11+ (Developer Options)**
1. Settings → Developer Options → Enable "Bluetooth HCI snoop log"
2. Reproduce test
3. Disable snoop log
4. File at `/data/misc/bluetooth/logs/btsnoop_hci.log`
5. Pull: `adb pull /data/misc/bluetooth/logs/btsnoop_hci.log`
6. Open in Wireshark

**Root Required (Android 10 and earlier)**
```bash
# Requires root
adb root
adb shell setprop persist.bluetooth.btsnooplogmode full
# Reboot or restart bluetooth
adb shell stop && adb shell start
# Reproduce
adb pull /sdcard/btsnoop_hci.log
```

**Wireshark Analysis**
- Filter: `btatt` for ATT/GATT
- Filter: `btl2cap` for L2CAP
- Look for: Handle 0x0011 (RX write), Handle 0x0014 (TX notify), Handle 0x0015 (CCC)
- DropNet service UUID: `73ead001-d151-4c5e-a2d8-a4bfe374a300`

### Bluetooth HCI Snoop (Alternative)

```bash
# Enable via settings (Android 11+)
# Settings → Developer Options → Bluetooth HCI snoop log

# Or via adb (requires root on older Android)
adb shell settings put global bluetooth_hci_snoop_log 1
adb shell setprop persist.bluetooth.btsnooplogmode full

# After test
adb shell settings put global bluetooth_hci_snoop_log 0
adb pull /data/misc/bluetooth/logs/btsnoop_hci.log
```

---

## Simulator Internals

### Event Queue

The simulator uses a priority queue (`heapq`) for discrete event simulation.

**Event Types** (priority order):
1. `generate` — Message creation (priority 1)
2. `contact` — Contact start (priority 2)
3. `control_complete` — Inventory/compact frame completion (priority 0)
4. `complete` — DATA transfer completion (priority 0)

**Event Structure**
```python
# heap entry: (time, priority, serial, kind, data)
# serial breaks ties for stable ordering
```

**Event Loop** (`Simulator.run`)
```python
while events and events[0][0] <= horizon:
    now, _, _, kind, data = heappop(events)
    self.now = now
    
    if kind == 'generate':
        # Store.accept() at source
    elif kind == 'contact':
        # Start contact FSM
    elif kind == 'control_complete':
        # Handle inventory/compact frame result
    elif kind == 'complete':
        # Handle DATA transfer result
```

**Scheduling Rules**
- Equal times: completions → generations → contact starts
- Within class: stable input order (serial)
- Contact candidates: A→B then B→A, each sorted by `created, id`
- New messages during contact: not added to current contact's offers

### RNG and Loss Model

**Two Independent RNGs**
```python
# Simulator RNG (contact scheduling, policy decisions)
self.rng = random.Random(loss_seed)

# Loss RNG (per-attempt Bernoulli draws)
# Uses SAME seed offset: 100000 + exogenous_seed
# Different policies consume DIFFERENT numbers of draws
```

**Loss Draw Order**
1. Control frames (inventory/compact) — per frame
2. DATA transfers — per attempted message
3. Draw happens at ATTEMPT initiation (not completion)

**Key Property**: Sharing `loss_seed` does NOT produce identical per-contact outcomes across policies — policies attempt different numbers of transfers.

```python
# In Simulator.start_contact / advance:
lost = self.rng.random() < contact.loss
# Consumes ONE draw per frame/transfer attempt
```

### SQLite Schema

**Simulator Store** (`dropnet/core.py`)

```sql
-- Immutable config (validated on reopen)
CREATE TABLE config(
    node TEXT,
    capacity INTEGER,
    dedup_capacity INTEGER
);

-- Relay queue: payload + assumed 96-byte metadata
CREATE TABLE queue(
    id TEXT PRIMARY KEY,
    source TEXT,
    destination TEXT,
    created REAL,
    expires REAL,
    text TEXT,
    hops INTEGER,
    hop_limit INTEGER,
    size INTEGER  -- payload + METADATA_BYTES
);

-- Dedup cache with ordinal for oldest-admitted eviction
CREATE TABLE seen(
    id TEXT PRIMARY KEY,
    expires REAL,
    ordinal INTEGER  -- monotonically increasing
);

-- Append-only delivery audit (outside quota)
CREATE TABLE deliveries(
    id TEXT,
    time REAL,
    created REAL
);

-- Persistent state
CREATE TABLE state(
    key TEXT PRIMARY KEY,
    value INTEGER
);
-- Keys: 'peak' (max queue bytes), 'ordinal' (next seen ordinal)
```

**Android NodeStore** (`NodeStore.kt`)

```sql
-- Relay queue: actual encoded DATA bytes (74 + text)
CREATE TABLE queue(
    id TEXT PRIMARY KEY,
    created INTEGER,
    expires INTEGER,
    body BLOB,      -- DataCodec.encode(message)
    size INTEGER    -- body.size
);

-- Dedup cache (expiry + count bound)
CREATE TABLE seen(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    expires INTEGER
);

-- Delivered messages (latest 100)
CREATE TABLE inbox(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT,
    received INTEGER,
    body BLOB
);

-- Node identity persistence
CREATE TABLE identity(
    id TEXT NOT NULL
);
```

**Key Differences**
| Aspect | Simulator | Android |
|--------|-----------|---------|
| Time | Float seconds | UTC milliseconds (Long) |
| IDs | Strings | UUIDs |
| Queue size | Payload + 96B metadata | Actual DATA bytes (74 + text) |
| Dedup eviction | Oldest admitted (ordinal) | Oldest admitted (seq) |
| Inbox | No (audit only) | Yes (latest 100) |
| Delivery audit | `deliveries` table | Not separate (inbox + queue) |

---

## Adding New Policies (Step-by-Step)

### 1. Simulator Policy (Python)

**File**: `simulator/dropnet/core.py`

**Step 1**: Add policy name to validation
```python
def __init__(self, stores, policy='epidemic', loss_seed=0, trace=False):
    if policy not in ('epidemic', 'direct', 'inventory', 'compact', 
                      'prophet', 'spray_and_wait', 'bubble_rap', 'my_policy'):
        raise ValueError('unknown policy')
```

**Step 2**: Add candidate selection in `start_contact`
```python
def start_contact(self, contact, horizon):
    # ...
    for sender, receiver in ((contact.a, contact.b), (contact.b, contact.a)):
        for message in self.stores[sender].messages(self.now):
            if self.policy in ('epidemic', 'inventory', 'compact', 
                               'prophet', 'spray_and_wait', 'bubble_rap', 'my_policy') \
               or message.destination == receiver:
                candidates.append((sender, receiver, message))
```

**Step 3**: Implement control exchange (if needed)
```python
elif self.policy == 'my_policy':
    self.start_my_policy_control(state)

def start_my_policy_control(self, state):
    # Initialize control state
    state['my_policy'] = True
    # Plan frames, push first control_complete event
    self.advance_my_policy_control(state)

def advance_my_policy_control(self, state):
    # Send next frame or transition to DATA phase
    pass
```

**Step 4**: Add counters
```python
# In control_complete handler:
self.counters['my_policy_control_attempts'] += 1
# ...
```

**Step 5**: Add test
```python
# simulator/tests/test_core.py
class MyPolicyTests(unittest.TestCase):
    def test_my_policy_basic(self):
        sim = Simulator(self.nodes(), policy='my_policy')
        # ...
```

### 2. Android Policy (if applicable)

**File**: `android/app/src/main/java/org/dropnet/demo/BleTransport.kt`

Add policy logic in `Link.handle()` or contact FSM. Currently Android only implements compact summaries (no policy enum).

### 3. Campaign Integration

**File**: `simulator/scripts/run_experiments.py`

```python
config = dict(
    # ...
    policies=['epidemic', 'direct', 'inventory', 'compact', 
              'prophet', 'spray_and_wait', 'bubble_rap', 'my_policy'],
    # ...
)
```

### 4. Validation

```bash
# Run unit tests
cd simulator
python3 -m unittest tests.test_core -v

# Run campaign (subset first)
python3 scripts/run_experiments.py --output scripts/outputs/test-my-policy \
    --policies my_policy --seeds 3 --contacts 40

# Validate
python3 scripts/validate_campaign.py scripts/outputs/test-my-policy
```

---

## Running Campaigns at Scale

### Full Campaign

```bash
cd simulator

# 2160 runs: 30 seeds × 3 contact densities × 3 loss levels × 2 capacities × 4 policies
# Takes ~10-30 minutes depending on hardware
python3 scripts/run_experiments.py --output scripts/outputs/CAMPAIGN-$(date -u +%Y%m%dT%H%M%S)

# Or with explicit directory
python3 scripts/run_experiments.py --output scripts/outputs/my-full-campaign
```

**Parameters** (in `run_experiments.py`):
```python
config = dict(
    seeds=30,
    contact_counts=[40, 100, 240],
    losses=[0.0, 0.25, 0.75],
    capacities=[2048, 65536],
    policies=['epidemic', 'direct', 'inventory', 'compact'],
    nodes=20,
    messages=40,
    horizon=3600,
    ttl=1800,
    rate=128,
    duration=8,
    budget=1024,
    hop_limit=8,
    dedup_capacity=256,
)
```

### Replay Single Condition

```bash
# Replay one saved input with explicit parameters
python3 scripts/run_experiments.py \
    --replay scripts/outputs/CAMPAIGN-20261205/inputs/contacts100_seed0.json \
    --policy compact \
    --loss 0.25 \
    --capacity 65536

# Prints metrics without modifying saved inputs
```

### Validation

```bash
# Independent validator (checks all runs, baselines, inputs)
python3 scripts/validate_campaign.py scripts/outputs/CAMPAIGN-20261205

# Outputs: validation.json, unittest.txt, 12 accounting traces
# Exit code 0 = PASSED
```

**Validator Checks**
- All 2160 current runs complete
- All 1620 v0.2 runs byte-identical
- All 1080 v0.1 runs byte-identical
- 90 exact synthetic input files match
- SHA256 manifest matches source

### Output Structure

```
scripts/outputs/CAMPAIGN-20261205/
├── completion.json           # Written only on full success
├── config.json               # Full config, assumptions, environment
├── manifest.json             # SHA256 of all source files
├── runs.json                 # 2160 individual run metrics + counters
├── runs.csv                  # Flattened CSV for analysis
├── summary.json              # Aggregate stats (mean, SD, CI95, extrema)
├── paired.json               # Within-seed paired comparisons
├── baseline_comparison.json  # vs v0.1 fixtures
├── previous_version_comparison.json  # vs v0.2 fixtures
├── validation.json           # Validator result
├── unittest.txt              # Unit test output
├── report.html               # Self-contained Italian report + SVG plots
├── inputs/
│   ├── contacts40_seed0.json
│   ├── contacts40_seed1.json
│   ... (90 files)
├── demo/
│   ├── trace.json            # Restart demo trace
│   ├── result.json           # Expected latency
│   ├── A.sqlite, B.sqlite, C.sqlite
└── traces/                   # 12 accounting traces (validator)
```

### Key Output Files

| File | Purpose |
|------|---------|
| `runs.json` | Every run: counters, delivery_fraction, latency, bytes |
| `runs.csv` | Flattened for pandas/R/Excel |
| `summary.json` | Per-condition aggregates with 95% CI |
| `paired.json` | Epidemic−direct, inventory−epidemic, compact−{epidemic,inventory} |
| `report.html` | Human-readable report with plots |
| `config.json` | Reproducibility: command, Python, SQLite, platform, assumptions |
| `manifest.json` | Source integrity: SHA256 of all source files |

### Analyzing Results

```python
import json
import pandas as pd

# Load summary
with open('summary.json') as f:
    summary = json.load(f)

# Load runs as DataFrame
df = pd.read_json('runs.json')

# Example: delivery fraction by policy and loss
pivot = df.pivot_table(
    values='delivery_fraction',
    index=['policy', 'contacts'],
    columns='loss',
    aggfunc='mean'
)
print(pivot)

# Example: bytes per delivered (pooled)
df_delivered = df[df['delivered'] > 0]
pooled = df.groupby(['policy', 'contacts', 'loss']).apply(
    lambda g: g['attempted_bytes'].sum() / g['delivered'].sum()
)
print(pooled)
```

### Scaling Tips

1. **Parallel Seeds** — Seeds are independent; can run in parallel
2. **Memory** — Each run creates temporary SQLite files; temp dir cleaned after
3. **Disk** — Full campaign outputs ~50-100 MB
4. **Time** — ~10-30 min on modern CPU; validator adds ~2-5 min
5. **CI** — GitHub Actions runs campaign on every push (see `.github/workflows/`)

---

## Troubleshooting

### Common Issues

| Issue | Solution |
|-------|----------|
| `gradlew` fails with JDK version | Ensure `JAVA_HOME` points to JDK 17 exactly |
| `sdkmanager` license error | Run `yes | sdkmanager --licenses` |
| Simulator `ImportError` | Run from `simulator/` directory; Python 3.11+ |
| Campaign validation fails | Check `validation.json` for mismatches; ensure clean source |
| Android test `dropnet_status=failed` | Check `adb logcat` for assertion failure details |
| BLE not connecting | Verify location permission (Android < 12), Bluetooth enabled |

### Debug Commands

```bash
# Simulator verbose trace
cd simulator
python3 -c "
from dropnet import Simulator, Store, Message, Contact
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    stores = {n: Store(f'{tmp}/{n}.sqlite', n) for n in 'ABC'}
    sim = Simulator(stores, trace=True)
    sim.run([Message('m1','A','C',0,100,'test')], [Contact(1,'A','B',5,128,1024)], horizon=10)
    for e in sim.trace:
        print(e)
"

# Android logcat during test
adb logcat -s DropNet:* BluetoothGatt:* BluetoothGattServer:* *:S

# Check APK size
ls -lh android/app/build/outputs/apk/debug/app-debug.apk
```

---

## References

- [API_REFERENCE.md](API_REFERENCE.md) — Complete API docs
- [ARCHITECTURE_DIAGRAMS.md](ARCHITECTURE_DIAGRAMS.md) — Mermaid diagrams
- [PROTOCOL.md](PROTOCOL.md) — Wire formats, clocks, ACK
- [SPEC.md](../simulator/SPEC.md) — Simulator assumptions
- [THREAT_MODEL.md](THREAT_MODEL.md) — Security gaps
- [simulator/README.md](../simulator/README.md) — Simulator workflow
- [docs/ANDROID.md](ANDROID.md) — Android build/test
- [TESTING.md](../TESTING.md) — Three-phone test plan