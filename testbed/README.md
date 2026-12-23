# Virtual BLE encounters

Run the actual Android debug transport against a second Bluetooth stack,
[Bumble over Android netsim](https://google.github.io/bumble/platforms/android.html).
One headless emulator runs both Android roles at MTUs 23 and 517. This tests virtual
BLE interoperability. Physical radios, background operation, range, energy,
packet loss, relays and the contact verification UI remain untested.

## Run from the repository root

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

The runner starts a private adb server and a 2048 MiB, two-core emulator,
enables Bluetooth, installs both APKs with runtime grants and runs the probe.
Boot and installation have a 175 s outer limit. Each encounter has a 65 s
limit, with a 405 s process timeout for all six. Require exit status zero and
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
and adb configuration. The example workflow is inactive and assumes an
isolated, provisioned KVM runner with the prerequisites above. Validate on
that runner and measure repeatability before enabling it on changes.

## What the probe checks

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
Call close() to initiate shutdown. The central disconnects after the last
write response. The peripheral sends one 0x80 and waits for the central to
disconnect (await link.disconnected.wait() under a timeout). Use a fresh
device per encounter and close its HCI transport afterwards.
The CLI accepts --service, --rx and --tx for matching Android builds.
Each direction has a seven-bit rolling value counter, starting at zero.
Neither endpoint needs the simulator package.
