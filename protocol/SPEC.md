<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet protocol 4

Status: **fixed for the first cross-platform test version** (23 December 2026). Reviewed inside the
project only. It can still change before a stable release. It replaces
wire formats 1, 2 and 3 completely: version 4 nodes carry encrypted envelopes only and do not talk to
older versions.

DropNet has one purpose: devices that meet pass encrypted messages on, so that a message
reaches its recipient without Internet and without any carrier being able to read it or finding an
address on it. Phones, computers and small always-on nodes speak the same protocol.

## 1. Conventions

- Integers are unsigned and big-endian. `||` is concatenation. Quoted strings are ASCII without
  terminator. `X[0:n]` is the first `n` bytes of `X`.
- `hour(t) = floor(unix_seconds(t) / 3600)`. Every expiry on the wire is an hour number. Something is
  *live* if `hour(now) < expires <= hour(now) + 192` (8 days).
- Ids and keys are ordered as byte strings.
- Parsers reject wrong lengths, unknown versions and kinds, values out of range and trailing
  bytes, except where this text says that something is ignored.
- MUST, SHOULD and MAY have their usual meaning. "Policy" marks local choices that do not affect
  interoperability; the values given are the defaults of the reference implementations.

Primitives: SHA-256, Ed25519 (RFC 8032, not prehashed), HPKE Base mode (RFC 9180) with
DHKEM(X25519, HKDF-SHA256), HKDF-SHA256 and ChaCha20-Poly1305. The full nodes use library
primitives. The keyless C carrier implements [SHA-256](../carrier/core/sha256.c) for public data.
Keys, `enc` and signatures have the byte order of their RFCs.

## 2. Identity and contacts (codes and safety numbers as in the development version)

An identity is an Ed25519 signing key pair and an independent X25519 key pair.

    F            = SHA-256("DropNet/contact/1" || edPublic[32] || xPublic[32])
    contact ID   = F[0:16]
    contact code = "dropnet:1:" || base64url-without-padding(edPublic || xPublic)     (96 characters)
    safety number = Base32(F), upper case, without padding, in groups of four

People can verify a new contact directly by scanning the code in person. Otherwise compare all thirteen groups
over a trusted channel. Compare the owner’s number with the saved entry for that identity and repeat
for the other identity. The `1` in the code versions the contact format only. A contact is *pending*,
*verified* or *key changed*. Verification is required locally to write to a contact and to show a
message from that contact. Names are local.

When a verified contact presents a different code, block new sends and keep the
candidate unverified until the user explicitly confirms its safety number. This applies
even if the candidate is the earlier code again, whether pasted or scanned in person.
Confirm only the code shown to the user. Each person must verify the other separately.

Importing a code MUST reject, on every platform alike (`vectors/invalid_public_keys.txt`):

- a text that does not come out identical when the decoded bytes are encoded again; before that, only
  spaces, tabs and line ends around what the user pasted may be removed;
- Ed25519: non-canonical encodings, points not on the curve, points of small order and points
  outside the prime-order subgroup;
- X25519: `u >= p`, the top bit set, and values whose key agreement gives all zeros (small order).

## 3. Envelope

    H        = 0xD4 || commit[16] || expires u32                                   21 bytes
    envelope = H || enc[32] || ciphertext || tag[16]                    501 or 1013 bytes
    id       = SHA-256("DropNet/id/4" || H || SHA-256(enc || ciphertext || tag))[0:16]

- An envelope never changes while it travels: there is no hop count, no address and no creation
  time on it. All copies are byte-identical.
- For carriers the 480 or 992 bytes after `H` are opaque.
- A node accepts an envelope only while it is live and drops it when `hour(now) >= expires`.
- Padding hides the exact body length within each size class. The class itself remains visible.

`C(x) = SHA-256("DropNet/ack/4" || x)[0:16]`. For every message the sender draws a secret `s` of 16
random bytes, not all zero, keeps it with the message and sets `commit = C(s)`.

