<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# A small carrier for protocol 4

This program keeps encrypted envelopes, offers them to nearby peers and passes
on receipts. It can start or answer an encounter. It has no DropNet identity,
contacts, signing keys or decryption keys. It cannot open a message, write one,
check who sent it or issue a delivery receipt.

The **C core has been tested on Linux** with memory and loopback TCP.
An earlier copy of the prototype firmware compiled and linked on Zephyr 3.7.2.
Later firmware changes still need a build. **No board execution.** Bluetooth
compatibility, battery life, flash endurance and timing on a microcontroller
remain unverified.

The public [protocol](../protocol/SPEC.md) is unchanged. Anyone nearby can
observe participation, timing and repeated items. A carrier checks the public
tag, length and expiry of an envelope. It cannot verify a hidden token on
arrival. When a receipt comes, the carrier hashes its token to reconstruct
the commitment and uses the expiry and body hash to recompute the full
envelope id. Only that id can close a copy. Cancellation looks the same as
delivery. Junk with valid public fields can still take space.

## Try it on Linux

Run these commands from the repository root with GNU Make, GCC, Python 3.10+
and binutils. The fuzz target also needs GCC's matching ASan and UBSan runtimes.

```sh
make -C carrier
make -C carrier test
make -C carrier fuzz
make -C carrier sizes
```

* `test` runs the store, clock, encounter, fragmentation, power loss and capacity
  tests, the radio scheduling and disconnect logic with a simulated clock, and
  the differential test below. It reads the 11 [shared vector files](../protocol/vectors/README.md)
  that apply to a carrier. The fixture build supplies the specified nonces,
  limits and offer order. The normal build uses fresh randomness.
* `differential` compares 10,000 synthetic frames and 10,002 files against the
  Python node, including canonical frames and the items before a damaged
  suffix. Run `make -C carrier differential` to build and run it alone.
  Then use `python3 -B carrier/tests/differential.py 42` to change the seed.
* `fuzz` runs the small profile under both sanitizers, then tries 30,000 inputs,
  3,000 encounters on one store with power cuts and restarts, and 3,000 damaged
  flash images.
  Use `carrier/build/sanitize 42` to change the seed.
* `sizes` rebuilds all three profiles and reports structure and executable sizes.

For the loopback exchange, prepare the [Python dependencies](../node/README.md)
and [Kotlin class path](../protocol/interop/README.md) with a suitable JDK.
Use a checkout path without spaces.

```sh
(cd android && sh gradlew --no-daemon :core:interopClasspath)
make -C carrier interop
```

This runs the existing three-party, cancellation and file scenarios and one
where the endpoints never meet directly. In that last scenario Python sends
to C, Kotlin opens the message and the published receipt travels back through
C. The test restarts C after storing the envelope and again after replacing
it with the receipt.

`python3 carrier/host/interop.py FOLDER` takes an existing private directory.
It loads `build/host.so`, keeps one flash image there and speaks the
[JSON line protocol](../protocol/interop/README.md). It implements `listen`,
`connect`, `settle`, `overview`, `maintain`, `wall`, `advance`, `export` and
`import`. It accepts one link at a time and counts all loopback encounters
as one neighbour across reconnects. There are no identity commands,
counters, warning display or scheduler. The clock warning is always false
and `maintain` returns a null next time. Python handles the test interface and
socket. C decides what to store, forward and acknowledge.

## Memory and limits

Compile every C file with the same `-DDN_CAP=32`, `256` or `2048`. The
default is 32. The Linux driver uses 2,048. Use a separate blank partition
for each profile. There is no migration between profiles.

Bytes measured on 64-bit Linux with GCC 16.2.1 and `-Os` follow. RAM is the
sum of one store, one link and one receive buffer. The last column is the
host executable's `size` text field including the size probe and runtime
overhead. These numbers exclude the Zephyr port.

| Envelopes | Store RAM | Link RAM | Receive RAM | Total RAM | Data flash | Host text |
|---:|---:|---:|---:|---:|---:|---:|
| 32 | 8,952 | 2,664 | 1,040 | 12,656 | 114,688 | 15,866 |
| 256 | 63,608 | 17,832 | 1,040 | 82,480 | 860,160 | 15,916 |
| 2,048 | 386,168 | 136,104 | 1,040 | 523,312 | 6,864,896 | 15,916 |

