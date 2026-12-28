<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Architecture of DropNet

[Protocol 4](../protocol/SPEC.md) defines the exchange. Kotlin, Swift and Python
implement a full node. The [C carrier](../carrier/README.md) implements the public
part only. See the [security design](SECURITY_DESIGN.md) for private processing.

## 1. One node, many links

| Source | Role |
|---|---|
| [Android](../android/) | Kotlin core and Android app. BLE and files |
| [Apple](../apple/README.md) | Swift core, links and app. BLE, local TCP and files |
| [Computer](../node/README.md) | Python core, local page and terminal. Files, optional BLE and local TCP. Can run without an identity |
| [Carrier](../carrier/README.md) | C11 core, Linux test driver and experimental Zephyr BLE port |
| [Testbed](../testbed/README.md) | In-process virtual controllers and a separate Android emulator bench |
| [Simulator](../simulator/README.md) | Synthetic networks. The protocol 4 policy study uses the Python encounter engine |

The apps and computer program serialise node changes. Their interfaces send
commands and read snapshots. Each link has its own encounter state. See the
[Python engine](../node/dropnet_node/encounter.py) for an example. The adapter
supplies time, delivers complete frames and asks for the next one when ready.
Storage decisions belong to the node. Transport handoff, a Bluetooth write
response and a neighbour's report of storage are three different events.

## 2. Store

The full nodes use SQLite. Table names vary.

| Records | What they keep |
|---|---|
| Envelopes and remembered ids | Encrypted bytes while carried, expiry, origin here or temporary neighbour label, arrival time and opening state |
| Receipts | Public bytes, expiry and whether the copy was carried here |
| Messages and contacts | Local conversations, send status, cancellation secrets, verification and announced receive keys |
| Private replay records | Sender id and commitment, retained through at least 24 hours after expiry |
| Due confirmations | Unpublished receipts and their scheduled release times |
| Receive keys and settings | Rotation records, clock state and local choices. Key protection depends on the platform |

A send saves the message and envelope together. Receipt admission replaces a
matching copy in one transaction. A successful private delivery records the text,
replay information and any due confirmation together. Opening can be untried,
unsuccessful, held for an unknown sender, waiting for resources or complete.
The node can revisit stored work on restart, verification or recovery of space
or keys. An unreadable database is an error. Replacing it would lose this state.

The clock guard keeps the highest time seen on a rollback of up to 24 hours.
A larger rollback can reset it. Live items expire after the current UTC hour
and at most 192 hours ahead. A meeting compares only the overlap of the two
live ranges. The clock warning needs a difference of at least two hours from
a majority of recent neighbour labels, at least two, over the last 24 hours.
A neighbour cannot set the clock.

A Python carrier on Linux is stricter. It stops exchanges and expiry while the
clock is before the date of its version or over an hour behind the highest saved
time. After 24 hours of running behind, it accepts a clock that is past the
version date, so one wrong jump ahead cannot stop it for good.

### Small carrier

The Zephyr firmware **has never run on hardware**. It handles one link at a time.
At each boot a protected local serial input (UART) must supply trusted Unix time before
Bluetooth starts. Uptime advances that clock. Without time the core skips expiry
and refuses encounters. Unattended restart needs trusted time across power loss.