Sealing, for recipient fingerprint `F_r` and recipient key `X_r`:

    M     = type u8 || senderContactId[16] || created u48 || token[16]
            || extLen u8 || ext || bodyLen u16 || body
    sig   = Ed25519(sender, "DropNet/sig/4" || H || F_r || M)                      64 bytes
    plain = M || sig || zero padding to 432 bytes if it fits, otherwise to 944 bytes
    enc, ciphertext || tag = HPKE.SealBase(pkR = X_r, info = "DropNet/hpke/4" || H, aad = "", plain)

- `type` 1 is a text: strict UTF-8, `1 <= bodyLen <= 800`. Other types are reserved; `M` has the same
  structure for all of them.
- `extLen + bodyLen <= 838`; up to 326 the small size MUST be used.
- `created` is the sender's clock in Unix milliseconds, with
  `(expires - 192) * 3600000 <= created < expires * 3600000`. The products need more than 32 bits, and the
  first bound holds for every `created` if `expires < 192`.
- `token = s` asks for a receipt (policy: always). `token` = 16 zero bytes asks for none; the sender
  still keeps `s`.
- `ext` is a sequence of `tag u8 || len u8 || value` that fills `extLen` exactly, no tag twice;
  unknown tags are ignored but stay part of what is signed (section 10).
- Lifetime (policy): the user chooses 1, 3 or 7 days, default 3. The sender adds a uniformly
  random offset between -12 and +12 hours (-6 and +6 for 1 day) and then rounds up to the hour.
  The expiry narrows the possible writing times. The final rounding adds less than one hour.
- A copy sent again is the same sealed envelope. Writing the same text twice makes two messages.

## 4. Opening

No address is visible, so **every node with an identity tries to open every envelope it had not met
before**, with its own X25519 key and any receive keys it still holds (section 10). What the user of
the node receives MUST NOT influence what the node does on the network until a receipt is published:

- the answer to the neighbour (section 8, ACK) depends only on the relay decision and never waits
  for the opening;
- the recipient keeps carrying and offering the envelope exactly like any other node;
- an envelope that was refused for storage is still tried once if it is live, because it may be for this
  user.

Any failure while decrypting, whatever its cause, means that the envelope is not for this node. It never
stops the node: anybody can write anything after `H`.

After decryption the recipient reads `M` with bounds checks and requires, in this order:

1. a valid structure: lengths, `ext`, the rules of type 1 if it is one, the smaller size where it fits,
   zero padding;
2. the bounds of `created`;
3. `token` all zero, or `C(token) = commit`;
4. a sender who is a verified contact, and a signature valid under that contact's pinned key: the first
   32 bytes of `sig` pass the Ed25519 rules of section 2, the last 32 are a little-endian number below
   `2^252 + 27742317777372353535851937790883648493`, and the signature verifies as in RFC 8032, section
   5.1.7. Libraries disagree about the other signatures, which only the owner of the key can make.

Only then does anything happen: the message is shown, the receive key in it is used (section 10) and a
receipt is scheduled. A type other than 1 is shown as "message not supported by this version" and gets
no receipt. This happens once per pair `(senderContactId, commit)`, both signed. A later envelope with a
pair already seen is treated like one for somebody else, even if its `id` is new: whoever has opened
a message can seal the same content again for the same recipient.

The recipient remembers these pairs privately until at least 24 hours after expiry. They do not enter
the inventory of section 6. An envelope still carried there has its ordinary entry by `id`. When this
memory is full (policy of 100,000 messages, at most 10,000 from one contact), a new message can wait
only while a copy remains available. Loss of local state or a clock error can defeat replay suppression.

An envelope that opens but whose sender is not a verified contact stays an ordinary carried copy and
is tried again when contacts change if the live copy is still available.

