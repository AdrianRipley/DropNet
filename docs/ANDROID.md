# Android demonstration

The native Android application is a **plaintext engineering demo**, not an
emergency messenger or a private communications product. Use synthetic text.
It implements a real BLE GATT transport path, but successful compilation and
emulator tests do not establish interoperability, range or reliability on phones.
The application has **no Internet permission**. An opt-in foreground service
(see below) is the only way it runs off-screen.

## Build

Requirements: JDK 17, Android SDK platform `android-36.1`, Build Tools `36.1.0`.
The checked-in wrapper selects Gradle 9.4.1; the Android Gradle plugin is 9.1.1.
The first build downloads normal Maven/Gradle dependencies. SDK auto-download is
disabled: install the stated SDK components deliberately before building.

```sh
cd android
export ANDROID_HOME=/path/to/your/android-sdk
export JAVA_HOME=/path/to/your/jdk-17
sh gradlew :core:test :app:assembleDebug :app:assembleRelease :app:assembleDebugAndroidTest
```

The release build (`app/build/outputs/apk/release/app-release-unsigned.apk`) has
R8 code shrinking and resource shrinking enabled and is **unsigned**: no signing
key is configured or included, and Android will not install it until someone
signs it. Keep rules are in `app/proguard-rules.pro`. Shrinking was added for
size only; this repository's checks have not run the release APK on a device.

The debug APK is `app/build/outputs/apk/debug/app-debug.apk`. This is a debug
signature, not a stable release signing identity. Do not distribute a private
signing key or local `local.properties`, caches or SDK directories.

The core tests run on the JVM without a phone. They include byte-level protocol
vectors, reassembly bounds, malformed data, expiry, duplicate fragments and
bounded retries. Build outputs and test reports are generated separately from
the source tree's tracked files.

## Run the native persistence test

In the app, tap **Esegui test A → B → C**. The test creates three disposable,
independent SQLite databases, persists a relay copy, closes the source and
reopens the relay, delivers once, checks summary membership and recipient dedup
after reopening. It also checks fragmented codec round trips and rejects
malformed DATA. It does not enable Bluetooth and cannot be used as radio evidence.
Only this test's uniquely named temporary databases are removed afterwards.

