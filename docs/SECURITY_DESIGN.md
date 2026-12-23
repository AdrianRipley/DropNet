<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security design of protocol 4

> **No outside expert has examined this design or its code.** It was reviewed inside the project only
> and never tried on real devices. Do not rely on it for anything sensitive.

This page explains the choices in plain terms. The exact bytes and rules are in
[protocol/SPEC.md](../protocol/SPEC.md). What is *not* protected is listed in
[THREAT_MODEL.md](THREAT_MODEL.md).

## What the design aims at

Devices carry messages for strangers. So the design aims at this, against the people named:

| Aim | Against whom |
|---|---|
| Only the recipient can read the text | devices that carry the message, people who listen to the radio or local network, people who copy a `.dropnet` file |
| The message names no sender and no recipient | the same |
| A recipient knows which verified contact wrote it | anyone who forges, alters or re-addresses a message |
| Carrying a message and receiving it look alike to a neighbour | a device that exchanges messages with you |
| A limit on what junk can fill | one neighbour that floods; not an attacker with many devices |

All of this assumes that both devices are not compromised and that the contact was verified correctly.

## Keys

Implementations use maintained libraries for Ed25519, X25519, HPKE (RFC 9180), HKDF, SHA-256 and
ChaCha20-Poly1305. They do not contain their own versions of these.

| Key or secret | Used for | Who has the private part |
|---|---|---|
| Identity signing key (Ed25519) | signing own messages | this device |
| Identity encryption key (X25519) | opening messages sent to the permanent key | this device |
| Weekly receive keys (X25519) | opening messages sent to a recent key | this device, at most four |
| Message secret (16 random bytes) | cancelling; checking a receipt | the sender; the recipient gets it inside the message if a receipt is asked for |

The public parts of the two identity keys form the **contact code** (`dropnet:1:…`, also shown as a
QR code). The **safety number** is a fingerprint of the same two keys, shown as 13 groups of four
characters.

### Where the keys are

| Platform | Private keys |
|---|---|
| Android | encrypted with a key of the Android Keystore, in a folder that is not backed up |
| iPhone, iPad, Mac | in the Keychain, not synchronized, tied to this device |
| Computer program | in a file that only the user account can read. **The file is not encrypted.** |

Message texts and contacts are in a database on the device. DropNet does not encrypt that database;
the protection of the operating system is what keeps others out.

An identity cannot be moved to another device. A new device or a new installation means new keys, and
contacts have to verify them again. If stored keys can no longer be read, DropNet says so and does not
replace them silently.

## Adding a contact

A contact is *pending*, *verified* or *key changed*. Only verified contacts can send and receive.

- **Scanned with the camera, in person:** you confirm that the code was on that person's screen, and the
  contact is verified.
- **Received any other way:** the contact stays pending until you both compare the safety number, in
  person or over a channel you already trust.
- **A different key for a verified name:** sending stops until you verify the new key.

Each of the two people has to add and verify the other. Names stay on the device.

## What happens to a message

**Writing.** The device signs the text together with the recipient's identity and the expiry, pads it to
one of two fixed sizes and encrypts it to the recipient. The result is an *envelope*. The sender draws
the message secret and puts its hash on the envelope.

**Carrying.** Devices that meet compare what they have and pass on what the other lacks. An envelope
never changes while it travels: all copies are identical. A carrier cannot open it. It drops it when it
expires.

**Opening.** No address says who an envelope is for, so every device with an identity tries to open
every envelope it has not met before. The one that succeeds then checks the content, that the sender is
a verified contact and that the signature is right. It shows the message once. It keeps carrying the
envelope like everyone else, and answers its neighbour the same way whether the envelope was for it or
not. A message from someone who is not a verified contact is held back and tried again when contacts
change.

**Confirming.** If the message asked for it and the recipient allows receipts, the recipient publishes a
*receipt* after a random delay of 10 to 60 minutes. The receipt contains the message secret, which only
the sender and whoever opened the envelope knew before. Any carrier can check that it matches an
envelope, replaces its copy with the receipt and passes the receipt on. When it reaches the sender, the
message shows as delivered. This means that the recipient's device opened it, not that a person read it.

**Cancelling.** The sender publishes the secret itself. Carriers cannot tell this from a receipt and
drop their copies when it reaches them. It may arrive too late: the message may already have been read.

## What a carrier or a listener sees

- That a DropNet device is near, and the radio address or local host that it uses at that moment.
- For each envelope: that it is DropNet, one of two sizes, the expiry hour, the hash of the message
  secret, and encrypted bytes.
- For each receipt: the expiry hour, a hash of the envelope's encrypted part and the message secret. Not
  who made it.
- During a meeting: the hour of the other device's clock, roughly how many entries it knows, how much it
  is ready to take and which envelopes are compared.
- When it first saw an envelope or a receipt, and at which neighbour.

It does not see the text, the sender, the recipient, the time of writing or how far the envelope has
come. It can still learn things by watching one device over time: see the
[threat model](THREAT_MODEL.md).

The meeting itself is not encrypted. Its first frame holds nothing that identifies the device.

## Weekly receive keys

Every carrier keeps copies of other people's envelopes. If the permanent key of a phone is stolen later,
copies encrypted to it can be opened. To limit this, each device makes a new receive key every 7 days
and sends the newest public one inside every message.

- A contact encrypts to that key for up to 14 days after its creation.
- The owner deletes the private key 8 days after that, so no envelope that used it is still travelling.
  A clock that jumps forward must not delete it early, so deletion waits until the device has seen twice,
  at least an hour apart, that the key is due.

The limit works only for envelopes encrypted to a key that has really been deleted. It does not cover
texts stored on the device, or messages sent to the permanent key: the first one, or any after two weeks
without a message from the other side.

## Choices, reasons and discarded alternatives

| Choice | Instead of | Reason | Cost |
|---|---|---|---|
| No address on the envelope | a destination identifier, as in format 3 | with an identifier, carriers could tell which messages are for the same person | every device tries to open every new envelope; a limit on tries bounds what a flood can cost |
| No hop count | a counter that each carrier raises | it tells how far a copy has come; expiry and storage limits already bound travel | travel is bounded by time and space only |
| Recipient behaves like a carrier | stopping the copy, or answering "delivered" at once | a neighbour would learn who the recipient is | the envelope keeps travelling until a receipt catches up |
| Receipt made from a shared secret, delayed | a signed receipt sent at once | carriers can check it without keys and it names nobody; the delay makes the recipient harder to spot | the sender learns of delivery later; whoever opened the envelope can make it |
| Expiry only, with a random offset | a creation time on the envelope | the time of writing stays private | the lifetime is approximate |
| Two sizes with padding, no compression | the exact length | length tells something about the text | a text is at most 800 bytes of UTF-8; short texts carry padding |
| Sender and signature inside the encryption | outside | carriers would see who writes | a forged envelope is noticed only after decryption |
| Only verified contacts | accepting any code at first use | a swapped code would go unnoticed | two people must do a step before the first message |
| Weekly keys | one permanent key only | limits what a stolen device reveals | protects only in the cases above |
| Encrypted envelopes only | keeping the plaintext mode of the demo | no message can fall back to readable | does not talk to older versions |
| No server, account or phone number | a central directory or relay | it must work without Internet | you exchange codes yourself; nothing can be recovered |

## Checks

The implementations share the [test vectors](../protocol/vectors/README.md), and whole nodes in different
languages can be run [against each other](../protocol/interop/README.md). These checks show that the
programs agree with each other and with the specification. They do not show that the design is sound.
Criticism is welcome; see [SECURITY.md](../SECURITY.md).