## 5. Receipt

    receipt = 0xA4 || expires u32 || bodyHash[32] || token[16]                      53 bytes

`bodyHash = SHA-256(enc || ciphertext || tag)`. A receipt closes exactly one envelope, the one with

    id = SHA-256("DropNet/id/4" || 0xD4 || C(token) || expires || bodyHash)[0:16]

and never others with the same `commit`. Nobody needs the envelope to compute it: a receipt with a wrong
token is simply the receipt of an envelope that does not exist. Before it is published only the sender
and whoever opened the envelope can make it; afterwards everybody can pass it on. It does not say who
made it. A node accepts a receipt only while it is live. A token of zeros has no special meaning in a receipt.

- The recipient makes a receipt only if the message asked for it and the user allows receipts (policy:
  allowed until the user turns them off). After successful opening, schedule publication with a random
  delay (policy of 10 to 60 minutes) that survives restarts. A sleeping node may run maintenance later.
  At publication check again that receipts are allowed and the envelope is live and not closed. Until
  publication, the pending receipt has no effect on relay decisions. At publication, a local
  confirmation takes priority even when the node refused to relay the envelope. If the receipt
  table is full, it can replace another receipt (section 11).
- A node that learns a receipt replaces its copy of the envelope with the receipt in one step, carries
  the receipt until `expires` subject to section 11 and does not accept the envelope while it remembers its `id`. A message
  already shown to the user stays.
- The sender cancels a message by publishing `s` in a receipt: carriers cannot tell the two cases
  apart. Its own node records the cancellation first and shows "cancelled" from then on.
- For a message that was not cancelled, the sender's own node shows "delivered" when it learns the
  receipt.

## 6. What a node knows

The *inventory* has one entry `(tag, id, expires)` for every live id the node knows:

- `0xA4` if it holds the receipt;
- `0xD4` otherwise, whether it carries the envelope or only remembers having had it.

An envelope that the node refused is not an entry: neighbours may offer it again.

    digest(nonce) = SHA-256("DropNet/inv/4" || nonce || for each entry by increasing id: tag || id)[0:8]

## 7. Links

A link connects an *initiator* and a *responder* and carries *frames* of 1 to 1024 bytes in both
directions, in order and without loss. Section 9 defines the links. The first byte of a frame is
its kind.

| Kind | Name | Rest of the frame |
|---:|---|---|
| 1 | HELLO | version u8 = 4, flags u8 = 0, nonce[8], hour u32, size u8, room u16, digest[8] |
| 2 | SKETCH | b u8 (0 to 7), then 2^b values u32 |
| 3 | DIFF | bitmap of 2^b bits |
| 4 | LIST | end u8 (0, 1 or 2), 0 to 255 tokens u32 |
| 5 | MISSING | end u8 (0 or 1), 0 to 1022 bytes of bitmap |
| 6 | DATA | one envelope |
| 7 | ACK | id[16], status u8 (0, 1 or 2) |
| 8 | RECEIPTS | 1 to 19 receipts |
| 9 | DONE | nothing |

Bitmaps start from the most significant bit of the first byte and have the smallest number of bytes;
unused bits are zero.

HELLO carries no fixed node identifier. Its public fields can still help link encounters (section 12).

- `nonce` is random for every link;
- `hour` is the sender's current hour;
- `size`, 0 to 32, is the number of significant bits of the number of entries in its inventory: 0 for
  none, 1 for one, 2 for two or three, 3 for four to seven and so on;
- `digest` is `digest(nonce)` of section 6 over the sender's own inventory, with the nonce of this HELLO;
- `room` is the number of DATA frames the node is ready to receive on this link, possibly 0; more than
  256 counts as 256. Policy takes the lower of the per-link limit and remaining admission attempts,
  rounded down to 0, 4, 8, 16, 32, 64, 128 or 256. This does not promise storage space.

