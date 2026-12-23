<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Threat model

The released versions (v0.4.0-demo, v0.5.0-demo) carry **plaintext only**. The unreleased
development version adds sealed messages (wire v3): content is encrypted to a verified
contact and authenticated, see [SECURITY_DESIGN.md](SECURITY_DESIGN.md). That cryptography has
had **no external review**, and no radio behaviour has been validated on real devices. Do not
use DropNet for private communications, sensitive locations, verified public alerts or
emergency dependence.

## Assets and boundaries

Relevant assets are message contents and metadata, stored queue/dedup state,
device availability, radio/battery budget and the user's ability to stop the
experiment. The trust boundary is the BLE peer: received bytes, UUIDs, summaries,
timestamps, hop counts and acknowledgments are untrusted input. A device being
nearby or completing a GATT operation does not authenticate its owner.

The app's local test controls and JVM tests establish protocol behavior under
declared inputs. They do not establish that an arbitrary remote peer follows the
rules or that an operating system keeps the process alive.

## Implemented containment

- Fixed versions, strict field/length checks and UTF-8 validation reject malformed
  messages. UUID identifiers and bounded text avoid unbounded identifier/text
  allocations in the DATA format.
- Message expiry, hop bounds, local storage quotas and retained dedup state limit
  cooperative forwarding. These are local rules; an attacker can lie about them.
- Fragment size/count, total assembled size, simultaneous incomplete transfers,
  per-peer assemblies and first-fragment timeouts bound reassembly memory.
  Duplicate fragments cannot indefinitely extend an assembly's lifetime.
- Retries are finite. A missing summary causes ordinary forwarding rather than
  blocking every DATA transfer. Missing ACKs do not permit unbounded retransmission
  within one contact.
- Protocol parsers do not execute remote code or deserialize arbitrary objects.

These controls reduce particular accidental failures and some resource-amplifying
inputs. They are not a proof against denial of service. An attacker can repeatedly
occupy the allowed quota, reconnect under new transport identities, send valid
garbage or force the device to do bounded work many times.

## Explicitly absent protections

**Confidentiality:** sealed (v3) text is readable only by the verified contact it was written
for. Plaintext (v1/v2) DATA is readable by every relay and observer; release builds no longer
offer to write it, but still relay the plaintext copies of released versions.

**Authentication and integrity:** sealed messages are signed; expiry and hop limit are covered by
that signature, the hop count is not. Everything else is unauthenticated: plaintext messages,
HELLO, summaries and ACKs. A peer can forge plaintext, claim to possess a message to suppress its
forwarding, or acknowledge a copy and then drop it. "Taken by a neighbour" is therefore never a
receipt, and is not proof that anybody will carry the message.

**Privacy and unlinkability:** a sealed copy shows its destination routing ID, which is stable:
an observer can tell that two messages are for the same person, and recognise that person after
learning their contact code. Creation time, lifetime, hop count and size class are visible too.
HELLO carries a new random ID on every link (test builds show their permanent plaintext ID to
v1/v2 peers). Own messages start from a random hop count and leave mixed with relayed copies, and
a recipient answers like any relay; these measures make a single encounter less telling, and do
not provide anonymity. A neighbour that follows a phone through several encounters can still
notice which messages first appeared there, or that it never offers the messages addressed to it.
Salted inventory fingerprints are comparison tokens, not encryption: whoever knows a message ID
can test whether a phone has seen it. Advertising reveals that DropNet is running nearby.

**Sybil and flood resistance:** no admission authority, anti-Sybil mechanism or
per-human fairness rule exists. Storage is shared fairly among neighbour *addresses*: one address
cannot fill a phone or use up the admission budget for the others, but a device that keeps
changing address counts as many neighbours. Local quotas do not prevent many cooperating or
spoofed peers from using radio time, storage or battery.

**Exactly-once delivery forever:** deduplication is bounded by retention and
expiry. If a live ID is evicted and later reappears, it can be accepted again.
Same-ID conflicting contents are not protected by a signed content commitment.

**Clock trust:** expiry uses each phone's wall clock. Clock errors or deliberate
timestamp manipulation can change acceptance. Monotonic local assembly/retry
timers avoid ordinary wall-clock jumps but do not make remote time trustworthy.

**Availability and radio behavior:** a working APK, JVM test or local self-test
does not prove background execution, discovery, BLE role support, usable range,
delivery probability or energy consumption. Disconnected populations still need
a physical sequence of participating nodes to transport messages.

## Before private or public-safety use

Define authenticated identities and offline key exchange, choose established
end-to-end encryption/signature protocols and maintained cryptographic libraries,
and obtain an independent review. Do not invent an encryption scheme in this
prototype. Public alert authenticity must be distinguished from whether an alert
is true; signatures alone would not establish the truth of a report.

Run real-device tests with explicit consent and synthetic content first: relay
restart with the source absent, partial-transfer interruption, lost ACK, repeated
contacts, clock skew, storage exhaustion, screen-off/background behavior and
measured traffic/energy. Publish failures as well as successes and identify the
tested devices/OS versions. Findings from the synthetic simulator must remain
separate from those measurements.

Keep user start/stop control clear and collect only the diagnostics needed for
the experiment. An authenticated, encrypted design and physical tests would still
need further abuse, privacy and reliability evaluation before safety claims.