The 32-envelope build needs **112 KiB** of dedicated data flash, initially
erased, in two banks. The board layout reuses the second image slot. Keep
bootloaders, updates, code and other data out of this space. Flash must support
ordered, durable four-byte writes and 4,096-byte erase pages. A power cut may
interrupt only the current operation. An append commits before ACK 1.
Compaction publishes the replacement bank last.
The board port prepares flash between encounters. If a record will not fit
during a link, it refuses the envelope or skips the receipt. Stop on I/O failure
and check the store before reuse. See the
[flash contract](../carrier/README.md#flash-contract). The Linux driver uses
the 2,048-envelope profile. Its loopback and simulated power cuts cannot establish
the board's timing, wear or recovery.

## 3. What happens to an envelope that arrives

1. An id still known, including one closed by a receipt or awaiting expiry
   cleanup, gets ACK 2. It costs no new admission attempt.
2. An unknown DATA uses an attempt even if refused for expiry, quota or lack
   of space. ACK 0 means refused. ACK 1 requires a successful durable commit.
3. Private opening on an identity node follows the relay decision. The node
   need not wait for the other end to receive the ACK. A live refusal can still
   be tried. The repeat cache and retry queues are bounded. A refused copy can
   disappear on restart. Check liveness again before opening.
4. Only a verified sender's valid message can enter a conversation. A private
   opening or pending confirmation does not change the public inventory, ACK
   or eviction choice. A published receipt can close the copy.

### Limits

| Local policy | Apps and default computer | Computer `--always-on` | Small C build |
|---|---:|---:|---:|
| Envelopes including own | 2,048 | 20,000 | 32 |
| Receipts | 4,096 | 40,000 | 64 |
| Additional ids | 4,096 | 40,000 | 64 |
| Maximum DATA accepted for consideration per link (`room`) | 64 | 256 | 16 |
| Attempts in 10 minutes, total / per label | 512 / 256 | 4,096 / 2,048 | 64 / 32 |
| Shared stores / per-label total after that / ceiling in 10 minutes | 256 / 8 / 512 | 2,048 / 32 / 4,096 | 32 / 4 / 64 |
| New receipts in 10 minutes | 1,024 | 8,192 | 128 |
| Links, total / incoming at most | 3 / 2 | 16 / 12 | 1 / 1 |

Adapters may allow fewer links. The node reserves attempts before HELLO,
rounding room down to a power of two, or zero below four. A link with zero room
can still offer copies and exchange receipts. Unused reservations return by
link end. Individual implementations can return known slots sooner. The
rolling windows span reconnects, and may reset on restart. After the shared
store limit, the per-label allowance includes earlier stores in the same window.
Only committed stores count. See [section 11](../protocol/SPEC.md#11-local-limits-policy).

At capacity, a new copy can displace an old one from the largest group if that
group exceeds the giver's projected share. Otherwise the oldest eligible copy
must be at least two hours old and from a group at least as large as the
giver's current one. Local sends count as a new giver. Own messages are
protected, with at most 200 on the way. A full receipt store can refuse an
unrelated receipt. Prior carriage takes priority. Equal-priority ties and
local releases for refused copies can differ between implementations.
On Android, an id remembered from a displaced receipt alone gives that
receipt no priority when it returns, even after restart. Older records lack
that distinction and can retain priority until expiry. See the
[database upgrade](ANDROID.md#data-and-upgrades).
The small carrier rounds arrival up to a minute, which can extend the
two-hour protection by almost a minute.

## 4. States shown to the user

[Waiting, Travelling, Delivered, Expired and Cancelled](GUIDE.md#what-the-states-mean)
describe outgoing messages. The active total includes Waiting and Travelling.
Only ACK 1 reports a new storage event. A count can include repeated reports
from one neighbour. An ACK arriving at or after expiry cannot increase the
message's copy count. A cancelled send stays cancelled even if a receipt arrives.

## 5. Contacts

A name is a local label. A code binds two public keys. A pending contact needs
[verification](GUIDE.md#adding-a-person). A changed code blocks new sends until
the person confirms the chosen code, even when keeping the earlier one.
While blocked, the person can cancel all outstanding sends to the earlier code
at once. Otherwise the queue remains active. A receipt belongs to the code
used at sealing. A verified replacement invalidates the cached receive key and
withdraws the old contact's unpublished confirmations. Removing a contact
also deletes the conversation and cancels outstanding sends. Replay records
survive both text and contact deletion.

## 6. Interface and links

[Whole-node tests](../protocol/interop/README.md) drive implementations through
adapters. An encounter can move data, finish idle or fail. A receipt sent or
learned, or an envelope reported stored on either side, can count as movement.
An offer change can shorten the next pause. A new private message can notify
the interface without a public change.

- Allow 8 seconds for HELLO, 20 seconds without a complete frame in either
  direction and 90 seconds total on BLE or 300 on TCP. Setup has separate
  deadlines. The Python BLE caller allows 15 seconds for setup and 20 seconds
  in total for setup and its cancellation. Disconnect has a separate five-second
  limit. Frames are 1 to 1,024 bytes.
- Compare inventories using public nonces. A LIST can contain up to 100,000
  tokens. BLE send policy cuts a long list at 10,240 tokens or at a LIST
  frame after 30 seconds. An incomplete comparison can wait for another link.
- Offer up to 256 receipts first, then shuffled envelopes within the other
  side's room. Keep at most four DATA unanswered. Four consecutive refusals
  stop new offers of envelopes on that link. Already queued DATA can still arrive.
- The BLE caller can use commands for intermediate fragments where supported.
  Every frame ends with a confirmed write from the caller. The answering side
  sends notifications. See [links and files](../protocol/SPEC.md#9-links-and-files).

### Files

A `.dropnet` file starts with `DropNet4`, followed by length-prefixed items.
Export shuffles envelopes first, then writes receipts. Import treats the file
as one neighbour outside the rolling windows. The apps and computer inspect
at most **100,000 items** including duplicates, refusals and skipped sizes.
Only successful new stores count toward 4,096 per file (40,000 with
`--always-on`). A damaged tail leaves earlier commits intact. Reimport
starts at byte zero. An unseen suffix may need a smaller file.

- Android accepts picker results with a `content` URI and authority. It copies at
  most 32 MiB. A longer file cut exactly between items can look complete. A
  120-second wait limit cannot stop a provider that holds its I/O thread.
- The Apple app reads up to 46,100,008 bytes and probes for another byte.
  Admission works in steps of up to 16 items, with individual retries after a
  failed batch. Private delivery still commits separately.
- The computer's local page limits uploads to 32 MiB. A terminal command
  using the running program shares that limit. A direct offline import
  reads the stream through the node's item limits.

## 7. Screens

| Area | Purpose |
|---|---|
| Chats | Conversations and unread messages |
| Conversation | Write, choose lifetime, check status and cancel sending |
| Contacts and My code | Add, verify, rename or remove contacts |
| Network | Participation, delivery confirmations, file exchange and diagnostics |

Names and available actions depend on platform and role. A carrier without an
identity has no personal conversations.

## 8. Test report

The shareable preview includes app version, OS name and major version,
role, link states, counters and durations relative to startup. Leave out
names, addresses, text, device model, maker, exact OS build and wall-clock
times. Check the preview before [sharing extracts](../TESTING.md#report).
Event buffers can lose older entries on overflow or restart.

## 9. Design and review requirements

No central server, account, tracking or remote configuration. Keep Android
without Internet permission. Bound external input. Keep keys, tokens and text
out of diagnostics. Check accessibility and translations. Use regression tests
that fail when a protection is removed.

## 10. Whom to call and when

The apps and computer pause after an outgoing encounter, by temporary address.
Allow 10 seconds after movement and 900 seconds after idle (300 when hidden).
New offers since the start can shorten idle to 10 seconds. Consecutive failures
double the delay from 10 to 300 seconds. Add less than three seconds of jitter.
An incoming encounter does not itself impose this outgoing pause.

Apple and Python filter local discovery for `_dropnet._tcp` with TXT `v=4`.
They check resolved addresses against the listening interface and subnet.
Python limits concurrent resolution, forgets announcements after three failed
calls or ten minutes without confirmation, and can replace a silent incoming
connection after two seconds under pressure. An explicit Python `--peer`
accepts private, link-local or loopback addresses and uses the system route.
See the [threat model](THREAT_MODEL.md) and [Android timing](ANDROID.md#radio-timing).

## Where a carrier helps

In the [protocol 4 policy simulation](../simulator/ENERGY_TRIAL.md#local-policy-comparisons),
two groups of ten phones generated 40 messages. They had 40 chances to meet,
with a 20% chance of setup failure independent of late discovery. On average
**14.83%** arrived within an hour.
Replacing two phones with mains-powered writers and adding two carriers that
switched groups every four minutes gave **40.08%**. The carriers brought 60 extra
visits. Across 60 paired runs the gain was 25.25 percentage points (adjusted
95% interval 21.47 to 29.03). Total traffic per delivery rose from 12.1 to 14.6 kB.
With a separate flood and a peer refusing storage, the same change admitted
224 more junk copies on average (189 to 260), including relays.

Separate exploratory comparisons used 30 paired runs each.

| Change, clean traffic | Gain in delivery points and adjusted 95% interval |
|---|---:|
| Two mains writers alone versus phones, medium density, 20% failure | +0.83 (−2.83 to 4.49) |
| Two mains writers and two fixed carriers versus phones, sparse, 20% | +14.17 (7.85 to 20.49) |
| Moving versus fixed carriers, same visitors and power, sparse, 20% | +11.83 (7.47 to 16.20) |
| Same movement comparison, sparse, 50% | +4.17 (−0.23 to 8.56) |

At 20% failure, movement helped connect groups. The results for mains writers
alone and for movement at the higher failure rate are inconclusive. The model fixes total
estimated radio energy at 148.608 J per hour and uses 20,000 slots on the
powered nodes. It does not evaluate the 32-slot firmware. Intervals describe
variation across seeds. Discovery, contention, operating-system scheduling,
storage, cryptography and battery use can differ substantially outside the
model. These results do not justify changing client defaults.