A version other than 4 closes the link. Receivers ignore `flags` and up to 38 more bytes at the end of
HELLO. That is where a later version that also speaks version 4 announces what else it can do: new
frames, envelopes or rules are used only on a link where both sides announced them. HELLO is
unauthenticated. These hints provide no downgrade protection and never enable a plaintext fallback.

## 8. Encounter

Both sides take one snapshot of their inventory before their HELLO and use it for the whole comparison.

    salt       = SHA-256("DropNet/link/4" || nonce_initiator || nonce_responder)[0:16]
    T(tag, id) = SHA-256(salt || tag || id)[0:4], as a u32

Steps 3 to 6 concern only entries that are live for both sides:

    max(hour_initiator, hour_responder) < expires <= min(hour_initiator, hour_responder) + 192

1. The initiator sends HELLO. The responder stays silent until it has received a valid HELLO, then
   sends its own.
2. Each side computes the digest with the other side's nonce over its own whole snapshot. If it equals
   the digest it received, treat the snapshots as equal and go to step 6 with nothing to send.
3. The side with the smaller `size` is the *lister*, the other the *checker*; the initiator lists if
   `size` is equal. The token of an entry is `T(tag, id)`; its *place* is `floor(T / 2^(32 - b))`, so
   always 0 if `b = 0`. The lister sends SKETCH: every value is the XOR of the tokens of its entries in
   that place, 0 if there are none. Policy: the smallest `b` with at most 16 entries per place on
   average, at most 7.
4. The checker computes the same sketch over its own entries and answers DIFF, one bit per place, set
   where the two differ. The lister sends the tokens of its entries in those places, each value once,
   strictly increasing over the whole list, in LIST frames: every frame but the last has `end = 0` and
   255 tokens; the last has `end = 1` and is empty only if the whole list is: then it is the only frame,
   `04 01`. A lister that does not want to send them all stops after at least one token and sets
   `end = 2`: the entries above the last token wait for another encounter. At most 100,000 tokens.
   Policy: at most 10,240 over Bluetooth, and a LIST frame that leaves 30 s or more after the start of the
   link is the last one, because the rest of the encounter needs time too. For this a LIST frame is made
   only when it can leave.
5. The checker *knows* the token of each of its entries and, for each receipt, also `T(0xD4, id)`. After
   the last LIST frame it answers MISSING: one bitmap for the whole list, bit `n` for the token number
   `n` counted over all frames, set where it does not know the token. Every frame but the last has
   `end = 0` and 1022 bytes; the last is empty only for an empty list: one frame `05 01`. The checker does
   not check in which place a listed token lies.
   Then it looks at each of its own entries whose token is not listed, lies in a place that differs and
   is not above the last token of a list with `end = 2`:
   - a receipt is sent;
   - an envelope is offered if the node still carries it, unless `T(0xA4, id)` is listed: then the
     lister holds the receipt and sends it, because the checker has just marked it missing.

   For every token marked missing, the lister sends the receipt or offers the envelope if it still
   carries it, for all its entries with that token.
6. Transfer, in both directions at the same time:
   - A side sends at most 256 receipts and as many DATA as the other side has `room` for, in any order.
   - Every DATA is answered by exactly one ACK: 1 stored, sent only when the envelope is in durable
     storage; 2 already known, even if no longer live, or closed by a receipt; 0 refused now, for any
     other reason. RECEIPTS are not answered.
   - At most 4 DATA are unanswered at any time; answers may come in any order. After 4 answers 0 in a row
     a side offers no more envelopes on this link, whatever is answered later. This stops refilling
   the current window. Already offered DATA may still arrive (see the `no space` encounter vector).
   - Before sending, a side checks again that the envelope is live and not closed.
7. A side that has nothing more to send, or may not send more, and has no unanswered DATA sends DONE.
   After that it only answers DATA with ACK. When both have sent DONE nothing is outstanding: the
   initiator closes the link as soon as everything it sent has been handed over, the responder after 5 s
   if the initiator has not. From then on the end of the link is normal, whoever causes it.