Budget separately for stack, alignment, drivers, the OS, Bluetooth and transmit
buffers. The port queues eight events of about 1,040 bytes each and reserves
1,536 bytes for outgoing data. It targets only the 32 profile. The 256 profile
leaves little space for code in 1 MiB. The largest needs more RAM and flash
than this target has.

[Compile-time settings](core/carrier.h) reserve two receipt slots and two
remembered ids per envelope. Bodies stay in flash. The checker scans up to
100,000 incoming tokens in sorted order. Each match frees a local token
field for the matching position. The checker generates one MISSING frame at
a time and the lister applies each frame as it arrives. Our own Bluetooth list
stops at 10,240 or after 30 seconds. A full store trades CPU for RAM by
counting neighbours with repeated scans during eviction.

| Capacity | Maximum room | Attempts, total / neighbour | Shared stores | Per neighbour after shared limit | Overall ceiling | New receipts |
|---:|---:|---:|---:|---:|---:|---:|
| 32 | 16 | 64 / 32 | 32 | 4 | 64 | 128 |
| 256 or 2,048 | 64 | 512 / 256 | 256 | 8 | 512 | 1,024 |

The limits after room apply to rolling ten-minute windows. Reconnecting
preserves the counts. Restarting clears them. Each neighbour's share counts
earlier stores in that window. The port uses a short hash of the current
Bluetooth address with a fresh salt per boot. Address changes or restarts
can split a neighbour across labels. The global limits still apply.
Eviction follows section 11, rounding arrival up to the next minute for the
two-hour protection. Receipts for previously carried copies have priority.

## Supplying a clock

A live item expires after the current UTC hour and at most 192 hours ahead.
HELLO is unauthenticated. A peer can change addresses, so even many apparently
independent readings cannot establish time. The remote hour only limits what
the two inventories compare on that link. It never advances, stops or sets the
local clock, changes a quota or triggers deletion.

At each boot the prototype waits for a trusted local UART to supply current
Unix seconds as ten decimal digits and a newline, before enabling Bluetooth.
The input must be physically protected and accurate. Uptime including sleep
advances that anchor. If time is unavailable the core refuses new encounters
and skips expiry. It keeps a high-water mark in RAM during a run. A wrong
local anchor or excessive drift can still lose or retain items. A board that
must restart unattended needs a trusted clock that survives power loss.
There is no way to infer time spent powered off from the stored data.

## Porting the core

[The C11 interface](core/carrier.h) has no heap or operating system calls.
Provide cryptographically random bytes, monotonic milliseconds, trusted UTC
milliseconds (zero when unavailable) and synchronous read, write and erase
callbacks. Use one owner for all calls.

1. Mount with `dn_mount`. Call `dn_expire` between encounters. On a port
   with slow erases, also call `dn_prepare` before the first encounter and
   between encounters. Stop on failure. Do not import files or modify the
   store from another task during a link.
2. On subscription start one `dn_link` with `dn_start`. Reset the transmit
   sequence and clear the `dn_joiner`. Pass complete frames from `dn_join`
   to `dn_receive`. A negative join result ends the connection.
3. When ready to transmit, use `dn_poll`. Split each frame with `dn_split`
   using MTU minus three. Call `dn_sent` only after the whole frame has been
   handed over, including the last write response on the central.
4. Call `dn_tick` while idle. Stop on any status other than `DN_ACTIVE`.
   Follow the close rules in section 9. On an I/O fault stop and remount
   before accepting more work.

### Flash contract

Use dedicated storage erased to 0xff, with four-byte writes and 4,096-byte
erase pages. Successful operations must be durable and ordered. A cut may
interrupt the current operation but must leave earlier writes and the other
bank intact. Begin with erased storage. Never reformat on a mount error.

