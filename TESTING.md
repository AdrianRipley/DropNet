<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Test DropNet

These tests target 0.7.0-dev. Record every attempt, **failures most of all**.
Use invented messages and contacts only. Never rely on DropNet for anything that
matters. The [old Android demo](docs/ANDROID_RELEASE.md#the-plaintext-demo)
sends plaintext and cannot take part.

## Automated checks

Start in the repository root. Run each row in a fresh shell. Open the linked workflow
for the exact tool versions, build flags and matrix. Use isolated environments for the
computer, packaging and virtual Bluetooth dependencies.

| Part | How to check it | What the result covers |
|---|---|---|
| Versions and constants | `python3 .github/ci/check-shared.py` | Marketing versions, frame limits and phone quotas. Platform build counters are independent. |
| Release automation | `python3 .github/ci/test-release.py` on Linux in a Git checkout | Simulated emulator results, advisory responses and artifact checks. Uses no device or network. |
| [Computer](.github/workflows/node.yml) | `python -m pip install './node[bluetooth,network]'` then `(cd node && python -m unittest discover -s tests)` | CLI, local page, store and links. Review skips for missing services or platform features. |
| [Desktop programs](.github/workflows/programs.yml) | Run the three packaging jobs on fresh workers without radios. Each runs `python node/packaging/try_it.py --expect-no-radio PROGRAM` on its executable. | Windows x64, Linux x86_64 and Linux arm64. |
| Linux carrier and C firmware | Run the [carrier checks](#carriers) and the [pinned firmware build](.github/workflows/carrier.yml). | Repeated carrier files, private bus, C vectors, sanitizers, flash faults, firmware link and size. |
| [Android](.github/workflows/android.yml) | Run the [Android checks](#android) and all three emulator jobs. | JVM, lint, reproducible unsigned APK, debug instrumentation and minified release smoke. |
| [Apple](.github/workflows/apple.yml) | `swift test --only-use-versions-from-resolved-file --package-path apple/DropNetCore`, then [build and test screens](apple/README.md#build-with-a-mac) in Xcode. | Core and link helpers, builds, screens with invented data. Mac screens are advisory. Screens do not exercise live Bluetooth or LAN callbacks. |
| [Interoperability](.github/workflows/node.yml) | Run the [vector comparison](#vectors-and-interoperability), the [three-language commands](protocol/interop/README.md) with all three drivers, then `make -C carrier interop`. | Every role on loopback and the C carrier. Native network discovery is outside these checks. |
| [Virtual Bluetooth](.github/workflows/bluetooth.yml) | Follow the [bench setup](testbed/README.md), then `(source testbed/env.sh && python .github/ci/require-tests.py testbed)` and `testbed/run.sh ci`. | CI uses Android in both roles and probes a silent and a reversed setup. Run `testbed/run.sh relay` for interruption, resume and load. |
| [Simulator](.github/workflows/python.yml) | `(cd simulator && python ../.github/ci/require-tests.py tests)`, then run the workflow's reference and campaign jobs. | Energy replay, local UDP and validation of 2,160 historical runs. Only simulator changes trigger the campaign automatically. |
| [Candidates](.github/workflows/release.yml) | On a reviewed `v*` tag, extract the combined artifact and run `sha256sum --strict -c SHA256SUMS`. | Source, build record and unsigned packages. A checksum alone cannot authenticate them. |

### Shorter runs

A push does not repeat a workflow that has already passed in full on exactly the same files, as after a merge.
Pushes to `work/**` open the Apple screens in English, in dark and with large text, without the other languages.
Pull requests open them all. Before merging a branch by hand, run them all on it:

```sh
gh workflow run apple.yml --ref work/NAME
```

Without that run the main branch opens every language itself. Tags always run every check.

### Vectors and interoperability

Install the computer dependencies first. The generator writes to a new directory.
The vector guide and the independent invalid-key cases stay outside this comparison.

```sh
python .github/ci/require-tests.py protocol/interop
work=$(mktemp -d)
python node/scripts/make_vectors.py "$work/vectors"
diff -r -x README.md -x invalid_public_keys.txt protocol/vectors "$work/vectors"
```

### Carriers

From the repository root, use a fresh Linux environment with Python 3.11, GCC, Make, `systemctl` and
`dbus-daemon`. Install the [node dependencies](node/README.md) with both link options.
The C tests need the ASan and UBSan runtimes. The carrier file tests use a private bus.
The two builds below must match byte for byte.

```sh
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
outputs and the build cache disabled. Use no personal signing inputs.

```sh
unset DROPNET_KEYSTORE DROPNET_KEY_ALIAS DROPNET_STORE_PASSWORD DROPNET_KEY_PASSWORD
sha256sum --check .github/actions/android/wrapper.sha256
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
bash ../.github/ci/android-signing.sh
```

The [signing check](.github/ci/android-signing.sh) uses a disposable key outside
the tree. It checks signatures, application ID, increasing version code, absence
of INTERNET and unsigned output with incomplete settings. It cannot test the
installer or data retention. See the [release checklist](docs/ANDROID_RELEASE.md).

CI installs the debug and test packages on disposable API 26, 29 and 35 emulators.
The [instrumentation script](.github/ci/instrument.sh) records the schema upgrade,
platform, file provider and complete screen suite separately. **It uninstalls both
debug packages and deletes their data** before installing the minified APK and a
separate test runner signed with the same disposable key. The runner declines
participation, decodes the identity QR code, opens a fixture contact link, verifies
the contact and checks that a sent message appears as waiting. Look for
`dropnet_status=passed` and result code `-1` in `release.txt` on each API.
Never distribute the `emulator-only` artifact.

### Dependency changes

Review checksum changes independently of the dependency update. Compare the wrapper JAR
and distribution with [Gradle's published hashes](https://gradle.org/release-checksums/).
Generate candidate Linux dependency metadata in a clean tree with the first Gradle command
above, replacing `--dependency-verification=strict` with `--write-verification-metadata sha256`.
Check each new artifact and its source before accepting changes to
`android/gradle/verification-metadata.xml`. Gradle reads it automatically.
For desktop packaging and the virtual relay, match each new wheel's filename and SHA-256
with the upstream release before updating `.github/ci/wheels.sha256`. Keep the desktop
hashes in `node/packaging/requirements.txt` in sync for all three targets. The carrier
file uses the separate source archive hashes in `node/scripts/carrier.sha256`.

The [weekly report](.github/workflows/audit.yml) queries [OSV](https://google.github.io/osv.dev/post-v1-querybatch/)
with public wheel, Maven and Swift package versions and the pinned action and Zephyr commits.
Read its job summary for advisory matches. A lookup failure fails the report.
Updates and pull requests remain manual.

## Before you start

- Install the same commit on every device. See [Android](docs/ANDROID.md),
  [Apple](apple/README.md) and [computer](node/README.md). Write down the commit.
- Check date and time on every device.
- In the test names below, **A** writes, **B** carries, **C** receives. Check for a common link.
  The Python program on Windows and macOS can initiate Bluetooth links only. Two such programs
  need a local network or a file. A computer running without identity can only be B.
- A and C add and verify each other (see the [guide](docs/GUIDE.md)). B needs no contacts.
- Before enabling participation, require no discovery, advertising or peer links
  on first launch, after pause and restart, or with a missing or damaged setting.
  An explicitly started carrier is a separate case. Check that updates retain
  the last explicit choice. Open Network and opt in before testing a link.
  Android uses Bluetooth and files; the local network is for Apple devices and computers.
- Unless a test sets another limit, allow ten minutes per encounter and count
  late arrivals separately.

**Test report.** Open **Network → Test report** soon after each test, or use `dropnet status --report`
on a computer. Inspect the preview before sharing. Capture the relevant counters
and elapsed times before restarting. Older entries can be lost.

## Staged plan

These are proposed pass criteria. Obtain consent, allow withdrawal and keep
anonymous totals. Preselect the build and schedule. Count every scheduled
attempt, including dropouts. Use BLE only for the main counts. Keep files,
LAN, simulations and other conditions separate. Count a text only when visible
once in the intended recipient's chat. Count storage reports and matching
receipts separately. A late result misses its deadline. **Stop immediately**
on a wrong recipient, duplicate display, readable text at a carrier or broken
pause. If any threshold is missed, stop expansion, investigate and repeat
the stage with fresh messages. Publish the earlier misses too.

### A. Three devices

Use tests 2 and 3. Rotate roles. Run ten isolated journeys in each direction
with screens awake, then repeat with screens locked. Keep A and C apart.
Restart B between legs and switch the sender off even on a missed handoff.
In each set require the following.

| Check | Pass | Fail |
|---|---|---|
| B reports storage within ten minutes and C sees the text within ten minutes of the second meeting | At least 9 of 10 | 8 or fewer |
| After opening, allow 70 minutes with B and C, then ten minutes with B and A | At least 8 of 10 receipts back at A | 7 or fewer |
| Three fresh controls with confirmations off at C and the same return schedule | 0 of 3 receipts | Any receipt |
| Separate direct runs with C locked for 30 minutes then near A for 15 minutes (test 6) | At least 8 of 10 arrivals before unlocking | 7 or fewer |

Check test 9 before expanding. Prepare a signed, independently rebuilt
[candidate](docs/ANDROID_RELEASE.md) and rehearse its update. Repeat A on that
candidate before inviting newcomers. Arrange [outside review](docs/REVIEW_BRIEF.md).
Compare a [moving carrier](#11-two-minute-visits) before trying a
[charging station](#12-charging-station-for-72-hours).

### B. Ten newcomers

Form five pairs. Start with a trusted signed file. Count source permissions
and installation prompts separately. Record any system wait and keep blocked
attempts in the denominator. Have each person send one planned message.

| Check | Pass | Fail |
|---|---|---|
| Install from file, verify both ways and send unaided in ten minutes | At least 8 of 10 people | 7 or fewer |
| Planned messages visible in the next ten minutes | At least 9 of 10 | 8 or fewer |
| Explain the states and recover after denying a permission | At least 9 of 10 people | 8 or fewer |
| Voluntarily exchange a message on day seven | At least 7 of 10 people | 6 or fewer |
| Median extra battery loss over eight matched hours (test 9) | At most 3 percentage points | Above 3 |

### C. Two groups

Start with two pairs and two willing carriers whose routines overlap. Repeat
a daily exchange without a directory. Expand to 30 people for two weeks.
Randomise matched days with and without those extra carriers. Schedule 30
cross-group messages per condition. Finish each 24-hour observation before
switching. Keep conclusions local.

| Check | Pass | Fail |
|---|---|---|
| Voluntarily exchange a message on day fourteen | At least 21 of 30 people | 20 or fewer |
| Messages visible within 24 hours | At least 24 of 30 without extra carriers, or at least 24 of 30 with them **and** six or more additional arrivals | Baseline below 24 and either 23 or fewer with help or a gain of five or fewer |

If the baseline reaches 24, leave the extra carriers out of the regular route.

## The tests

### 1. Two devices
**Preparation:** A and C side by side, apps open.
1. On A write to C.
2. Wait without touching anything.

**Expect:** before any storage report A shows *Waiting*. After a storage
report it shows *Travelling*. Check separately that C sees the text once.
**Note:** platforms, state changes, elapsed time until it appears and link type. Each reply reporting a new
stored copy increases the count, even if the same device previously stored a copy.

### 2. Three devices: B carries
**Preparation:** C switched off or out of reach and out of the local network. A and B near each other.
1. On A write to C.
2. Look for the first storage report on A (*Travelling*). Record a missing report too.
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
1. Keep A away for 30 minutes.
2. On A, near C, write to C.
3. Leave C untouched for 15 minutes. Switch A off before unlocking C.
   Record any earlier notification separately from the visible chat entry.

**Check** for a single arrival and a notification without text or sender.
**Note:** system version, battery saving settings, whether and when it arrived, whether the
notification came. Repeat with C writing and A receiving, and after several hours in the pocket.

### 7. iPhone with the app closed
**Preparation:** iPhone as C; A an Android phone or computer. Repeat with A another iPhone.
1. Close the app on C by swiping it away from the app switcher.
2. Write on A and keep it near C for 15 minutes.
3. Note whether anything arrives, then open the app on C.

**Check** separately for arrival while closed and within ten minutes of reopening.
Neither is guaranteed.
**Note:** iOS version, what happened before and after opening. Repeat with the app left open in the
background instead of closed, and after restarting the phone without opening the app.

### 8. A fixed node
**Preparation:** a [Linux carrier](docs/LINUX_CARRIER.md) running without identity
in one place. A and C never meet each other.
1. A comes near the node, writes to C (or has written before), stays until *Travelling*, leaves.
2. Hours later, C comes near the node and stays at least 70 minutes.
3. Later, A comes back.

**Expect:** C gets the message after step 2; A shows *Delivered* after step 3.
**Note:** how long each phone stayed, how long until exchange, whether the node was restarted meanwhile.

### 9. Battery
For each participant compare eight-hour windows on the same phone, unplugged,
at similar starting charge and temperature. Match screen use, radios, battery
saver, route, workload and time of day. Alternate the order across participants.

1. Measure with participation paused, then with background participation on,
   keeping the same nearby peer and planned traffic in both windows.
2. Repeat that pair without a nearby peer. Record start and end percentage,
   screen time, per-app estimate, encounters, interruptions and link states.
   Record charging or unrelated heavy use as a spoiled window and repeat
   the pair. Keep the failed attempt in the log.
3. Loss is start minus end. Subtract paused loss from active loss in
   **percentage points** for each phone. Take the median across phones for
   the nearby-peer condition in stage B. Report the no-peer median separately.
   Missing pairs leave the check incomplete. Keep negative differences.

### 10. Distance
**Preparation:** A and C, apps open, Wi-Fi off and Bluetooth on. Choose open air or indoors and say which.
1. Place C. Move A away to 2, 5, 10, 20, 40 m.
2. At each distance write one message and wait 5 minutes.
3. Repeat through one wall, and with the phones in pockets.

**Expect:** unknown.
**Note:** for every distance: arrived or not, seconds taken, obstacles, device roles.

### 11. Two-minute visits

Use a spare Android as B on a regular journey. Disable LAN and keep A and C
apart. Use two fresh texts per journey, one short and one of 800 ASCII bytes
to cover both envelope sizes. Try ten awake and ten locked journeys, swapping
direction halfway through each set. Enable background operation before locking.

1. Allow exactly two minutes for B with A. Record time to first discovery
   and each storage report. Leave on schedule even if neither appears.
2. Switch A off. Restart the relay app away from both ends, restore the
   chosen screen condition and allow two minutes for B with C. Count unique
   arrivals by size. Do not extend the visit to rescue a miss.
3. Separately test the return path using the 70-minute schedule of test 3.
   Count later arrivals separately. Compare against test 5 with fresh texts
   and duplicate file imports. Compare battery loss using test 9.

Require zero duplicates and zero readable relay texts. Investigate missed
locked visits before expanding. Repeat with a [Linux carrier](docs/LINUX_CARRIER.md)
on the same schedule if available.

### 12. Charging station for 72 hours

With permission, keep a spare phone charging in one fixed position, screen
locked and background participation enabled. Use BLE only. Keep A and C apart.
Use seven-day messages to avoid expiry during the observation. Schedule
separate two-minute visits by A then C in each 24-hour period, alternating
direction. Match the moving route's visit count and sizes. Allow a separate
return visit for receipts. Log uptime, charging interruptions, restarts,
clock errors, encounters, storage reports and unique arrivals at 24 and 72
hours. Check the clock after interruptions. If metered, record total Wh and
compare extra arrivals per Wh against a matched schedule without the station.
Count all missed visits. Report unattended time separately from assisted
recovery. Repeat with a fixed Linux carrier before considering new equipment.

### 13. Contacts and outgoing messages

1. With only A verifying C, send once. Check that C cannot see the text
   before verifying A. Verify while C still holds a live copy and check again.
2. Queue two more texts. Hand one to B. Introduce a replacement code for C,
   then paste the old one. Require an explicit check before resuming with
   either code. While blocked, check that both pending sends remain unless
   A stops them together. A copy already at B can still reach the old C.
3. Repeat without cancelling. Accept the replacement. Return a receipt from
   the old C. It must never indicate delivery to the new code.
4. Choose ten verified contacts and one text. Check the count before sending,
   then ten separate chat entries. Deliver just one and return its receipt.
   Only that entry may show **Delivered**. Check that no recipient gets a
   list of the others. Try an eleventh selection and an unverified contact.
   Both must be refused. With 199 messages on the way, try two more together.
   Require no new message in either chat.

## Report

Use the experiment issue template. Give the test number, commit, OS names and major versions, roles,
steps, elapsed times, attempt count and expected and observed results for **every** attempt. Remove
names, locations, device identifiers, maker, model, exact OS build, addresses, contact codes, texts, paths and exact
timestamps before sharing any extracts. Mark anything you did not measure. Vulnerabilities go through [SECURITY.md](SECURITY.md) instead.