Two entries can have the same token, and differences can cancel out in a sketch: then something waits
for another encounter, with other nonces. A token is never evidence that a neighbour has something, and
nothing learnt from it is stored.

Only these frames may arrive: first HELLO; then, for the checker, SKETCH and after its DIFF the LIST
frames; for the lister, DIFF and then the MISSING frames; then RECEIPTS, DATA, ACK and DONE; after DONE
only ACK for DATA already sent. If the digests were equal, the last group follows HELLO directly.

A malformed frame, a frame out of this order, an ACK that nobody waits for, or more than `room` DATA, 256
receipts or 100,000 tokens close the link without explanation; nothing more is sent on it. No other
limit does: what a node cannot or does not want to take gets ACK 0 or, if it is a receipt, is ignored.
The same holds for an unknown envelope or a receipt that is not live by the receiver’s clock.
A known envelope still gets ACK 2 as in step 6. A side MAY also close the link when it
still owes the answer to 4 DATA and gets another one, or gets DONE while it owes an answer: a neighbour that
follows steps 6 and 7 never does that.

A side closes the link if HELLO does not arrive within 8 s from its start, if during 20 s no frame has
been completely sent or received, and in any case after 90 s on Bluetooth or 300 s on TCP: that is a
normal end of a long exchange. There are no retransmissions: what was not acknowledged is compared again
at the next encounter.

Order of offers (policy): receipts first. If the neighbour lacks more envelopes than it has `room` for,
the node samples the available copies at random and shuffles them. Locally written envelopes
get no preference in that draw. They do survive eviction (section 11). A flood can remove all older
carried copies. A neighbour that recognises the load may then infer which remaining offers the
device wrote. The inference depends on what else arrived and what the neighbour saw.

## 9. Links and files

**Bluetooth LE (GATT).** Service `f7486779-3a15-4e24-a4ff-52b0ba141fac`; characteristic RX
`f748677a-3a15-4e24-a4ff-52b0ba141fac` (write and write without response) and TX
`f748677b-3a15-4e24-a4ff-52b0ba141fac` (notify). The peripheral advertises the service UUID,
connectable, without name or other data. The central is the initiator: it asks for the largest MTU,
subscribes to TX, then writes HELLO to RX. The link starts when the central subscribes and ends when it
unsubscribes or the connection ends; a connection carries one link. A frame is split into values of 2 to
`min(MTU - 3, 512)` bytes, each starting with one header byte:

    0x80 if this is the last value of the frame, plus a counter modulo 128

The counter starts at 0 for each direction and link and increases by one for every value. A
different counter, a value of less than 2 or more than 512 bytes or a frame above 1024 bytes closes the
link; the receiver does not compare the length with the MTU it knows, which can be out of date. Long
(prepared) writes are refused. A 501-byte envelope fits in one value at MTU 517.

Only the central disconnects, because not every system lets a peripheral do it. It writes at least the
last value of every frame with response and waits for confirmation before a normal disconnect.
A write response does not imply durable storage. A peripheral that wants to close, or does not want
the link at all, notifies one value of a single byte, 0x80, and ignores whatever
still arrives on this connection; the central then disconnects. Where the system allows it a peripheral
MAY refuse the subscription instead, and MAY end the connection if the central is still there after 5 s.

**TCP on the local network.** `length u16 || frame`, length 1 to 1024. The client is the initiator.
Nodes announce DNS-SD service `_dropnet._tcp` with TXT `v=4` ("speaks version 4"; other keys are
ignored) and a random instance name for each start. It never needs Internet, a server or an account. Anybody
on the network can announce anything: a node calls an address only if it lies inside the subnet of one of its
own interfaces on that network.

