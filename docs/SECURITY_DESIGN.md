<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security design of protocol 4

> **This design and its code await independent security review.** Do not rely on them for anything sensitive.

This page explains the choices in plain terms. The exact bytes and rules are in
[protocol/SPEC.md](../protocol/SPEC.md). What is *not* protected is listed in
[THREAT_MODEL.md](THREAT_MODEL.md).

## What the design aims at

Devices carry messages for strangers. So the design aims at this, against the people named:

| Aim | Against whom |
|---|---|
| Only the recipient can read the text | devices that carry the message, people who listen to the radio or local network, people who copy a `.dropnet` file |
| The public envelope contains no sender or recipient identifier | the same |
| A recipient knows which verified contact wrote it | anyone who forges, alters or re-addresses a message |
| Relay replies and offers are independent of private opening | a device that exchanges messages with you |
| A limit on what junk can fill | traffic under one neighbour label and overall link traffic, subject to the limits below |

All of this assumes that both devices are not compromised and that the contact was verified correctly.

## Keys

Implementations use maintained libraries for Ed25519, X25519, HPKE (RFC 9180), HKDF, SHA-256 and
ChaCha20-Poly1305. The apps also enforce encoding and public-key checks. Some of these checks use
project code, including `PublicKeyCheck.swift` and `ed25519_check.py`. HPKE Base provides no sender
authentication by itself. That check uses the signature and the verified contact’s pinned key.

| Key or secret | Used for | Who has the private part |
|---|---|---|
| Identity signing key (Ed25519) | signing own messages | this device |
| Identity encryption key (X25519) | opening messages sent to the permanent key | this device |
| Weekly receive keys (X25519) | opening messages sent to a recent key | this device, normally up to four |
| Message secret (16 random bytes) | cancelling; checking a receipt | the sender; the recipient gets it inside the message if a receipt is asked for |

The public parts of the two identity keys form the **contact code** (`dropnet:1:…`, also shown as a
QR code). The **safety number** is a fingerprint of the same two keys, shown as 13 groups of four
characters.

### Where the keys are

| Platform | Private keys |
|---|---|
| Android | encrypted with a key of the Android Keystore, in a folder that is not backed up |
| iPhone, iPad and eligible Mac builds | data protection Keychain, device only, after first unlock, no synchronization |
| Mac builds without data protection Keychain access | login keychain, protected by the user’s password |
| Computer program | in an **unencrypted file** protected by operating system and directory permissions |

Message texts, contacts, pending receipts and secrets for cancelling outgoing messages are in a
local database. DropNet relies on operating system protections for that database. A copy can reveal
texts and enable someone to publish matching receipts, even without the identity keys.

There is no supported way to move an identity. If the code changes, contacts must verify it again.
If the identity cannot be read, DropNet reports this and keeps the original.

## Adding a contact

A contact is *pending*, *verified* or *key changed*. Verification is required locally to write to
someone or display a message from them.

- **Scanned with the camera, in person:** you confirm that the code was on that person's screen, and the
  contact is verified.
- **Received any other way:** the contact stays pending until you both compare the safety number, in
  person or over a channel you already trust. Compare one person’s **My code** number with the
  other person’s saved entry for that identity. Repeat in the other direction.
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
new live envelopes within its limits, even when it refuses storage. After opening it checks the
content, verified sender and signature. It records the sender ID and commitment privately to suppress
repeat display until at least 24 hours after expiry. This depends on keeping that record and a reliable
clock. It applies the same forwarding and reply rules to all envelopes. A message from someone who is not a verified contact is held back and tried again when contacts
change if the copy is still available.

**Confirming.** If the message asked for it and the recipient allows receipts, the recipient schedules a
*receipt* for 10 to 60 minutes after a successful opening. Publication needs maintenance while the
envelope is still live and open, and receipts must still be allowed. The receipt contains the message secret, which only
the sender and whoever opened the envelope knew before. A carrier can match the receipt to one envelope ID, replace that copy and pass the receipt on.
For an uncancelled message, a matching receipt normally indicates opening by the recipient device.
It neither identifies its author nor proves that a person read the message.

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

The public fields omit the text, sender, recipient, time of writing and hop count. The meeting itself
has no protocol-level link encryption. HELLO has no fixed node ID, but times, size, room, inventory
comparisons and identical forwarded bytes can link encounters. See the [threat model](THREAT_MODEL.md).

## Weekly receive keys

Every carrier keeps copies of other people's envelopes. If the permanent key of a phone is stolen later,
copies encrypted to it can be opened. To limit this, each device makes a new receive key every 7 days
when active and includes the newest usable public key in outgoing messages when available.

- A contact encrypts to that key for up to 14 days after its creation.
- The private key becomes eligible for deletion eight days after its last valid hour. Maintenance
  must see that it is due twice, at least an hour apart. Sleep or clock errors can delay deletion.

The limit works only for envelopes encrypted to a key that has really been deleted. It does not cover
texts stored on the device, or messages sent to the permanent key: the first one, or any sent without a valid weekly key from the other side.

## Choices, reasons and discarded alternatives

| Choice | Instead of | Reason | Cost |
|---|---|---|---|
| No address on the envelope | a destination identifier, as in format 3 | with an identifier, carriers could tell which messages are for the same person | a node with an identity tries new live envelopes within its limits. One attempt may involve several keys |
| No hop count | a counter that each carrier raises | it tells how far a copy has come; expiry and storage limits already bound travel | travel is bounded by time and space only |
| Recipient behaves like a carrier | stopping the copy, or answering "delivered" at once | a neighbour would learn who the recipient is | the envelope keeps travelling until a receipt catches up |
| Receipt made from a shared secret, delayed | a signed receipt sent at once | carriers can check it without keys and it names nobody; the delay makes the recipient harder to spot | the sender learns of delivery later; whoever opened the envelope can make it |
| Expiry only, with a random offset | a creation time on the envelope | the exact creation timestamp stays inside the encryption | the lifetime is approximate |
| Two sizes with padding, no compression | the exact length | length tells something about the text | a text is at most 800 bytes of UTF-8; short texts carry padding |
| Sender and signature inside the encryption | outside | carriers would see who writes | a forged envelope is noticed only after decryption |
| Only verified contacts | accepting any code at first use | a swapped code would go unnoticed | two people must do a step before the first message |
| Weekly keys | one permanent key only | limits what a stolen device reveals | protects only in the cases above |
| Encrypted envelopes only | keeping the plaintext mode of the demo | no message can fall back to readable | does not talk to older versions |
| No server, account or phone number | a central directory or relay | it must work without Internet | you exchange codes yourself; nothing can be recovered |

## Checks

The implementations share the [test vectors](../protocol/vectors/README.md), and whole nodes in different
languages can be run [against each other](../protocol/interop/README.md). These checks compare the implementations for the cases exercised. They do not show that the design is sound.
Criticism is welcome; see [SECURITY.md](../SECURITY.md).
