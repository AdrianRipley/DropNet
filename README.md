# DropNet

**Experimental store-carry-forward text communication between participating devices.**

DropNet is initiated by Adrian Ripley. A participating node keeps a message when
its recipient is unreachable and forwards it during a later encounter. Delivery
requires a suitable sequence of contacts; disconnected communities still need a path.

Original DropNet code, tests and documentation are **GPL-3.0-or-later**.
See [COPYING.md](COPYING.md), [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).

## Reproducible demo

The Python demo needs Python 3.11 or newer and its standard library only.
No AI account, API key, Internet service or package installation is needed to run it.

```sh
git clone https://github.com/AdrianRipley/DropNet.git
cd DropNet/simulator
python3 -m unittest discover -s tests -v
python3 scripts/run_local_demo.py
python3 scripts/run_experiments.py --output scripts/outputs/my-run
python3 scripts/validate_campaign.py scripts/outputs/my-run
```

Optional: the wire v3 sealed-message reference (`simulator/dropnet/sealed.py`) and its
Kotlin interop tests in `tests/test_sealed.py` need the `cryptography` package (>= 46, with
HPKE; tested with 51.0.1), e.g. `python3 -m pip install cryptography`. Without it those tests
are skipped; the simulator, campaign and the pure-Python key check do not need it.

Use a new output directory for each run. The local demo uses UDP sockets bound to
127.0.0.1, independent processes and SQLite databases. It verifies delivery via a
restarted relay, duplicate suppression and fallback after lost inventory summaries.
The full campaign runs 2,160 experiments and compares every historical baseline
field using the committed synthetic fixtures. Old outputs are never overwritten.
See [simulator documentation](simulator/README.md) for assumptions and interpretation.

## Android development demo

The Android source is in [android/](android/) with a shared Kotlin core, compact
summary conformance tests, bounded fragmentation and an experimental foreground
BLE transport. Build and device-test instructions are in [docs/ANDROID.md](docs/ANDROID.md).
The app is for synthetic text only. Radio interoperability and background operation
require physical-device testing; an APK build is not evidence of those properties.

```sh
cd android
# Set JAVA_HOME to a JDK 17 installation and ANDROID_HOME to your Android SDK.
sh gradlew :core:test :app:assembleDebug
# Full local check used for the sealed v3 branch (JVM tests, both APKs, instrumentation APK):
sh gradlew --no-daemon :core:test :app:assembleDebug :app:assembleRelease :app:assembleDebugAndroidTest
```

First builds download pinned dependencies from official repositories. The Python
demo remains runnable offline. The simulator's assumed DATA sizes are distinct
from the Android binary format: see [protocol specification](docs/PROTOCOL.md).

## Validation and limits

The public Python package was checked with 66 tests, a complete 2,160-run campaign,
12 independently accounted traces and exact regression against 1,620 previous runs.
In one synthetic case (20 nodes, 40 messages, 240 encounters, 64 KiB/node, no loss),
compact summaries delivered 83.67% compared with 64.67% for full inventories and
58.33% for epidemic forwarding. These values are **not measured Bluetooth performance**.
The compact policy does not dominate every condition; the reports include failures
and total control/data traffic.

The Android APK and its instrumentation APK compile locally; all 19 Kotlin core
tests pass (v0.5.0-demo; the unreleased wire v3 work has 89 JVM core tests). The automated Android workflow separately checks native SQLite
persistence on an emulator. Consult the workflow result for that run; emulator
success does not validate Bluetooth radio behavior.

Reproducibility here means checked source, explicit build instructions and
repeatable simulation results. Debug APK signatures and build timestamps may
differ between machines; byte-identical APK reproduction is not claimed.

This is an early research and development release. The released v0.5.0-demo has no
end-to-end encryption. Unreleased work after v0.5.0-demo adds experimental identities and
sealed (end-to-end encrypted) messages, wire v3: see [docs/SECURITY_DESIGN.md](docs/SECURITY_DESIGN.md).
That cryptography is **unaudited and not verified on phones**; the app version is unchanged
(0.5.0-demo). It provides no anonymity guarantee, radio-range measurement or energy measurement.
It is not ready for sensitive messages or emergency use. Retained deduplication
state is bounded; do not infer unlimited exactly-once delivery.

## Participate

**Testers wanted:** use the [demo release](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo)
and [testing guide](TESTING.md) for the three-phone relay experiment or independent
Python reproduction. Failed attempts and unclear instructions are useful reports too.

Read the [manifesto](MANIFESTO.md), [roadmap](ROADMAP.md),
[contribution guide](CONTRIBUTING.md) and [governance proposal](GOVERNANCE.md).
Use issues for reproducible problems and Discussions for project ideas.
See [SECURITY.md](SECURITY.md) for responsible reporting.

GitHub hosts development; it is not a proposed requirement for participating
devices to communicate. Source and experiments can be mirrored elsewhere.