**File.** `"DropNet4"`, then any number of `length u16 || item`, where an item is an envelope (length
501 or 1013) or a receipt (length 53); extension `.dropnet`. A reader ignores items of other lengths
from 1 to 1024 and stops at the first damaged one, keeping what came before: one that is cut short, has
a length outside this range, or has the length of an envelope or receipt but another first byte.
Importing a file is like meeting one neighbour. A reader may stop before the end (section 11), so a writer
puts the envelopes first, in random order, and then the receipts. Reimport starts at the beginning.
It can make progress by skipping known entries. Evictions, repeated refusals or the inspection limit
can prevent progress. Files contain only what a carrier may see.

## 10. Extensions

| Tag | Length | Meaning |
|---:|---:|---|
| 1 | 36 | receive key: X25519 public key[32], last hour `L` u32 in which others may use it |

*Receive keys* limit what a stolen phone reveals, which matters here because every carrier keeps
copies of everybody's envelopes. A node creates a new X25519 key pair every 168 hours; one created in
hour `g` has `L = g + 335`. The newest public key goes into every message the node sends. The owner
deletes the private key once `hour(now) > L + 192` has been observed at two moments at least one hour
apart (policy). This normally leaves up to four keys on a regularly maintained node.

- A key counts only after all checks of section 4, if it passes the X25519 rules of section 2 and
  `L - 335 <= floor(created / 3600000) <= L`; otherwise it is ignored.
- For each contact a node keeps the pair with the greatest `L`, and for equal `L` the greatest key as a
  byte string. It encrypts to that key while `hour(now) <= L` and to the contact's permanent key
  otherwise. A contact that gets a new identity starts without a pair.
- `F_r` in the signature is always the permanent identity. Nothing on the envelope tells which key was
  used.

The protection concerns only envelopes sealed to a receive key that has really been deleted. A key
normally becomes eligible about 8 to 22 days after sealing. Maintenance and clock changes can delay
deletion. This does not cover saved texts or envelopes sealed to the permanent key. That key is used
for the first message to a contact, and for every message to a contact from whom no receive key with
`L >= hour(now)` has arrived; a receipt carries no key.

All other tags are reserved. A receiver ignores tags that it does not know and items of a wrong length.
New meanings that it must not ignore need a new `type`. A different encryption inside the same two sizes
needs no change in carriers. A post-quantum one such as ML-KEM-768, whose ciphertext alone has 1,088
bytes, does not fit in them.

## 11. Local limits (policy)

| Limit | Phone | Always-on node |
|---|---:|---:|
| Carried envelopes, own ones included | 2,048 | 20,000 |
| Receipts kept | 4,096 | 40,000 |
| Other ids remembered | 4,096 | 40,000 |
| `room` for a link | 64 | 256 |
| New envelopes stored in any 10 minutes, all links together | 256 | 2,048 |
| Per-neighbour total after the shared limit, and overall ceiling | 8, up to 512 | 32, up to 4,096 |
| Envelopes tried in any 10 minutes, all links together | 512 | 4,096 |
| of which from one neighbour at most | 256 | 2,048 |
| New receipts kept in any 10 minutes, all links together | 1,024 | 8,192 |
| Links at the same time | 3 | 16 |
| of which started by neighbours at most | 2 | 12 |
| New items taken over from one file | 4,096 | 40,000 |
| Messages of this user on the way | 200 | 200 |

- The running node shares rolling windows across links. Reconnecting does not reset them. In-memory
  windows can reset on process restart. Before HELLO reserve `room` from the global and per-neighbour
  attempt limits. A known envelope costs no attempt, but its reserved place stays with the link
  until it ends. Return all unused reservations then. An admission attempt may involve several
  receive keys and is separate from the decision to store.
- After the shared storage limit, a neighbour still below its share in the same window may reach that
  total, subject to the overall ceiling. For example, on a phone a neighbour already at six can store
  two more after the 256th store, provided the overall count remains at most 512.
