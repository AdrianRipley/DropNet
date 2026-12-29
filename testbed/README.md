# Virtual BLE encounters

Run the Android debug app against [Bumble over Android netsim](https://google.github.io/bumble/platforms/android.html)
on one headless AOSP API 35 emulator. Choose a quick transport probe or a
three-node relay with both Android roles, encrypted messages and delivery
receipts. This is virtual BLE. Physical radios, range, energy, real packet
loss, long-running background operation and the verification UI remain untested.

## Run from the repository root

For the in-process tests alone, install `testbed/requirements.txt` in a Python environment
and run `python -m unittest discover -s testbed`. Two virtual Bumble controllers exchange
frames in both directions at MTU 23, 185 and 517. This check needs no Android SDK.

Use Linux x86_64 with working KVM, Bash, GNU timeout, Python 3.11+ with venv,
JDK 17 and a build SDK in ANDROID_HOME. The SDK needs cmdline-tools/latest,
platform-tools, the Android build components in the Android workflow and the
applicable licenses already accepted. Reserve about 4 GiB available RAM and
several GiB of disk. Run on a disposable worker with ports 5047, 5576 and
5577 free. Serialize emulator and build jobs on shared machines.

```sh
testbed/prepare.sh
(cd android && sh gradlew --no-daemon :app:assembleDebug :app:assembleDebugAndroidTest)
(source testbed/env.sh && python -m unittest discover -s testbed -v)
testbed/run.sh
```

Preparation copies SDK tools and existing licenses into the private SDK,
installs the emulator and AOSP API 35 x86_64 image, creates the DropNet AVD
and installs pinned packages. It does not answer license prompts. Set BENCH
to an absolute private cache directory before preparation to override
`$HOME/.cache/dropnet-banco`. Keep that setting for subsequent commands.
After preparation rebuild both APKs when changing the app or instrumentation.
Run just one Android role with `testbed/run.sh --role central` or
`testbed/run.sh --role peripheral`. Add `--mtu 23` or `--mtu 517` for one MTU.
Use `--scenario echo` or `--scenario close` to select one scenario.
For Android as caller, two additional probes use MTU 517 by default.

- `testbed/run.sh --scenario silent` advertises the service and ignores ATT
  requests until Android disconnects. The same peer then answers normally.
  The probe requires at least one ignored request, a disconnect and a new
  connection with a complete four-frame echo in each direction.
- `testbed/run.sh --scenario reverse` starts discovering Android services as
  soon as Android connects. The discovery and the subscription must both
  complete on that connection, followed by the same echo. Starting discovery
  at connection time does not guarantee simultaneous requests on the air.

`testbed/run.sh ci` runs the smoke and central relay cases and both extra
probes on one emulator boot. Each relay process has a 340 s limit and each
extra probe a 75 s process limit. These scenarios use the same disposable
emulator guard as the default probe. They cannot establish how BlueZ handles
the same calls. See below for the separate relay command.

The runner starts a private adb server and a 2048 MiB, two-core emulator,
enables Bluetooth, installs both APKs with runtime grants and runs the probe.
Boot and installation have a 175 s outer limit. Each transport probe encounter
has a 65 s limit, with a 405 s process timeout for all six. Require exit status zero and
all six PASS lines for a full run. Failures print the available test log.
Use `testbed/stop.sh` after an interrupted run. For interactive diagnosis:

```sh
testbed/start.sh
(source testbed/env.sh && python -u testbed/probe.py --role peripheral)
testbed/stop.sh
```

For the separate platform checks on this disposable AVD, run the following
between start.sh and stop.sh. This test toggles Bluetooth, replaces the test
identity and erases the app data. Require `dropnet_status=passed`.

```sh
(source testbed/env.sh && adb shell am instrument -w -r -e only platform -e disposable true \
  org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation)
```

Only target the dedicated AVD. The probe clears its logcat for each encounter.
Keep emulator.log private as emulator diagnostics can include local paths
and adb configuration. The example workflow for the transport probe remains inactive.

## Three-node relay

**Use only the disposable DropNet AVD. Each scenario erases the app's data
and replaces its identity.** After the same preparation and build, run one
of the following commands at the repository root.

```sh
testbed/run.sh relay             # central, peripheral, load on one boot
testbed/run.sh relay smoke       # short two-way run for CI
testbed/run.sh relay central     # Android central, MTU 517
testbed/run.sh relay peripheral  # Android peripheral, MTU 23, cut and resume
testbed/run.sh relay load        # Android peripheral, MTU 517, seven links
```

Require exit status zero and a `PASS relay` line per requested scenario.
The Python process has a 540 s outer limit. The full test includes real scan
and reconnection delays plus a deliberately slow 90 s encounter. The smoke
case uses Android as peripheral at MTU 517, without a cut or a load test.
`.github/workflows/bluetooth.yml` runs the smoke case and Python tests on
Ubuntu 24.04 with KVM, manually and for changes to the bench, Android or node.

* **A** runs `RelayCheck.kt` in the debug instrumentation. It uses
  `ParticipationService`, `Participation`, `BleTransport`, the production Kotlin
  `Node`, SQLite and Android Keystore. Only the node clock can be advanced.
  **B** is a Python `Node(carrier=True)` with no identity. **C** is a Python
  node with its own keys. Python stores are temporary. Each scenario keeps
  the same nodes between links. A fresh Bumble device with the same address
  connects for each A–B link. B and C exchange complete session frames in
  the same process, only with the A–B link down.
* A and C exchange public contact codes through the test harness and add
  each other as verified in person. A sends two distinct texts. B takes
  both to C, which must see exactly one copy of each. C's node clock advances
  one hour to release both receipts. B carries them back to A. Then C sends
  two texts in reverse and A's node clock advances for its receipts. The
  harness checks both 501- and 1013-byte envelopes in each direction,
  delivered states, the actual Android chat rows and the absence of remaining
  envelopes on all three nodes. Receipts themselves remain on board.
* At MTU 23 Bumble disconnects after writing half the fragments of the
  second DATA from B to A. A must have just one incoming message. The next
  encounter must transfer exactly the interrupted envelope.
* For load, A and B import 500 synthetic 1013-byte envelopes each, with
  200 common and 300 unique to each. Four links exchange 64 each way.
  The fifth must advertise zero room after 256 attempts per neighbour.
  Advance the node clocks past the ten-minute window. On link six, delay
  each DATA from B by 2.5 seconds, keeping the session active until the
  90 s BLE deadline. Link seven must finish the transfer. Compare both
  exported inventories byte for byte with the original 800 envelopes.
* The `ble` line comes from the Android event report. After `|`, time is
  measured at B from session start to disconnect, excluding discovery and
  setup. Values and bytes sum protocol fragments in both directions including
  fragment headers, excluding ATT overhead. Any one-byte peripheral close
  marker is reported separately. DATA counts are complete frames sent by
  A and B respectively. B–C byte counts refer to whole protocol frames.

## What the transport probe checks

* In a disposable debug install the probe writes a one-shot request to the
  private app cache with adb run-as. The platform instrumentation consumes
  it and runs the foreground service, Participation and production BLE code
  with a synthetic NodeApi. No user messages or identities are exchanged.
* The Android peripheral advertises the service UUID and accepts a TX
  subscription. The Android central asks for MTU 517 and subscribes to TX.
  Bumble negotiates or caps the MTU according to the test case.
* The initiator sends frames of 1, 501, 1013 and 1024 bytes. The responder
  echoes each one. Both peers verify every byte. The test also checks the
  Android role, MTU, frame counts and exactly one session end. The probe
  reads only the resulting aggregate link event from logcat.
* Two extra encounters at MTU 517 exercise peripheral shutdown. Android
  finishes the two frames still available after session closure and sends
  one 0x80 byte. Bumble checks the byte and verifies that a second TX
  subscription on the same connection fails. In the other direction
  Bumble sends 0x80 and requires Android to disconnect within four seconds.
* The echo logic lives in exchange.py and BleCheck.kt. This test exercises
  framing and session plumbing. It makes no claim about protocol exchanges,
  delivery, encryption or contacts.

## Reusing the link

Pass a powered Bumble Device to Link in gatt_link.py. Await central() or
peripheral(), then send(bytes) and receive() serially under a timeout.
Call close() to initiate shutdown. The central asks for a response on the last
write of each frame and on every write if the peer lacks command support.
It disconnects after the last response. The peripheral sends one 0x80 and waits for the central to
disconnect (await link.disconnected.wait() under a timeout). Use a fresh
device per encounter and close its HCI transport afterwards.
The CLI accepts --service, --rx and --tx for matching Android builds.
Each direction has a seven-bit rolling value counter, starting at zero.
Neither endpoint needs the simulator package.
