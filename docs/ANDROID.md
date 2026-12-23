<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet for Android · 0.7.0-dev

This build supports Android 8+ (API 26), targets API 36 and still has a placeholder Kotlin node.
**No physical phone results are available.** Wait for the working node before testing messages
or upgrading an installation with data. See the [protocol](../protocol/SPEC.md) and [architecture](ARCHITECTURE.md).

## Build and install

Set `JAVA_HOME` to JDK 17 and `ANDROID_HOME` to an SDK with `android-36.1`, Build Tools `36.1.0`
and platform-tools (`adb` on PATH). SDK auto-download is off. The wrapper fetches Gradle and
dependencies on first use. Start at the repository root.

```sh
cd android
sh gradlew :core:test :app:assembleDebug :app:assembleDebugAndroidTest :app:lintDebug :app:assembleRelease
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Test with **app-debug.apk**, signed with the local debug key. **v0.5.0-demo** has the same
package name (`org.dropnet.demo`) and a different signature. Android rejects the update.
Uninstall the demo first. **This erases its local data.** The release build uses R8
and resource shrinking (`app/proguard-rules.pro`). Sign the resulting
`app/build/outputs/apk/release/app-release-unsigned.apk` before installation.

## Permissions and participation

The manifest has **no INTERNET permission**. File exchange uses the system picker without
broad storage access. Bluetooth Low Energy (BLE) and the camera are optional.

* Through Android 11, `BLUETOOTH` allows connections and `BLUETOOTH_ADMIN` allows discovery
  and advertising. Scanning needs `ACCESS_FINE_LOCATION` and the system Location switch.
* From Android 12, Nearby devices covers `BLUETOOTH_SCAN` to find neighbours (declared
  `neverForLocation`), `BLUETOOTH_ADVERTISE` to be found and `BLUETOOTH_CONNECT` to exchange data.
* `CAMERA` is requested when opening the contact QR scanner. You can paste a code instead.
* `FOREGROUND_SERVICE` and `FOREGROUND_SERVICE_CONNECTED_DEVICE` let participation continue
  off screen. The service uses `connectedDevice|location` on Android 10–11 for BLE scanning
  and `connectedDevice` alone from Android 12.
* `POST_NOTIFICATIONS` on Android 13+ lets you see the ongoing notification with **Stop**
  and separate new-message alerts without sender or text.
* `RECEIVE_BOOT_COMPLETED` allows an optional restart. `WAKE_LOCK` lets each open link
  hold the CPU awake until it ends, for at most 100 seconds per link.

In **Network**, turn on **Take part in the network**. For use away from the app also enable
**Keep running in the background**. This starts a foreground service with a **Stop** button.
With background use enabled and radio permissions granted, DropNet tries to restart it after an
update. Restarting it after a reboot also requires **Start with the phone**.
On Android 11 open DropNet if scanning fails after reboot. If Android refuses a start,
the choice is kept and DropNet retries on opening. Some manufacturers stop services to save
power. If interruptions recur, check the battery restrictions for DropNet.

## Radio timing

Both modes filter on the DropNet service. Actual timing can vary from [these settings](../android/app/src/main/java/org/dropnet/demo/BlePolicy.kt).

* **Screen on** — request low-latency scanning for 1.2 seconds every 10 seconds when no
  outgoing link is open. New offers can advance a window. Limit starts to four per 30 seconds.
* **Screen off** — keep one low-power scan registered and renew it after 7 minutes.
  Android can listen intermittently even with the scan registered. One inexact wakeup alarm
  (`setAndAllowWhileIdle`) covers radio deadlines and node maintenance during participation.
  It needs no exact-alarm permission. Doze can delay it, so renewals and maintenance can be late.
* Advertise without the device name in balanced mode (nominally every 250 ms). Renew hourly.
  Retry advertising failures after 10 seconds, doubling to 5 minutes. Retry server failure after 10 seconds.
* Allow one outgoing and two incoming links. A TX subscription can defer a call by 2 seconds.
  Allow 15 seconds for setup and 10 seconds per GATT operation. Request MTU 517 and proceed
  after 3 seconds without a reply, initially using 23. The MTU limits the data per Bluetooth operation.
* Only the caller pauses before calling again. Allow 10 seconds after a transfer, 15 minutes
  after an idle meeting (5 if advertising is down), plus less than 3 seconds of random delay.
  A new offer shortens the idle pause to 10 seconds plus that delay. Repeated failures back off
  from 10 seconds to 5 minutes before the random delay.

## Data and upgrades

App-private SQLite (`dropnet4.sqlite`) has no extra encryption layer. Android Keystore keys
protect the identity (`identity_v1.bin`) and vault secrets in `noBackupFilesDir` with AES-GCM,
one key per secret. An unreadable identity is never silently replaced. Backup is disabled.
Cloud backup and device transfer rules exclude app files, databases and preferences.
Files exported elsewhere are outside these rules.

For **0.6.0-dev**, an in-place update with the same signing key keeps the identity. The importer
reads `dropnet.sqlite`, preserves contact verification and pending key changes, and numbers
colliding names. Sent and received sealed-message history is archived only for known contacts.
Old plaintext and the forwarding queue are skipped. After import the old file becomes
`dropnet-old.sqlite`. A failed import keeps the source for retry. Erasing everything removes
both old database names. This path has been checked with a constructed database and a test node.

## Run the checks

`:core:test` above runs the JVM suite without a device. For Android checks use a disposable
emulator, still in `android/`. The screens group changes preferences.

```sh
adb install -r -g app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w -r -e only platform org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation
```

Look for `dropnet_status=passed`. Replace `platform` with `node` (Android SQLite and rollback)
or `screens` (UI with invented data), or omit `-e only platform` for all three. `platform` checks
radio policy, reports, QR decoding, APK sharing, Keystore, vault and migration. Adding
`-e disposable true` before the component also tests the service and radio, **toggles Bluetooth,
replaces the identity and erases app data**.

For the [virtual radio bench](../testbed/README.md) use Linux x86-64 with KVM, Bash and Python
3.11+ with venv. With both debug APKs built, run `testbed/prepare.sh` then `testbed/run.sh`
from the repository root. Six virtual encounters have passed against Bumble over netsim.
They cover echo in both roles at MTUs 23 and 517 (screen off for the Android central at 517)
and closure both ways at 517. The synthetic node tests transport only. Message delivery,
range, battery life and sustained operation in Doze remain unverified.

## What to measure on two phones

These are open questions for real hardware. Follow [the general setup](../TESTING.md) and enable background use.
Read **Network → Test report** on both. `central` called, `peripheral` answered. Subtract `ms=` (link duration)
from the line's elapsed milliseconds to estimate the start. Only 200 lines are kept in memory. Consecutive
matches share one line with a count and the first and last times. Save reports before restarting.
For 1–2, start out of range. Between trials turn participation off and back on, restore background
use and wait at least 30 seconds. Send a new test message before each approach. Time from bringing
the phones together to the first alert. This includes transfer time. Record missed attempts too.

1. **In pockets.** Unplug both phones, turn screens off and meet 10 times. Aim for discovery
   usually within 20 seconds. Also leave them apart for an hour. Note the times and count of `ble scan continuous`
   starts. Divide the time from first to last by the count minus one. Expect about 7 minutes on average.
2. **Screens on.** Meet 20 times with both apps visible. Sort the times and average the middle two for
   the median if all succeed. Compare with the old 25-second estimate. Aim for discovery within 10 seconds.
3. **Silent caller.** In a BLE test app on phone two, connect to the [service](../protocol/SPEC.md#9-links-and-files),
   enable TX notifications and send nothing. Time from `0x80` to disconnection. Expect an attempt after 5 seconds.
   Repeat without enabling TX for 16 seconds. Enabling it now should fail. Note whether either link drops.
4. **Stationary pair.** Leave them together and idle for 30 minutes. Count calls each way in one report and flag
   overlapping times. Expect long quiet periods after `IDLE` unless an address changes.
5. **Changing addresses.** For 1 hour per model, ask a helper with a third BLE device to watch the test phone
   advertise and call that device. Compare the two addresses each minute. Note only whether they differ and
   the minutes between changes. Either address can change. Mark any hidden by the tool as unknown.
6. **Restarts.** On Android 11, 12 and 14 or later, enable both background options. Once per version, have a
   helper end the process as under memory pressure (avoid Force stop), then separately reboot and unlock.
   Look for the notification before reopening. Note delay, warnings and whether both settings survived as expected.
7. **Visibility.** For 8 hours, look for the service UUID hourly in a second phone’s BLE scanner. Repeat with
   another app already advertising on the first phone at startup. Record missed hours and time to recover.
   Expect continued visibility or retries if advertising slots fill up.
8. **Mixed phones.** Use different brands, one on Android 14+, one on 12 or earlier. Over 50 connections send
   one fresh text of 400 plain letters each time (a 1,013-byte envelope). Record `mtu=`, `ms=` and outcome.
   Expect `MOVED`. Ask a helper to count status 133 in private Android diagnostics or mark it unknown.
   `FAILED` alone cannot identify 133.
9. **Linux.** Run [DropNet](../node/README.md) with `dropnet run --no-network`. Meet until each device has called
   20 times, then start both together 20 times. Count matching Android `FAILED` and Linux `failed`
   events using `dropnet status --report`. Expect few. Count `bluetoothctl devices` entries before and
   after. Expect no pairing prompt or steady list growth.
10. **Battery.** Run three unplugged 8-hour pocket trials from the same charge, alone, beside a quiet phone,
    then beside a test device that keeps reconnecting. Record percentage points lost and link counts. Expect
    more drain with repeated connections. Check whether the phone can still call another neighbour.