- A *neighbour* is what a link can tell apart by address. Bluetooth addresses may rotate or stay
  fixed, depending on system settings and adapter support. A fixed address can identify a returning
  participant. A label can change or cover several peers. The shared windows still apply.
- When the store is full, a new envelope takes the place of one from the neighbour that occupies most,
  if that is more than the giver would then occupy; otherwise of the oldest that has been here for at
  least two hours, from a neighbour that occupies at least as much as the giver; otherwise it is
  refused. Only facts that the node observed itself are used. Messages written on the node are never
  evicted for space. They remain eligible for offers until removed, for example on expiry or closure.
  Small repeated arrivals under changing labels can displace even the last carried copy from each
  earlier giver. This threatens availability and can reveal local authorship (section 8).
- Keep locally published receipts and those for envelopes carried or written here in preference to
  unrelated receipts. This includes a local confirmation after a relay refusal (section 5). A node
  that has to forget a receipt keeps its id among the other ids if there is room.
- Ignore incoming receipts above the admission limit and receipts that are not live.
- A file has no window limits, because the user asked for it, but it counts as one neighbour. Items already
  known are skipped and do not count against new items. A reader looks at no more than 100,000 items,
  including known items and skipped sizes.

## 12. What this does not protect

- Protocol 4 adds no encryption to the encounter itself. Anyone able to capture its frames sees the
  public metadata and comparisons. With the public nonce a candidate inventory can be checked against
  its digest. Fresh nonces do not hide identical DATA or receipts.
- A neighbour can notice which envelopes or receipts it saw first at which device. Mixing, random
  delays and the absence of hop counts make this less telling; they are not anonymity. Someone who
  follows a device continuously may infer when it writes or receives. A receipt publicly links to one
  envelope. Disabling recipient receipts does not suppress sender cancellations, recall published
  receipts or prevent eviction.
- Anyone nearby can see that a device takes part, and can ask whether it knows a given envelope, which
  also allows recognising a device by what it carries. On a local network the host name may identify it.
- The fixed BLE service and DNS-SD type reveal participation when visible. Operating systems can
  restrict advertising and discovery in the background.
- Anyone can create envelopes and receipts that mean nothing. Limits per neighbour slow admission.
  Even one persistent neighbour can fill free space over time. A neighbour that keeps
  envelopes to itself cannot be told from one that meets nobody.
- Nobody guarantees delivery. A matching receipt reveals the secret, which the sender also knows.
  For an uncancelled message with no secret disclosure this normally indicates that the recipient
  device opened the envelope. It cannot establish authorship of the receipt or that a person read it.
- A compromised or unlocked device can expose messages and enable use of its keys. Signatures let
  others check which key signed a message. X25519 does not resist a future quantum computer.
- Whoever holds the signing key of an identity can write in its name, and can also read what its contacts
  send to it afterwards, by announcing a receive key of their own (section 10). Whoever holds the permanent
  X25519 key can read what is sealed to it and close it with a receipt. If a key may have been copied, the
  identity must be replaced: receive keys do not heal it.
- There is no cover traffic. Random bytes in place of `enc` can usually be told from a real one.

## 13. Conformance

`vectors/` contains identities, envelopes, receipts, frames, whole encounters and invalid inputs as
text files, shared by all implementations. An implementation conforms if it reproduces every
deterministic output, opens every valid envelope, rejects every invalid input and completes an
encounter over TCP with another implementation; its core library may do that where the app has no TCP.
A node without identity, which only carries, conforms if it does so with everything that needs no key: ids,
receipts, digests, salts, tokens, frames, encounters and files. It takes every envelope of a valid length, first byte
and expiry, whatever is inside.

Fingerprints, codes, `commit`, ids, receipts, digests, salts, tokens and the encoding of frames are
deterministic. Sealing is not, and with some libraries signing is not either: an implementation opens and
verifies the envelopes of the vectors, and lets another one open what it seals.
