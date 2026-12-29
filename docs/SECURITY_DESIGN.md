<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security design of protocol 4

**The design and code await independent security review.** Use invented messages.
The [specification](../protocol/SPEC.md) defines the bytes. The
[threat model](THREAT_MODEL.md) describes the limits.

The aim is to let strangers carry encrypted messages without giving them the
text or a public sender or recipient id. The recipient checks which verified
contact signed the message. These aims depend on correct contact verification,
protected endpoints, working randomness and intact local state.

## Keys and contacts

A 96-character `dropnet:1:` code contains the public Ed25519 signing key and
the independent permanent X25519 encryption key. The safety number encodes a
fingerprint of both keys in 13 groups of four characters. The contact id uses
the first 16 bytes of that fingerprint. Names are local labels.

Codes must round-trip in canonical form. The implementations reject invalid
public keys as specified in [section 2](../protocol/SPEC.md#2-identity-and-contacts-codes-and-safety-numbers-as-in-the-development-version).
The full nodes use libraries for cryptographic primitives and project code for some
checks, including [Swift](../apple/DropNetCore/Sources/DropNetCore/PublicKeyCheck.swift)
and [Python](../node/dropnet_node/ed25519_check.py). The keyless C carrier has
its own [SHA-256 implementation](../carrier/core/sha256.c) for public data.

Both people [verify the code](GUIDE.md#adding-a-person) independently. Confirmed
in-person scanning or a full comparison over a trusted channel pins the key.
Pasting alone cannot verify a new contact or clear a changed-key warning.
New sends stay blocked until the user explicitly confirms a code, including
a return to the previous one by paste or in-person scan. Accepting a replacement clears the old receive
key. Messages already sealed for the earlier code can still travel. While
blocked, the sender can cancel all outstanding sends to that code together.
Copies handed over earlier may still arrive there. A matching receipt applies
to the original message and says nothing about the replacement device.

### Where the keys are

| Platform | Identity and receive keys |
|---|---|
| Android | Files in `noBackupFilesDir`, protected with AES-GCM using Android Keystore keys |
| iOS, iPadOS and eligible Mac builds | Device-only data protection Keychain, after first unlock, without synchronisation |
| Mac without data protection Keychain access | Login keychain fallback |
| Python program with an identity | Unencrypted files protected by operating system access controls |
| Identity-free Python and [C carriers](../carrier/README.md) | No private message keys |

The full nodes use SQLite without extra database encryption by DropNet.
A copy may expose texts, contacts, pending confirmations and outgoing cancellation
secrets, even without the identity keys. An unreadable identity requires attention.
There is no supported account recovery or identity transfer. Test drivers do not
establish how system key storage behaves.

## What happens to a message

### Writing

A sender chooses a fresh nonzero 16-byte secret. Its commitment goes on the
envelope. A requested receipt puts the secret inside the encrypted message.
A message requesting none uses a zero token inside and still retains the
secret locally for cancellation.

The Ed25519 signature covers the public header, the permanent recipient
fingerprint and the message fields, including sender id, type, creation time,
token, extensions and body. Text is 1 to 800 bytes of strict UTF-8. Senders
trim outer whitespace and can differ on unusual characters. The
[lifetime](GUIDE.md#writing) includes a random offset and rounds up to an hour.

The signed message is padded and sealed using HPKE Base with X25519,
HKDF-SHA-256 and ChaCha20-Poly1305. Base mode alone provides no sender
authentication. The recipient needs the signature and the pinned signing key.

### Carrying

Each envelope is **501 or 1,013 bytes**. Its public header includes the format,
commitment and expiry hour. All copies are identical. A carrier can check
public fields and lifetime without identifying the recipient. There is no
public creation time, hop count or address. This costs opening work on every
node with an identity and still permits [correlation](THREAT_MODEL.md#explicitly-absent-protections).

The [encounter](ARCHITECTURE.md#3-what-happens-to-an-envelope-that-arrives)
reserves admission attempts and separates private work from relay decisions.
A retained id gets ACK 2 even if already expired. It costs no attempt.
The link holds its reservation until it ends. Only a committed store gets
ACK 1. A live refusal gets ACK 0 and may still be opened privately. On a
link, private work can proceed after handing off the ACK or ending the link.
File imports also separate admission from opening. The node rechecks liveness.
A bounded memory cache avoids some repeat work. A lost copy can prevent retry.
A [flood](STORE_PROTECTION.md#small-visits-and-local-writes) can displace all
earlier relayed envelopes. The local copies that survive may reveal authorship
even though the sender shuffles offers.

### Opening once

The recipient tries the permanent key and retained receive keys as needed.
It checks lengths, extension structure, padding, creation time, token,
verified sender and signature before accepting a message or using an
announced key. Invalid encrypted content is ordinary relay traffic.
An unverified sender can be reconsidered after verification while a live
copy remains. Unsupported types get a placeholder and no confirmation.

A private record of the signed sender id and commitment suppresses repeat
display even under a different envelope id. It remains through at least
24 hours after expiry, including after deleting the text or contact.
The limits are **100,000 records overall and 10,000 per sender**. A message
can wait for space only while still available. Some older databases lack
enough information to recover a commitment. An id alone can suppress only
that same envelope. A lost database or wrong clock can defeat these checks.

### Confirming and cancelling

The full nodes request confirmations for text by default. When allowed, the
recipient records a requested confirmation with the delivery and schedules it
**10 to 60 minutes** later. The due time survives restart. A sleeping node
can publish late, in a group, or miss expiry. Maintenance checks permission,
lifetime and closure again before publication. Until then the confirmation
is private and has no effect on forwarding.

- A confirmation published here can displace another receipt from a full
  table even if the device refused to relay the envelope it opened.
- Successfully disabling confirmations withdraws the unpublished queue.
  Re-enabling does not restore it. A failed disable suppresses release in the
  running process and is retried. A crash before any successful write can
  restore the last saved choice.
- Removing a contact or accepting a replacement key withdraws that contact's
  pending confirmations even after text deletion. Deleting a received text
  alone does not. Upgrade paths discard pending entries that cannot safely be
  tied to the sender. Replay protection remains separate.
- A matching cancellation can close a copy before confirmation. Turning
  confirmations off does not suppress sender cancellations, forwarding of
  public receipts or copies already published.

A **53-byte receipt** carries the format, expiry, hash of the encrypted body
and token. These reconstruct the full envelope id. A shared commitment alone
does not close a different envelope. A sender uses the same format to cancel.
A carrier can match and forward either one without identifying the author.
If the local cancellation secret is damaged, stopping a local copy may be
all that is possible. [Delivered](GUIDE.md#what-the-states-mean) cannot prove
who made the receipt or whether anyone read the message.

## Weekly receive keys

A node with an identity creates a receive key every 168 hours when active.
A key made in hour `g` has last usable hour `L = g + 335`. Outgoing messages
announce the newest usable public key inside the signature and encryption.
Contacts keep the announcement with the greatest last hour, breaking a tie by
the greater public byte string. They fall back to the permanent key without a
usable announcement, often for the first message. Receipts carry no update.
One-way traffic may therefore keep using the permanent key indefinitely.

- The private key remains available for delayed copies. Deletion requires
  observing `hour(now) > L + 192` twice, at least an hour apart. Sleep or clock
  errors can delay cleanup. Clock corrections can make future keys usable again.
- Usually only a few keys are kept. Creation stops at **64 saved keys**,
  including future ones. A send without a usable announcement then fails until
  a slot becomes available. The node can still relay. More retained keys
  increase the cost of opening an envelope.
- This limits later disclosure only for ciphertext sealed to a key whose
  private part really has been deleted. It cannot protect saved text, heal
  an identity compromise or provide full forward secrecy.

## Checks

[Shared vectors](../protocol/vectors/README.md) check specific encodings.
[Loopback and file scenarios](../protocol/interop/README.md) exercise whole
nodes, including restart, withdrawal, full stores, duplicate DATA and key
exhaustion. The [C host tests](../carrier/README.md#try-it-on-linux) cover
the public subset. Agreement in these cases gives no independent assurance of
security. Please [report problems privately](../SECURITY.md).
