<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Threat model

The released versions (v0.4.0-demo, v0.5.0-demo) carry **plaintext only**. The unreleased 0.7.0-dev
carries encrypted messages only, described in [SECURITY_DESIGN.md](SECURITY_DESIGN.md). Its
design and code await **independent security review**. Do not
use DropNet for private communications, sensitive locations, verified public alerts or emergency
dependence.

## Assets and boundaries

Relevant assets are message contents, who writes to whom, keys and contacts, the stored queue, device
availability, radio and battery budget and the user's ability to stop taking part.

Everything that comes from outside is untrusted: frames and values from a neighbour, envelopes,
receipts, files, contact codes, clocks of other devices. A device that is nearby or completes an exchange
is not thereby authenticated: **anyone can be a neighbour**. Devices you have not verified are strangers,
including most of those that carry your messages.

## Implemented containment

- Parsers reject wrong lengths, unknown versions and values out of range. Contact codes with weak or
  non-canonical keys are refused.
- Messages are encrypted and signed. The app shows messages only from verified contacts.
- Expiry of at most 8 days, limits on stored envelopes and receipts, on new envelopes in a time window,
  on each neighbour’s share, admission attempts, simultaneous links and file imports
  ([SPEC section 11](../protocol/SPEC.md#11-local-limits-policy)). Windows span links in a running node.
  A restart can clear them. One accepted attempt can require work with several keys. File imports have
  separate limits. Own messages on the way are protected from relay eviction.
- A link closes on a malformed or unexpected frame, and after fixed time limits.
- A database that cannot be opened is reported and not replaced.

These limits reduce accidents and some attacks. They are not a proof against denial of service.

## Explicitly absent protections

**Anonymity.** DropNet does not provide it. Anyone nearby can see that a device takes part and can ask
whether it knows a given envelope, so a device can be recognised by what it carries. A neighbour can
notice which envelopes or receipts it saw first at which device. Someone who follows a device
continuously can learn when it writes and receives. On a local network the host name may identify it.
The fixed BLE service UUID and local DNS-SD service identify the protocol. Radio addresses, network
addresses and host names can link encounters. Rotating a radio address leaves the timing, size class,
expiry and identical forwarded bytes visible. The random expiry offset only blurs the creation time.

**Secrecy of the meeting.** The exchange between two devices is not encrypted. A listener nearby sees what
the public exchange, including the hour, size estimates and room. Nonces change comparisons across
links, but are public. A party with a candidate inventory can compare its digest. Receipts match
specific envelopes. Scheduling and processing times can vary even when ACK values stay independent
of private opening.

**Negotiation and replay.** Protocol 4 rejects other link versions and has no plaintext fallback.
HELLO and discovery announcements are unauthenticated. Optional extensions cannot rely on them for
downgrade protection. Stored IDs suppress repeat transfers while retained. The private sender and
commitment record suppresses repeat display through expiry plus 24 hours. Eviction can allow a new
transfer. Lost state, restoring an old database or clock errors can defeat these safeguards.

**A compromised or unlocked device.** It reveals its messages, contacts and keys, and whoever holds it can
write in the owner's name. Whoever has copied only the signing key can also read what is written to the owner
from then on, by announcing a receive key of their own. The stored texts are not encrypted by DropNet. The Python
program also stores unencrypted key files accessible to other programs running as the same user. There is no remote deletion and no key revocation: other people have to remove the old
contact.

**Full forward secrecy.** Weekly receive keys limit what a stolen key opens, only
[in some cases](SECURITY_DESIGN.md#weekly-receive-keys).

**Deniability.** The signature lets a recipient prove to others who wrote a message.

**A future quantum computer.** X25519 does not resist it.

**Delivery.** Nobody guarantees it. A neighbour can claim to have stored a message and drop it: "Travelling ·
taken by N" proves nothing about the future. A neighbour that keeps envelopes to itself cannot be told
from one that meets nobody. "Delivered" means that a matching receipt returned for an uncancelled
message. Normally the recipient device opened it. The sender also knows the secret, and disclosure of
that secret permits the same signal. A receipt proves neither who published it nor that a person read
the message. Missing receipts do not rule out delivery. Removing a contact or briefly disabling
confirmations may leave a pending receipt on some platforms. Keep confirmations disabled to suppress it.

**Floods and many identities.** Anyone can create envelopes and receipts that mean nothing. There is no
admission authority and no rule per person. Addresses can change or be shared. A busy peer can consume
shared budgets and crowd out legitimate messages. Neither airtime nor battery use has a hard bound. Radio jamming is
not addressed.

**Places for links.** A phone keeps three links at a time, two of them at most started by others. Somebody
nearby with a few devices, or with many addresses on the same Wi-Fi network, can occupy those two and make
this device miss the neighbours who call it. One place is always kept for the calls it makes itself.

**Hiding by constant traffic.** DropNet sends nothing to cover the moments in which a message is written or
received.

**Clock trust.** Expiry depends on each device's clock. A wrong or manipulated clock can drop messages
early or refuse them. DropNet keeps the highest time seen within bounds and warns when several neighbours
differ; it never takes a neighbour's time. Two strangers who lie about the hour are enough to make the warning
appear, so it only says that others have a different time.

**Wrong or swapped contact code.** Pasting or scanning the wrong code pins the wrong key. Only the in-person
scan or the comparison of the safety number protects against this.

**Who the person is, and whether it is true.** A verified contact is a key that you checked. A signature does
not say that a statement is true.

**Availability and radio behaviour.** Tests on a computer, an emulator or a virtual radio do not show
background operation, discovery, range, delivery probability or energy use. In ordinary background operation iOS restricts discovery
and can slow scanning. Test optional Live Activity builds separately. People who never meet, and
have no chain of devices between them, cannot communicate.

## Before private or public-safety use

Obtain an independent review of the design and the code. Run real-device tests with consent and synthetic
content ([TESTING.md](../TESTING.md)), including relaying with the sender away, interrupted transfers,
repeated meetings, wrong clocks, full storage, screen off and measured traffic and energy. Publish
failures as well as successes and give device roles and system versions without identifying details. Keep results of the
[simulator](../simulator/README.md) separate from those measurements. Even after that, safety use would
need further work on abuse, privacy and reliability.
