<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet for Android · 0.7.0-dev

This build supports Android 8+ (API 26) and targets API 36. Use invented messages.
See the [guide](GUIDE.md), [protocol](../protocol/SPEC.md) and [architecture](ARCHITECTURE.md).

## Install or update from a file

There is no signed public APK of this version yet. **If you have the plaintext
demo, stop it and [read this warning](ANDROID_RELEASE.md#the-plaintext-demo)
before installing anything.** A demo update can leave old plaintext behind.

1. Use a single signed APK from a trusted source. Check the [checksum list's
   signature](ANDROID_RELEASE.md#check-the-update-and-publish) against an
   independently confirmed key, then the APK checksum and
   [signing certificate](ANDROID_RELEASE.md#sign-the-compared-bytes). A copy
   shared from an app needs the same checks. Sharing is unavailable for split installs.
2. Open the file. On Android 8+ the system may ask you to allow
   [installation from this source](https://developer.android.com/distribute/marketing-tools/alternative-distribution).
   Grant that permission only to the trusted file opener, then revoke it in
   **Install unknown apps**. Leave security checks on. If blocked, stop and
   check the [developer verification rules](ANDROID_RELEASE.md#decide-how-to-distribute).
3. For an update of protocol 4, use the same package and signing certificate
   with a higher version code. Choose **Update**. This keeps local app data
   in place. If Android refuses, stop. Uninstalling or clearing data deletes
   the identity, contacts and chats. A `.dropnet` file cannot restore them.
   Reopen and check **My code**, contacts and the saved participation setting.
4. To withdraw, turn participation off in **Network**. Earlier copies may
   still circulate. See [lost or changed device](GUIDE.md#lost-or-changed-device)
   before deleting anything.

## Build and install

Set `JAVA_HOME` to JDK 17 and `ANDROID_HOME` to an SDK with `android-36.1`, Build Tools `36.1.0`
and platform-tools (`adb` on PATH). SDK auto-download is off. The wrapper fetches Gradle and
dependencies on first use. Start at the repository root on Linux without signing inputs.

```sh
sha256sum --check .github/actions/android/wrapper.sha256
cd android
sh gradlew --dependency-verification=strict :core:test :app:testDebugUnitTest :app:lintDebug \
  :app:assembleDebug :app:assembleDebugAndroidTest :app:assembleRelease
```

The debug APK uses the local debug key. Install it on a fresh disposable emulator
[as shown below](#run-the-checks). Android rejects an update to the same package
(`org.dropnet.demo`) signed with an unrelated key. Uninstalling erases app data.
The release build uses R8 and resource shrinking (`app/proguard-rules.pro`).
By default it produces `app/build/outputs/apk/release/app-release-unsigned.apk`.
See the [owner checklist](ANDROID_RELEASE.md) for signing and independent comparison.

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

The app waits for an explicit choice and keeps a saved choice after an update.
Missing or damaged settings leave participation paused.
In **Network**, turn on **Take part in the network**. For use away from the app also enable
**Keep running in the background**. This starts a foreground service with a **Stop** button.
With background use enabled and radio permissions granted, DropNet tries to restart it after an
update. Restarting it after a reboot also requires **Start with the phone**.
On Android 11 open DropNet if scanning fails after reboot. If Android refuses a start,
the choice is kept and DropNet retries on opening. Some manufacturers stop services to save
power. If interruptions recur, check the battery restrictions for DropNet.

While the background service runs, DropNet asks Android to keep a filtered
[PendingIntent scan](https://developer.android.com/develop/connectivity/bluetooth/ble/background).
A matching advert can wake the process again. The app checks participation before using the result.
On Android 8–11 it asks to restart the visible service. On Android 10–11 the app has no background
location permission, so detection may stop when foreground location access ends.
From Android 12 a match alone does not authorise starting that service. When the service is absent, DropNet
requests a short [expedited job](https://developer.android.com/reference/android/app/job/JobInfo.Builder#setExpedited(boolean))
for one call with the **Stop** notification. This needs notifications enabled. Android can hold up to three
candidates with the request. Each expires after 15 seconds. The app limits job requests to one per 30 seconds per process.
Android may refuse or interrupt the job. A sticky service restart or reopening the app can restore
ordinary participation. Turning background use off cancels the scan. **Stop** also ends participation.

The running service listens for Bluetooth changes and starts discovery again when Bluetooth comes
back. An adapter reset loses system scan registrations. If the service is gone too, reopen DropNet.
Force stop, app standby, Doze, permission changes and power restrictions can delay or prevent work.
Boot and update restarts depend on Android delivering the broadcast.

## Radio timing

All scans filter on the DropNet service UUID. Actual timing can vary from
[these settings](../android/app/src/main/java/org/dropnet/demo/BlePolicy.kt).

* **App visible and screen on** — request low-latency scanning for 1.2 seconds every 10 seconds
  while there is room to call. A new offer can advance a window. Limit all starts together to four
  per 30 seconds. On reported throttling or uncertain history after a process was lost, wait
  30 seconds before a fresh start. An already registered scan can still deliver results.
* **Background enabled** — keep a low-power scan registered across screen changes. If the controller
  supports both filtering and batching, request batches every 5 seconds up to Android 15. From
  Android 16 ask for immediate results, because the system can hold a batch longer than a
  sighting stays fresh. A batch with only stale results also switches to immediate delivery. On registration failure
  other than throttling, try without batching, then fall back to callbacks while the process runs.
  Ignore nonconnectable and stale results. A delayed batch can arrive after the peer has left.
  The callback fallback uses the fast windows with the screen on and renews its low-power scan
  every 7 minutes with the screen off. Up to Android 11 scanning stops while Location is off and
  registers again when it returns.
* Android can listen intermittently even with a scan registered. One inexact wakeup alarm
  (`setAndAllowWhileIdle`) covers radio deadlines and node maintenance during participation.
  It needs no exact-alarm permission. [Doze](https://developer.android.com/training/monitoring-device-state/doze-standby)
  can space these alarms at least 9 minutes apart. The persistent scan needs no renewal alarm.
* Advertise without the device name in balanced mode (nominally every 250 ms). Renew hourly.
  Retry advertising failures after 10 seconds, doubling to 5 minutes. Server failures follow the same delays.
  If advertising is unavailable or unsupported, keep calling others and check again on radio restart.
  Only legacy connectable adverts are used. A second advertising set needs another controller slot
  and shares airtime, so retaining legacy reach with extended advertising and Coded PHY is uncertain.
* Allow three links in total, up to two incoming and two outgoing. Android 8–9 allows one
  outgoing request at a time. Low-RAM devices use one slot each way. A TX subscription can
  defer a call by 2 seconds.
  When calls cross, keep the first HELLO if only one caller has written, otherwise prefer the
  smaller initiator nonce. Allow 15 seconds for setup, 4 seconds for service discovery and
  10 seconds for other GATT operations. After a discovery or subscription timeout, wait
  20 seconds before calling that peer, doubling up to 5 minutes while it repeats. Continue to answer. Request MTU 517 and proceed
  after 3 seconds without a reply, initially using 23 if the size is unknown. The MTU limits
  the data per Bluetooth operation.
  The caller requests high connection priority during exchange and restores balanced priority on close.
  If supported, it asks for 2M PHY with 1M also allowed. Android chooses the PHY. For a peer supporting
  both write modes, use write commands for intermediate fragments. Wait for each local callback
  and require a write response on the final fragment of every frame.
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

Schema 4 of `dropnet4.sqlite` records which messages belong to an earlier code of a contact. Messages
from older schemas show an unknown code. Schema 3 added checks for pending confirmations. On upgrade from schemas 1 and 2, the node
checks unpublished confirmations once in a transaction. If confirmations are off, it
clears the queue. Otherwise it keeps only valid entries tied to the current sender key
and a matching delivery record. This drops stale entries after a verified key replacement
even if the text was deleted. A failed upgrade rolls back for retry. This local version
is separate from protocol 4.

For **0.6.0-dev**, an in-place update with the same signing key keeps the identity. The importer
reads `dropnet.sqlite`, preserves contact verification and pending key changes, and numbers
colliding names. Sent and received sealed-message history is archived only for known contacts.
Old plaintext and the forwarding queue are skipped. After import the old file becomes
`dropnet-old.sqlite`. A failed import keeps the source for retry. Erasing everything removes
both old database names. The migration check uses a constructed database and a test node.

## Run the checks

`:core:test` runs the core JVM suite. `:app:lintDebug` also runs `:app:testDebugUnitTest`
for the radio decisions and failed call report. For the following commands, use a fresh disposable API 35
emulator, still in `android/`. Set `serial` to its emulator serial. The screens group changes preferences.

```sh
(
  set -e
  case "$serial" in emulator-*) ;; *) echo "Select a disposable emulator"; exit 1 ;; esac
  adb -s "$serial" install -r -g app/build/outputs/apk/debug/app-debug.apk
  adb -s "$serial" install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
  adb -s "$serial" shell am instrument -w -r -e only platform \
    org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation
)
```

Check for both `dropnet_status=passed` and `INSTRUMENTATION_CODE: -1`.
Replace `platform` with `node` (Android SQLite and rollback) or `screens` (UI with invented
data), or omit `-e only platform` for all three. The `platform` group checks
radio policy, reports, QR decoding, APK sharing, Keystore, vault and migration. See
[automated checks](../TESTING.md#automated-checks) for the separate upgrade and file
provider checks. Some CI checks erase app data and replace the identity.

The [virtual radio bench](../testbed/README.md) connects an API 35 emulator to Bumble
over netsim. Its echo and close probes check transport in both roles. The short
relay check covers encrypted messages and receipts. Interruption, resumption and load
are separate checks. None establishes range, battery life or sustained operation
in Doze. Discovery between Android and Linux remains an open question.

## Reading the report

Read **Network → Test report** in the app. `central` called, `peripheral` answered. Subtract `ms=` (link duration)
from the line's elapsed milliseconds to estimate the start. Only 200 lines are kept in memory. Consecutive
matches share one line with a count and the first and last times. Save reports before restarting.

Failed outgoing calls add the time spent in each setup stage reached, in order, before `FAILED`.
`stage` and `reason` name where and why the call ended.
For example, the following caller connected in 420 ms. Service search was still unfinished
4 seconds later.

```text
+4420 ms ble central mtu=23 sent=0 received=0 bytes=0 ms=4420 connect_ms=420 search_ms=4000 stage=search reason=stage_timeout stage_time=1to5s FAILED
```

| Field | Interval on the app worker |
|---|---|
| `connect_ms` | Start of call to connection |
| `search_ms` | Service search through finding RX and TX |
| `size_ms` | MTU request or reuse of the negotiated size |
| `subscribe_ms` | Enabling TX through descriptor write response |
| `first_frame_ms` | Subscription to first complete inbound frame |

The last stage runs until failure if unfinished. A failure later in the exchange keeps the first
frame time. A zero can mean that the step completed in the same millisecond. Times include
callback queueing. They cannot identify an unanswered radio packet or prove a platform fault.
Stage fields contain no addresses, names or error messages.

A failed service search does not tell you which side stopped responding. Report the last
stage reached and the app and major OS versions. Preview the [test report](../TESTING.md#report)
before sharing it.
