<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Test DropNet

These tests target 0.7.0-dev. Record every attempt, **failures most of all**.
Use invented messages and contacts only. DropNet is a test version: never use it for anything that
matters. (The released [v0.5.0-demo](https://github.com/AdrianRipley/DropNet/releases/tag/v0.5.0-demo)
sends plaintext and cannot take part in these tests; its instructions are in the files of that tag.)

## Automated checks

From the repository root, use a fresh Linux environment with Python 3.11, GCC, Make, `systemctl` and
`dbus-daemon`. Install the [node dependencies](node/README.md) with both link options.
The C tests need the ASan and UBSan runtimes. The carrier file tests use a private bus.
The two builds below must match byte for byte.

```sh
python .github/ci/require-tests.py protocol/interop
work=$(mktemp -d)
export DROPNET_SOURCES="$work/sources"
python node/scripts/make_carrier.py --download "$DROPNET_SOURCES" --output "$work/first"
python node/scripts/make_carrier.py --sources "$DROPNET_SOURCES" --output "$work/second"
cmp "$work/first/"*.pyz "$work/second/"*.pyz
(cd node && python ../.github/ci/require-tests.py tests test_carrier_file.py)
make -C carrier all test fuzz sizes
```

The required Python suites fail on missing or skipped tests. The carrier file job also compares
builds from two CPU architectures. To replay a nightly C test, run `carrier/build/sanitize`
with the decimal seed from the log. The [firmware job](.github/workflows/carrier.yml)
pins the build image and Zephyr revision and reports RAM and ROM use.

### Android

Use JDK 17, the [Android SDK](docs/ANDROID.md) and a disposable source tree on Linux.
Check the wrapper before starting Gradle. The second release build runs offline with clean
outputs and the build cache disabled.

```sh
sha256sum --check .github/actions/android/wrapper.sha256
cp .github/actions/android/verification-metadata.xml android/gradle/
cd android
sh gradlew --no-daemon --no-build-cache --dependency-verification=strict \
  :core:test :core:interopClasspath :app:testDebugUnitTest :app:lintDebug \
  :app:assembleDebug :app:assembleDebugAndroidTest :app:assembleRelease
apk=app/build/outputs/apk/release/app-release-unsigned.apk
first=$(mktemp)
cp "$apk" "$first"
sh gradlew --no-daemon --no-build-cache --dependency-verification=strict --offline \
  :app:clean :core:clean :app:assembleRelease
cmp "$first" "$apk"
```

CI installs the debug and test packages on disposable API 26, 29 and 35 emulators.
The [instrumentation script](.github/ci/instrument.sh) can erase the installation's data.
It records the schema upgrade, platform, file provider and complete screen suite separately.

### Dependency changes

Review checksum changes independently of the dependency update. Compare the wrapper JAR
and distribution with [Gradle's published hashes](https://gradle.org/release-checksums/).
Generate candidate Linux dependency metadata in a clean tree with the first Gradle command
above, replacing `--dependency-verification=strict` with `--write-verification-metadata sha256`.
Check each new artifact and its source before updating the copy under `.github/actions/android/`.
For desktop packaging and the virtual relay, match each new wheel's filename and SHA-256
with the upstream release before updating `.github/ci/wheels.sha256`. The carrier file uses
the separate source archive hashes in `node/scripts/carrier.sha256`.

## Before you start

- Install the same commit on every device: [Android](docs/ANDROID.md),
  [iPhone, iPad and Mac](apple/README.md), [computer and Raspberry Pi](node/README.md). Write down the commit.
- Check date and time on every device.
- In the test names below, **A** writes, **B** carries, **C** receives. Check for a common link.
  The Python program on Windows and macOS can initiate Bluetooth links only. Two such programs
  need a local network or a file. A computer running without identity can only be B.
- A and C add and verify each other (see the [guide](docs/GUIDE.md)). B needs no contacts.
- Open Network and check that taking part is on and that Bluetooth or the local network is working.
  Android uses Bluetooth and files; the local network is for Apple devices and computers.
- A meeting may take a few minutes. Wait up to 10 before calling it a failure, then note the time you waited.

**Test report.** Open **Network → Test report** soon after each test, or use `dropnet status --report`
on a computer. Recent events can be overwritten or lost on restart. Save the original privately.
Only share the relevant counters and relative times after checking for identifying details.

## The tests

### 1. Two devices
**Preparation:** A and C side by side, apps open.
1. On A write to C.
2. Wait without touching anything.

**Expect:** the message on A goes from *Waiting* to *Travelling · taken by 1*; it appears once on C.
**Note:** platforms, state changes, elapsed time until it appears and link type. Each reply reporting a new
stored copy increases the count, even if the same device previously stored a copy.

### 2. Three devices: B carries
**Preparation:** C switched off or out of reach and out of the local network. A and B near each other.
1. On A write to C.
2. Wait until A shows *Travelling · taken by 1*.
3. Switch A off.
4. Close and reopen the app on B (on a computer, stop and start the program).
5. Bring B near C.

**Expect:** C shows the message although A is off. B never shows it.
**Note:** whether it arrived, the time after step 5, whether B carried 1 or more of other people's
messages before step 5 (the number is under Network).

### 3. The receipt comes back to A
**Preparation:** continue from test 2, with delivery confirmations on at C.
1. Leave B and C together for at least 70 minutes. The receipt is due 10 to 60 minutes after opening.
   Allow time for maintenance and another successful exchange.
2. Switch A on and bring it near B. Keep C away.

**Expect:** A shows *Delivered*. On B the number of other people's messages goes down.
**Note:** elapsed time between steps and state changes. Repeat with a fresh message and confirmations off at C: A should
never show *Delivered*.

### 4. Cancelling
**Preparation:** C away. A and B near each other.
1. On A write to C and wait for *Travelling*.
2. On A cancel sending.
3. Wait for another exchange. Check whether B dropped the copy, then switch A off.
4. Bring C near B.

**Expect:** A shows *Cancelled* at once and keeps showing it. C receives nothing if B
has dropped the only remaining copy.
**Note:** whether B received the cancellation before step 4. Proximity alone does not confirm this.

### 5. A `.dropnet` file
**Preparation:** taking part off on A and C, or the two far apart.
1. On A write to C.
2. On A export a file.
3. Move the file with a USB stick, memory card or another means.
4. On C import it.
5. Import the same file again.

**Expect:** C shows the message once. The second import reports it as already present.
**Note:** the counts shown after each import, platforms, how the file travelled.

### 6. Phone in a pocket
**Preparation:** A and C as in test 1. On the phone under test (C) leave the app, lock the screen and put
it away. On Android switch on "Keep running in the background". On iPhone record whether the
[optional Live Activity build](apple/README.md#live-activity-a-separate-step) is in use and active.
1. Wait 30 minutes.
2. On A, near C, write to C.
3. Leave C untouched for 15 minutes, then look.

**Expect:** unknown; this is what the test is for. Hoped: a notification without text or sender.
**Note:** system version, battery saving settings, whether and when it arrived, whether the
notification came. Repeat with C writing and A receiving, and after several hours in the pocket.

### 7. iPhone with the app closed
**Preparation:** iPhone as C; A an Android phone or computer. Repeat with A another iPhone.
1. Close the app on C by swiping it away from the app switcher.
2. Write on A and keep it near C for 15 minutes.
3. Note whether anything arrives, then open the app on C.

**Expect:** unknown. The design promises nothing for a closed app. After opening the app the message
should arrive.
**Note:** iOS version, what happened before and after opening. Repeat with the app left open in the
background instead of closed, and after restarting the phone without opening the app.

### 8. A fixed node
**Preparation:** a computer or Raspberry Pi running without identity
(see [its guide](node/README.md)) in one place. A and C never meet each other.
1. A comes near the node, writes to C (or has written before), stays until *Travelling*, leaves.
2. Hours later, C comes near the node and stays at least 70 minutes.
3. Later, A comes back.

**Expect:** C gets the message after step 2; A shows *Delivered* after step 3.
**Note:** how long each phone stayed, how long until exchange, whether the node was restarted meanwhile.

### 9. Battery
**Preparation:** one phone, fully charged, same use as on a normal day.
1. Day one: DropNet switched off. Note battery percentage at the start and after 8 hours.
2. Day two: taking part on, in the background, near one other participating device. Same notes.
3. Day three: same with no other device near.

**Expect:** unknown.
**Note:** percentages, screen time, the system's per-app battery figure, how many meetings the report
counts. One phone over three days is an observation, not a measurement of DropNet in general.

### 10. Distance
**Preparation:** A and C, apps open, Wi-Fi off and Bluetooth on. Choose open air or indoors and say which.
1. Place C. Move A away to 2, 5, 10, 20, 40 m.
2. At each distance write one message and wait 5 minutes.
3. Repeat through one wall, and with the phones in pockets.

**Expect:** unknown.
**Note:** for every distance: arrived or not, seconds taken, obstacles, device roles.

## Report

Use the experiment issue template. Give the test number, commit, system versions, device roles,
steps, elapsed times, attempt count and expected and observed results for **every** attempt. Remove
names, locations, device identifiers, model details, addresses, contact codes, texts, paths and exact
timestamps before sharing any extracts. Mark anything you did not measure. Vulnerabilities go through [SECURITY.md](SECURITY.md) instead.