One append records an admission and any replacement. A truncated SHA-256
checksum covers it and a final four-byte write commits it before ACK 1.
Mount replays the latest published bank. A torn tail forces a fresh bank
before another append. A damaged committed record, or data beyond the reach
of one interrupted write, makes the mount fail. Every load recomputes the id,
so changed bytes are never forwarded and stop the store instead. When space runs out, the core erases the other bank,
copies live slots and commits its higher generation last. Successive erases
alternate between banks, with no fixed counter page. Each bank holds a
32-byte header, up to 1,052 bytes per envelope, 92 per receipt and 52 per
remembered id, plus 25% log space rounded up to whole pages.

By default the next append can compact during a link. Calling `dn_prepare`
switches to erasing only in that call until the next mount. The Zephyr port
uses this mode. When fewer than `DN_ROOM` large DATA records fit (16 on
the board), preparation compacts if it can reclaim at least four such
records. This avoids repeatedly copying a nearly full bank of live items.
It always compacts if even one large record would no longer fit.
During a link an envelope that cannot fit gets ACK 0 and a receipt that
cannot fit is ignored. Smaller records may still fit. Compaction rewrites
retained items. Heavy use still wears out flash. The checksum detects
accidental damage only. Expiry and receipt replacement are logical deletions.
Old bytes can remain until erase.

## Zephyr prototype

The source targets [Zephyr 3.7 LTS](https://docs.zephyrproject.org/3.7.0/boards/nordic/nrf52840dk/doc/index.html)
with central and peripheral enabled and one connection slot. It alternates
two seconds of active scanning (30 ms in every 60 ms) and six seconds of connectable advertising
at 250–300 ms intervals, with a random one to three seconds idle between
phases. Connections interrupt that schedule. After an outgoing attempt the
scanner skips that neighbour for 30 seconds, restarting the pause at the
end of a connection. Incoming connections remain possible. A table in RAM
holds 16 salted labels and deadlines (192 bytes), replacing the earliest
deadline first. Address changes and hash collisions can affect the pause.
The advertisement contains the service UUID. Pairing is refused.

The Bluetooth receive workqueue joins fragments before queuing complete
frames for the main thread. If the eight-event queue fills, the next event
is dropped without blocking and the main thread ends the encounter. Pending
events are discarded on close. Committed copies survive even if their ACKs
did not leave. A peripheral gives the caller five seconds to close the link.
The disconnect request, retries and callback then share a five-second deadline.
If the callback never arrives, the carrier stops until restart to keep old
callbacks away from new transfers. These timings are unmeasured. The port asks
for a four-second supervision timeout in both roles and allows up to 251
data octets per link layer packet. Actual parameters depend on the peer.
Stack margins, queue pressure and flash scheduling remain unverified.

We chose Zephyr for its [support window](https://docs.zephyrproject.org/latest/releases/index.html),
the small profile's fit in internal memory and the [documented radio current](https://docs.nordicsemi.com/r/bundle/ps_nrf52840/page/radio.html?section=register.PCNF1).
[ESP-IDF with NimBLE](https://github.com/espressif/esp-idf/blob/master/examples/bluetooth/nimble/power_save/README.md)
also supports both roles. Its sleep current depends on the clock source.
Neither set of figures predicts energy use for a complete encounter.

This is a standalone layout. The [overlay](zephyr/app.overlay) replaces the
unused second image slot with a 112 KiB store at 0x82000. The image must
fit below it. Do not combine this layout with an update slot, bootloader
or existing data in those ranges.

In a configured Zephyr 3.7 workspace with its SDK and west environment active,
run from the repository root to check the build and size reports.

```sh
west build -p always -b nrf52840dk/nrf52840 -s "$PWD/carrier/zephyr" -d "$PWD/carrier/build/zephyr"
west build -d "$PWD/carrier/build/zephyr" -t ram_report
west build -d "$PWD/carrier/build/zephyr" -t rom_report
```

## Licence

The carrier code is [GPL-3.0-or-later](../LICENSE). The small SHA-256 in
[core/sha256.c](core/sha256.c) is original code implementing sections 4–6 of
[FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final). No third-party
hash implementation is bundled. Zephyr and its modules have their own licences.
