<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Threat model

The Android demos through v0.5.0-demo use plaintext. The unreleased
**0.7.0-dev** uses [protocol 4](SECURITY_DESIGN.md) for encrypted messages.
It awaits independent review. Use invented content. Do not rely on DropNet
for sensitive communication, anonymous participation, public alerts or emergencies.

## Assets and boundaries

Protect message contents, identities, contacts, stored copies, availability,
battery and the user's choice to stop participating. Who meets whom and who
writes to whom can also matter.

Anyone can be a neighbour. Treat discovery, clocks, frames, envelopes,
receipts, files and contact codes as untrusted. A successful encounter does
not authenticate a device. A verified contact identifies a checked key.
It cannot establish a person's identity or the truth of a statement.
The local operating system, storage and software with access to private data
must be trusted. A file provider can see exported ciphertext and metadata.

## Implemented containment

- Protocol 4 rejects other link versions without falling back to plaintext.
  Parsers check lengths, counters, continuations and frame order. A malformed
  or unsolicited ACK can end the link. DATA merely queued for transmission
  does not yet justify an ACK. Handoff to a transport proves no delivery.
  A Bluetooth write response is separate from the protocol's storage ACK.
- [Limits](ARCHITECTURE.md#limits) cover link time, attempts, successful
  storage, receipts and simultaneous links. A known id uses no new attempt.
  An unknown refusal still uses one. Rolling windows span links while a node
  runs. Failed transactions do not earn a storage acknowledgement. Local
  sends cannot evict other local sends.
- [File readers](ARCHITECTURE.md#files) bound item inspection independently
  of new stores. Earlier commits can survive a damaged tail or an interrupted
  import. Android restricts the picker to content providers. A provider can
  still stall, and a clipped file can look complete. Reimport can repeat
  costly refusals without reaching the end.
- [Private opening](SECURITY_DESIGN.md#opening-once) checks signatures against
  verified contacts. A node can retry held copies after verification. A separate
  replay record survives deletion of a chat. Receipt withdrawal relies on
  committed state, including on upgrade and restart.
- The [C carrier](../carrier/README.md) has no identity or message keys.
  It commits a flash record before reporting storage. Checksums and bank
  selection help detect damage and recover from interrupted operations under
  the [flash contract](../carrier/README.md#flash-contract).

### Local computer controls

The Python control page listens on IPv4 loopback (`127.0.0.1`), separate from
the optional local network link. A browser launch ticket is single-use and
valid for at most ten minutes. The page clears the launch fragment before
asynchronous work. Requests use Host and origin checks, a session cookie and a
random path. Session checks after reads and between import batches help
stop stale work. Ending a session interrupts its streams and uploads. Erase
blocks conflicting access while replacing the node. Earlier committed batches
can remain after an interrupted import.

The page and terminal check the contact key shown for a send. Older local
callers can omit this extra check. Read status uses the displayed rows so
a late opening need not mark an unseen message read. The terminal checks
ownership and private permissions on POSIX data folders and creates new
exports exclusively. Parent directories and Windows access controls still
matter. Loopback does not protect against a compromised browser or software
running under the same account.

## Explicitly absent protections

**Anonymity and secrecy of encounters.** The exchange has no protocol-level
link encryption or authentication. There is no cover traffic. The fixed BLE
service, local DNS-SD type, network addresses and host names can reveal
participation. A listener can observe timing, size class, expiry, repeated
bytes and receipt matches. HELLO exposes an hour, inventory size class,
room and a digest. The nonces are public. A candidate inventory can be
compared and a neighbour can ask about particular copies. A rotating address,
randomised expiry, shuffling and delayed receipts cannot prevent correlation.
A Bluetooth address can also stay fixed. BlueZ defaults to address privacy off
in its [sample configuration](https://raw.githubusercontent.com/bluez/bluez/master/src/main.conf).
See the [Linux options](../node/README.md#address-privacy-and-incoming-calls).
A continuous observer may infer when a device writes or receives. Storage replies
are independent of private opening, but timing can still vary.

**Protection from a wrong contact.** A substituted code can pin the wrong
keys. [Check both codes](GUIDE.md#adding-a-person). A changed code blocks
new sends until explicit confirmation, even when the earlier code returns
by paste or in-person scan. Even after local cancellation,
earlier copies may still reach whoever holds the old keys.

**Compromise, revocation and erasure.** An unlocked or compromised endpoint
can expose conversations and let someone write in the owner's name. A copied
signing key permits impersonation and announcements of a new receive key.
A stolen permanent encryption key opens copies sealed to it and can expose
their receipt secrets. [Weekly keys](SECURITY_DESIGN.md#weekly-receive-keys)
provide neither full forward secrecy nor recovery after compromise. Replace
the identity and tell contacts by another route. There is no central
revocation or remote erase. A recipient can show the signature to others.
There is no deniability or post-quantum protection.

**Local traces.** DropNet does not encrypt the chat database itself. Python
also stores unencrypted private key files. Key storage and SQLite do not
share an atomic commit. An interruption can leave orphaned secrets. Recent
neighbour labels, times, diagnostic events and counters can persist locally.
Even relative times and counts in a shared report can identify an encounter.
Review the preview before sharing. Operating-system
logs, browser history, clipboards, screenshots, backups, database journals,
old flash pages and exported files can retain information after deletion.
A flash checksum does not authenticate storage against tampering.

**Delivery and replay.** Neighbours can lie about storage, withhold copies,
or never meet a useful peer. A matching receipt normally signals opening
for an uncancelled message. Anyone holding the secret can produce it,
including the sender. A [confirmation](SECURITY_DESIGN.md#confirming-and-cancelling)
can be delayed, lost or disabled. Removing a contact, accepting a replacement
or switching confirmations off can withdraw unpublished confirmations only.
A crash before saving can undo a preference change. Expiry leaves arrival
uncertain. Eviction can permit another transfer. Restoring old state, losing
replay records or using an incorrect clock can allow repeated display.

**Floods and occupied links.** Publicly valid junk can fill stores or consume
opening work across many keys. Labels can rotate or represent several
neighbours. Process restarts can clear quotas. A peer can occupy incoming
slots, force repeated comparisons or monopolise a small carrier's single
link. Bounded attempts cannot guarantee space, airtime, CPU, flash lifetime
or energy for a particular sender. Jamming can stop communication entirely.
A flood can [displace every earlier carried copy](STORE_PROTECTION.md)
while locally written ones stay available for retry. A neighbour that
recognises the load may infer local authorship from the surviving offers,
including their number, sizes and expiry hours. Random offer order does
not hide this difference. Other arrivals can weaken the inference.
Even useful extra contacts can [spread more junk](ARCHITECTURE.md#where-a-carrier-helps).

**Trusted time.** Bad clocks can expire copies early, retain them too long
or delay key deletion. Neighbour time restricts comparison on a link and
can trigger a warning. Two misleading labels can suffice. A peer never
sets local time. The board needs a protected time source on each boot.
Uptime cannot recover time spent powered off. Clock drift, wear, a stalled
erase and interrupted writes outside the assumed flash behaviour remain risks.
On the board a full receive queue ends the encounter. A missing callback
or a controller fault can stall shutdown. The firmware has never run on hardware.

**Discovery and background work.** A local announcement can be forged even
with the correct version. Checking the subnet and interface cannot authenticate
a neighbour. Explicit peers use the system route. A tunnel or shared network
can change who is reachable. Linux BlueZ before **5.69** can send notifications
including metadata and encrypted envelopes to other subscribers. Disable BLE
if that exposure is unacceptable. Old Bluetooth stacks can hide prepared writes
from the application or keep connection records.

Fresh scan sessions and bounded setup waits cannot guarantee recovery from a
busy controller, an unresponsive backend or a delayed callback. Android to
Linux service discovery remains unresolved. Linux retries refused scans with
fresh sessions after 5, 10, 20, 40 and then 60 seconds. If the client rejects
a detected BlueZ version below 5.55, incoming service may still work.
[Android](ANDROID.md) rechecks participation before acting on background
scan results. Permission changes, power restrictions or job quotas can prevent
a call. The [Apple app](../apple/README.md) checks restored work against
consent and the scan filter. Ordinary background operation can slow or hide
discovery. Queued work, scheduling and relaunch remain under operating-system
control.

## What the evidence can show

Vectors, loopback, simulated cuts and virtual Bluetooth check specific cases.
They cannot establish radio range, timely discovery, screen-off operation,
flash endurance, battery life or delivery probability. Keep
[simulations](../simulator/README.md) separate from implementation checks.
The [security design](SECURITY_DESIGN.md) still needs external review.
[Report security concerns privately](../SECURITY.md).