For a running Android emulator or connected test device:

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w -r org.dropnet.demo.test/org.dropnet.demo.SelfTestInstrumentation
```

Raw output (`-r`) exposes `dropnet_status=passed` and a `PASS:` explanation;
without `-r`, Android may display only the formatted stream and hide the status field.
This runner is deliberately independent of AndroidX and tests the native SQLite
and codec path. It also checks schema upgrades with missing, empty and populated
origin tables, direct delivery priority in a 65-message queue and ordered
worker callbacks across a failed operation. It exercises an unreadable legacy
row and a simulated disconnect during a real SQLite commit. It does not drive
or emulate BLE. A test failure reports
`dropnet_status=failed` and an error; do not infer success merely from process exit.

## Foreground phone experiment

Install the same APK on compatible participating Android phones (Android 8/API 26
or later). No unmodified nearby device becomes a relay. On older Android versions,
BLE scanning also depends on the system's location setting.

1. Copy C's UUID from its app and enter it on A as the destination. Save a
   synthetic message. The UI's initial TTL is 24 hours and hop limit is 8.
2. Keep C out of range or paused. Start participation on A and B and keep their
   screens open. Wait for B's **saved for forwarding** status.
3. Pause or turn off A. Restart B's app to exercise the real persisted queue.
4. Bring B near C, start participation on both, and check C's received message.
5. Repeat the encounter and check that C receives no second application copy.

By default, leaving the app screen stops scanning, advertising and active
connections. Opening another app to share an identifier also pauses participation;
restart explicitly when returning. Bluetooth power and runtime permissions remain
explicit device/user choices.

## Opt-in background participation (unmeasured)

**Avvia in background (schermo spento)** starts `ParticipationService`, a foreground
service of type `connectedDevice` with a persistent notification and a **Ferma**
action. It is never started automatically, is not sticky (if Android kills it,
participation stays off until the user restarts it) and does not start at boot.
It requires `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_CONNECTED_DEVICE` and, on
API 33+, the `POST_NOTIFICATIONS` runtime permission (if refused, the service runs
but its notification may be hidden). The activity and the service share one
process-wide store and transport, so there is never a second GATT server.

**Energy use and screen-off behaviour are UNMEASURED on physical phones.** Only
compilation, JVM unit tests of the scheduler and emulator-free builds were done.
Vendor battery optimisers (Doze, app standby, OEM task killers) may still stop or
throttle the service or BLE scanning; whether relaying actually continues with the
screen off, for how long, and at what battery cost is unknown.

Power measures implemented (engineering defaults, not tuned on hardware):

- Scans use a hardware `ScanFilter` on the DropNet service UUID, so compatible
  controllers can filter without waking the application processor.
- Scanning is duty-cycled by the pure `ScanSchedule` state machine in `android/core`
  (JVM-tested): idle, a 1-second window per 10-second cycle (10% duty) in
  `SCAN_MODE_LOW_POWER`; for 60 seconds after a DropNet peer is seen, 4-second
  `SCAN_MODE_BALANCED` windows with 4-second pauses. Scanning stops during an
  active contact. All values are constants in `ScanScheduleConfig`.
- These defaults are **model-informed, not phone-verified**: the simulator energy
  model (estimates) found scanning dominates energy over connection/payload costs,
  with roughly 29% encounter detection at 1% duty, 96% at 5% and 100% at 25%, and
  energy roughly linear in duty. Late detection still lowers delivery in that model.
  Android's own `SCAN_MODE_LOW_POWER` scans in intervals internally, so a 1-second
  window may catch less than the model suggests; real detection rates are unknown.
- At most 4 scan starts per 30 seconds, below Android's limit of 5, including
  failed starts.
- Advertising stays `ADVERTISE_MODE_LOW_POWER`; stopping participation stops scan,
  advertising, links and the GATT server.

Not implemented: `PendingIntent`-based scanning (process wake on filtered match
while the service is not running).

## Compact wire v2 and larger MTU over GATT (unverified on phones)

**Nothing in this section has been run on physical phones.** It is compiled and its
decision logic (`android/core/.../GattLink.kt`) is JVM-tested, including v1<->v2
interoperability and malformed/oversized writes. Whether real stacks grant 517, how
OEM stacks order MTU/discovery callbacks, and any throughput/energy gain are unknown.

- Negotiation: the server exposes an extra CAPS characteristic
  (`73ead004-d151-4c5e-a2d8-a4bfe374a300`). The client requests MTU 517 after connect
  (continuing with 23 if nothing arrives within 3 s), discovers services, reads CAPS
  and writes its selected version before subscribing. Without CAPS, or with an
  unreadable/malformed value, the link stays v1. A released v0.4.0-demo APK therefore
  talks v1 in both roles, with 20-byte fragments and the 13..20-byte write check.
  Layout: `simulator/SPEC.md`, "Wire v2 over GATT".
- On negotiated v2 links: 5-byte fragment headers sized `min(MTU-3, 512)` (20 until a
  larger MTU is reported), server writes accepted only in `6..min(MTU-3, 512)`, DATA v2,
  32-bit summaries, and an inventory digest that skips the summary exchange when
  inventories match. Both sides send DONE after their last offer; the link then closes
  immediately (client `disconnect()` + `close()`, server `cancelConnection`).
- Connection priority: the GATT client requests `CONNECTION_PRIORITY_HIGH` while a DATA
  transfer is active and `BALANCED` when its offers are finished. Android has no
  server-side equivalent, so a link where this phone is the server is unaffected.

## Sharing text into DropNet

`ShareActivity` is an exported share target for `ACTION_SEND` with `text/plain`,
so another app's Share menu can offer "DropNet demo". It only checks the text
(non-empty, at most 512 UTF-8 bytes, the same limit as the core message) and
opens the main screen with the composer pre-filled, after a toast saying that the
app is a plaintext demo. Longer text is rejected, not truncated. It does **not**
save, queue or transmit anything: you must still enter the destination UUID and
tap **Salva per l'inoltro**. Only plain text is handled (no files or images), and
it adds no permission or dependency. Any app can send such an intent, so treat
shared text as untrusted input. Sharing from a private chat copies that text out
of the chat into a plaintext, unauthenticated relay network.

## Implemented transport and storage

- Advertising and filtered scanning identify the DropNet service UUID
  `73ead001-d151-4c5e-a2d8-a4bfe374a300`. Unsupported advertising is reported; a
  device may still act as a scanning client.
- GATT write-with-response carries client-to-server fragments; notifications
  carry server-to-client fragments after CCC subscription. v1 links use a
  fixed ATT value size of 20 bytes; only negotiated v2 links use the reported MTU
  (see above). Characteristic callbacks pace the fragment queue.
- A HELLO exchanges node UUIDs. Compact summaries use the shared Kotlin/Python
  codec and a 128-byte raw summary quota per direction. A missing summary after
  a two-second phase causes ordinary forwarding, not a failed whole contact.
- After summary filtering, legacy messages addressed to the HELLO UUID go first.
  Within each group, creation time and ID determine order. This also applies
  when summaries are missing. The HELLO UUID does not identify a sealed recipient.
  Sealed frames retain their separate v3-only offer order and content-based keys.
  A busy peer may still run out of time for relays.
- A single database worker serializes the shared node's SQLite operations.
  The main looper handles UI and Bluetooth state transitions.
- The application envelope distinguishes HELLO, SUMMARY, DATA and ACK; shared
  fragments bound reassembly. DATA uses the actual native binary format, not the
  simulator's assumed 96-byte metadata. GATT, fragmentation, HELLO and ACK costs
  are additional and must not be compared as if they were simulation metrics.
- An application ACK is queued **only after SQLite's acceptance transaction
  returns**. A GATT operation callback alone never means durable storage.
  Status 1 means relay acceptance, 2 direct destination acceptance, 3 a retained
  duplicate and 0 rejection. A relay ACK does not become an end-to-end receipt.
  The sender retains its copy until expiry; no global deletion receipt exists.
- There is at most one active peer per device, a 90-second contact lifetime,
  64-KiB send and receive caps, at most 512 queued outgoing fragments and bounded
  incomplete reassembly. Individual GATT operations time out after ten seconds.
- A DATA transfer has at most two whole-frame attempts, a 15-second ACK timeout
  from attempt enqueue and a 45-second total lifetime. Retry polling waits until
  the GATT output queue is idle. Errors/disconnection keep the durable message
  for another encounter. These are engineering defaults, not measured radio values.
- The relay queue is capped at 65,536 actual encoded DATA bytes. Dedup entries
  expire with the message and have a separate limit of 256; queued IDs also
  suppress duplicates. The inbox retains the latest 100 messages independently.
  After dedup eviction a still-live message can be delivered again. SQLite file
  size and journal overhead are not equal to the logical queue limit.

### Local abuse limits (v0.6, 2026-12-09)

Local resource bounds against a hostile or buggy peer. They are **not
authentication and do not stop Sybil attacks**: UUIDs and message sources are
free, so no limit is keyed on a sender ID (a per-sender quota would be useless).
No proof-of-work. JVM-tested in `core` (`Limits.kt`, `LimitsTest.kt`); **not
verified on physical phones**.

| Limit | Value | Enforced in | Rationale |
|---|---|---|---|
| Relay queue bytes | 65,536 encoded DATA bytes | `NodeStore` + `EvictionPolicy` | unchanged since v0.1 |
| Relay queue entries | 512 | `NodeStore` + `EvictionPolicy` | 65,536/128; bounds rows and per-admission decode work |
| Max stored TTL | expiry clamped to now + 7 days | `AbuseLimits.clamp` in `NodeStore.accept` | peer expiry is not trusted; UI uses 24 h |
| Max hop limit | 16 (lowered); copies with hops > 16 refused | `AbuseLimits.clamp` | UI uses 8; bounds onward spread of one copy |
| DATA frames per link | 64, then the link closes | `BleTransport` + `EncounterBudget` | bounds SQLite admissions per link independently of message size (small DATA frames would otherwise allow ~800 under the 64-KiB receive cap) |
| New relay copies stored per link | 32, then ACK 0 (sender keeps its copy) | `BleTransport` + `EncounterBudget` | one encounter can fill at most 1/16 of the queue entries; copies for this node are exempt |
| New relay copies stored node-wide | 128 per 10 min, all links together | `BleTransport` + `RelayRateLimit` | reconnecting with a rotated BLE address does not reset it; at most 1/4 of the queue per window |
| Dedup / inbox | 256 / 100 | `NodeStore` | unchanged |
| Link receive / send bytes | 65,536 / 65,536 | `BleTransport` | unchanged |
| Outgoing fragment queue | 512 | `BleTransport` | unchanged |
| Fragments before subscription | 64 | `BleTransport` | unchanged |
| Reconnection cooldown | 128 addresses | `PeerCooldown` | expire after 10–13 s, drop oldest at capacity and clear on stop |
| Fragments awaiting SQLite after subscription | 256 | `BleTransport` | the 65,536-byte link receive limit still applies |
| Contact lifetime | 90 s (v2 may close earlier on DONE) | `BleTransport` | unchanged |
| HELLO wait | 8 s | `BleTransport` | unchanged |
| Summaries kept per link | 2 | `BleTransport` | unchanged; each <= 1,024-byte frame, so <= 126 v1 / 253 v2 tokens |
| Reassembly | 8 transfers, 2 per peer, 10 s, 1,024-byte frame, 128 fragments | `Reassembler`, `FragmentCodec` | unchanged |
| DATA transfer | 2 attempts, 15 s ACK timeout, 45 s lifetime | `BoundedTransfer` | unchanged |
| Text | 512 UTF-8 bytes; DEFLATE inflates at most expected+1 bytes | `Message`, `RawDeflate` | unchanged |

Eviction (when the byte or entry cap would be exceeded) is not FIFO. A relayed
copy is **rejected** when the queue is full; relayed copies never evict each other,
because expiry, hops and ID are all chosen by the sender and a flooder would win any
ranking (an earlier draft of this change ranked them; see
research/20261209-abuse-limits/RESULTS.md). Only a message created on this node may
displace relayed copies (soonest expiry, then most hops, then ID). Local origin is an
explicit flag in `local_origin`. For new admissions only `NodeStore.acceptLocal`
sets it. The network path rejects zero-hop copies. On the one-time schema
upgrade from 1 to 2, the store verifies its identity and restores missing flags
for queued zero-hop messages whose source matches this node. Existing flags
survive, including on installations that already have the table. The SQLite
schema version is independent of the negotiated BLE wire version.
A queued body that cannot be decoded stays on disk until expiry and counts
toward both quotas. It is skipped for forwarding and ownership recovery.
Local messages are never evicted. Messages for this node go to the
inbox and never compete for the queue. Clamping changes only local residency and the
onward hop budget of the stored copy; the message ID is unchanged. Trade-off: a flood
that fills the queue blocks new relayed copies until its copies expire (at most
7 days after admission); the per-link and node-wide quotas only slow the filling.

The inbox (messages for this node) keeps the newest 100 entries, each at most
586 encoded bytes (about 58.6 KB), in SQLite and across restarts and reconnects. A
flood addressed to this node can push older inbox entries out; that is not fixed.

Per-link `EncounterBudget` calls run on BleTransport's main-looper
handler. The serial database worker checks and updates `RelayRateLimit` around
a relay admission, even if the link closes before the commit returns.
`RelayRateLimit` is in memory and resets when the app process restarts.

Strict parsing (audited, unchanged): every count/length read from the wire is
checked against the frame size or a constant before allocation. v1/v2 summary
counts must match the frame length (max 65,535, and frames are <= 1,024 bytes after
reassembly); the digest is 18..20 bytes; CAPS/SELECT are exactly 2 bytes; DATA
text length is <= 512 before allocation or inflation; fragment count <= 128 and
index < count; HELLO body exactly 16 bytes; ACK body exactly 17 bytes.
- Native IDs are UUIDs, timestamps are UTC epoch **milliseconds**, and binary hop
  fields are uint8. This differs from the Python simulator's generic strings and
  abstract second-based times. The summary byte format is shared; native DATA is
  a separately versioned wire format. See [PROTOCOL.md](PROTOCOL.md).

The demo does not implement encryption, signatures, trusted contacts, source
authentication, identity-based anti-abuse admission (only the local limits above), end-to-end receipt propagation, battery
measurement or production-grade background operation. UUIDs and compact fingerprints
are not authentication. A nearby malicious participant may lie about inventory
or acknowledgments; see [THREAT_MODEL.md](THREAT_MODEL.md).

## License and platform references

DropNet source is GPL-3.0-or-later, without warranty. The app's **Sorgenti e licenza**
screen includes the full license and repository URL. Kotlin's standard library
is Apache-2.0; its license is also included. The Gradle wrapper is Apache-2.0 and
is a build tool, not DropNet application code.

The platform API references used for this implementation are Android's
[BLE data transfer guide](https://developer.android.com/develop/connectivity/bluetooth/ble/transfer-ble-data),
[GATT server callbacks](https://developer.android.com/reference/android/bluetooth/BluetoothGattServerCallback),
and [build configuration guide](https://developer.android.com/build).

## End-to-end identities and sealed messages (v3, unreleased, after v0.5.0-demo, unverified on phones)

See `docs/SECURITY_DESIGN.md`. Unaudited cryptography; not exercised on physical phones or an
emulator. On first start the app creates an Ed25519 + X25519 identity, wrapped with an Android
Keystore AES-256-GCM key in `noBackupFilesDir` (`allowBackup="false"` is set). "La mia identità"
shows a QR (ZXing core encoder), the copyable `dropnet:1:` code and the safety number. "Aggiungi
contatto" takes a local petname and a pasted code; tapping a contact shows its safety number and
"Coincide: verifica". Only Verified contacts appear in the encrypted composer (max 382 UTF-8
bytes, 24 h, 8 hops). Camera scanning is not implemented (next step: it needs a camera
permission and a decoder without AndroidX).

Sealed copies are offered only on links that negotiated v3 (CAPS bit 3) and are relayed
opaquely under the v0.6 limits. Unverified/unknown senders, bad signatures, padding or
decryption failures are dropped and counted ("Scartati" line). Legacy mode stays available for
v1/v2 tests, labelled NON CIFRATO, and is blocked to and from contacts' routing IDs.
Own plaintext still queued for a routing ID that later became a contact is never sent and is
listed as "NON INVIATO: contatto ora cifrato". Sealed copies addressed to this node are
decrypted at most 16 per link and 64 per 10 minutes node-wide; further copies get ACK 0 before
any decryption (the sender keeps them). Adding a different key under the petname of a contact
that was never verified replaces it (still "In attesa"); only a Verified contact becomes
"CHIAVE CAMBIATA". The "Scartati" line lists discard counters only (plus `clock_reset`);
the clock high-water mark is stored separately.

Run the instrumentation command above to exercise the sealed path through SQLite.
It covers opaque relay, verified delivery, replay, unknown sender, plaintext block
and key change. A mixed schema migration test also checks that a blocked legacy
message stays blocked while the sealed copy retains its local ownership flag.

Release APK size, measured with `ls -l app/build/outputs/apk/release/app-release-unsigned.apk`
after `sh gradlew :app:assembleRelease` (release build type, unsigned, R8 minify enabled):
82,525 bytes before v3, 179,140 bytes with Bouncy Castle + ZXing (2026-12-09), 182,060 bytes
after the 2026-12-16 review fixes. Debug APK sizes are not comparable.
