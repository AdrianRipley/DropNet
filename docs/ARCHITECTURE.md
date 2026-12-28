<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Architecture of the DropNet apps

[The protocol](../protocol/SPEC.md) defines what travels between devices. This document describes the
shared design and intended local policies. Scheduling, storage and platform services can differ. The three
are written separately in the language of each platform and checked against `protocol/vectors/`.

| Folder | What | Language |
|---|---|---|
| `protocol/` | Specification and shared test vectors | text |
| `android/` | App for Android 8 and later | Kotlin |
| `apple/` | App for iPhone, iPad and Mac | Swift |
| `node/` | Program for Linux, Raspberry Pi, macOS and Windows | Python |
| `simulator/` | Behaviour of large networks; no radio | Python |
| `testbed/` | Real Android app against a computer node over virtual Bluetooth | Python |

## 1. One node, many links

    interface  <->  node (one serial queue)  <->  links: Bluetooth, local network, file
                      |- store       SQLite, durable
                      |- policy      pure functions: quotas, eviction, order, pauses
                      |- crypto      identity, seal, open
                      `- encounters  one pure state machine per link

- Each node serializes changes to its state. Platform adapters handle their own concurrency.
- A link only carries frames. It reports *opened*, *frame received* and *closed*, and asks for the next
  frame to send only when the previous one has left: that is how an encounter sees that a slow link is
  alive. When the encounter is closed the link sends what is left and then ends. It knows nothing about
  envelopes, so a new kind of link needs no change in the rest of the node.
- An encounter is a pure state machine: no clock, thread, radio or database inside. Time comes in as
  an argument; the store is behind a small interface. `node/dropnet_node/encounter.py` is the
  reference.
- The interface reads snapshots and sends commands. It never touches the store or a link.
- A link that cannot send or receive a whole frame for 20 seconds is closed.

## 2. Store

Logical tables; names may differ.

| Table | Content |
|---|---|
| `envelope` | id, raw bytes (empty when only remembered), expiry, written here or not, neighbour label, time of arrival, opening state, count of positive storage replies |
| `receipt` | id, raw bytes, expiry, whether this node had the envelope |
| `due` | receipts of this user that wait for their release time: id, raw bytes, time |
| `delivered` | contact ID of the sender and `commit` of the message (unique together), time until which it must not be shown again (24 hours after expiry) |
| `message` | conversation, direction, text, times, envelope id (unique), secret `s` of an own message, state, read or not |
| `contact` | local name, keys, state, newest receive key with its last hour |
| `receive key` | own weekly keys; the private part is protected like the identity |
| `meta` | schema version, highest clock seen, preferences |

- Sending stores the envelope and outgoing message together. Receiving first commits the relay
  decision. Private opening and the received message use a separate step, even for a live envelope
  refused relay space.
- **Opening state** of an envelope: *not tried*, *not for us*, *unknown sender*, *delivered*, and *waiting*
  when it is for us but there is no room for the message or its key cannot be read now. After a restart
  the node resumes those not tried; when a contact is verified it retries the unknown senders, when room
  or the key returns those that wait.
  The interface shows how many are held back because their sender is not a verified contact.
- `delivered` and `due` are private: they never appear in the inventory, in the choice of what to
  evict or in an answer to a neighbour. Deleting a message or removing a contact keeps the rows in
  `delivered`: the same person may be added again. A row is forgotten only after two moments at least
  an hour apart have found its time over: one wrong clock is not enough.
- Replacing an envelope with its receipt, and writing a message with its `delivered` row and its due
  receipt, are single transactions.
- A write that fails is answered with "refused", never with "stored".
- A database that cannot be opened is reported and kept. It is never replaced silently. The node continues after
  removing a damaged stored item, replacing a damaged or missing weekly key, or skipping an unreadable
  contact without deleting it.
- **Statistics** (counters, neighbours met, time of the last encounter, highest time seen) stay in memory and are
  written with the next change of content, by `maintain` at most once a minute, and when the node is closed. The
  end of an encounter alone writes nothing: a stranger who opens and closes links without pause must not wear out
  the memory card of this device. What the interface shows includes what has not been written yet.
- What the user deletes is overwritten as far as the system allows: `secure_delete`, and after a deletion a
  checkpoint that empties the write-ahead log.
- **Clock.** The highest time seen is stored. If the clock goes back by up to 24 hours the node goes on
  with the highest time; beyond that it takes the new time. The private part of a receive key is deleted
  only when it has been due for at least one hour, seen at two different moments: one wrong jump forward
  must not make messages unreadable. The time of a neighbour is never used to set the clock, only to
  warn when several neighbours differ from it by more than an hour.

## 3. What happens to an envelope that arrives

1. Known or closed by a receipt: answer *known*.
2. Answer *refused* if the envelope is outside its lifetime, over quota or cannot be stored.
   On a node with an identity, even a refused live envelope can be tried privately. A bounded cache
   suppresses repeated attempts while the id remains in memory.
3. Otherwise store it, commit, answer *stored*.
4. Queue the ACK independently of private opening. The `room` announced in HELLO reserves
   admission attempts. Each attempt can involve several keys. For a valid message from a verified
   sender, check the private record of sender and `commit`. If the pair is new and there is room,
   save the message and pair together. Schedule a receipt only for supported text that requests one
   when confirmations are enabled. Notify the interface. These private results must not affect the
   ACK or relay choices. Timing can still vary.

## 4. States shown to the user

| State | When | Italian | English |
|---|---|---|---|
| waiting | no ACK 1 received | In attesa | Waiting |
| travelling | N ACK 1 replies received, possibly from the same neighbour | In viaggio · preso da N | Travelling · taken by N |
| delivered | its receipt came back | Consegnato | Delivered |
| expired | the time is over without a receipt | Scaduto | Expired |
| cancelled | the user cancelled it | Annullato | Cancelled |

"Delivered" normally means the recipient device opened it. The receipt does not identify its author. "Expired" does
not mean that it did not arrive: the receipt may have been lost or turned off. A cancelled message stays
cancelled, whatever receipt arrives; it may have been read before.

In a conversation own messages take their place by the time they were written, received ones by the time
they **arrived here**: a message that travelled for two days comes last, where it is noticed. The time
shown for a received message is the earlier of its `created` and its arrival.

## 5. Contacts

- A contact code comes from the camera, from the clipboard or from a `dropnet:` link.
- **Scanned in person**: after scanning with the camera inside the app, the user confirms that the code
  was on the screen of that person, who is present. The contact is then verified, because the key came
  through a channel that both can see.
- **Received in any other way**: the contact stays pending until both compare the safety number in
  person or over a channel they already trust.
- A different key under a name that was verified blocks the contact until the user verifies it again.
- Reading again the code that was verified before unblocks such a contact.
- Names are local. They never leave the device. Two contacts cannot have the same name, ignoring upper and
  lower case and compatibility forms (NFKC and case folding, or the nearest thing on the platform): a text
  must never go to the wrong one of two similar names. Each platform has one function for this, used by the node
  and by the screens. When a new code comes with a name that exists, the interface asks whether it is the same
  person with a new device, or somebody else who needs another name.
- Removing a contact cancels the own messages still on their way to it and deletes the conversation.

## 6. What the calls of the interface mean

`NodeApi.kt`, `NodeAPI.swift` and `api.py` have the same calls. Where their comments are not enough:

- `open` answers with nothing if the node has no free link. One place on a phone and four on an always-on
  node are only for links started here, so that neighbours cannot take them all; an incoming link never
  prevents starting another one. A neighbour is still worth meeting when `room` is 0: it can take
  envelopes, and receipts go both ways.
- `add_contact` removes spaces, tabs and line ends around the code and nothing else.
- `add_contact` with a name that exists means the same person; `rename` answers *name taken* instead.
- File readers may report progress in batches. Count stored, known and refused items separately and
  flag a damaged suffix. A reader may stop early. Reimport starts at the beginning, so progress
  depends on what is still remembered. `export` follows section 9 of the specification.
- `end` answers *moved* if in this encounter an envelope was stored on either side or a receipt was sent or
  learned; *idle* if both sides said DONE and nothing of this happened; otherwise *failed*.
- `on_change`: *arrived* once for each message shown for the first time; *offer* when an envelope or a
  receipt that neighbours may lack has been added; *other* for the rest.
- Nodes with an identity try new live envelopes from neighbours and files, excluding their own.
- `carried` counts all envelopes not written here, also those opened here: the user is told how much this
  device does for others, and a message for the user goes on travelling until its receipt is out.
- `travelling` counts own messages that are waiting or travelling. `bytes` counts envelopes and receipts.
- The clock is suspect if at least two different neighbours, and more than half of those with whom an encounter
  was completed in the last 24 hours, announced an hour that differs from the one of this node by 2 or more. Two
  strangers are enough to make the warning appear, so it never says that this device is the one that is wrong.
- `maintain` answers with a time at most one hour away. Calling it more often than needed is harmless.
- A text is trimmed. It is *empty* if nothing is left and *too long* above 800 bytes of UTF-8. A message is
  *full* if 200 are already on their way or the store has no place for one more.
- `counters` has the same names everywhere: `encounters_done`, `encounters_broken`, `envelopes_stored`,
  `envelopes_known`, `envelopes_refused`, `envelopes_taken` (offered here and stored by a neighbour),
  `envelopes_evicted`, `envelopes_expired`, `messages_opened`, `receipts_learned`, `receipts_released`.
  They count from the installation on and tell nothing about single messages.

`protocol/interop/` drives nodes written in different languages through these calls and compares them.

## 7. Screens

The same four places everywhere, adapted to each platform:

1. **Chats**: conversations with last message, time and number of unread ones; button to add a contact.
2. **Conversation**: messages with their state, text field with remaining space, lifetime of 1, 3 or 7
   days. Nothing is sent to a contact who is not verified, and the screen says why.
3. **Contacts and my code**: my QR code, scan, paste, safety number, verify, rename, remove.
4. **Network**: on or off, what works now (Bluetooth, local network), neighbours met in the last hour,
   envelopes carried for others, memory used, import and export of a `.dropnet` file, clock warning,
   test report, settings, erase everything, licences.

The same things have the same names everywhere:

| What | Italian | English |
|---|---|---|
| list of conversations | Conversazioni (short: Chat) | Chats |
| contact not verified yet | Da verificare | To be verified |
| contact with another key | Codice cambiato | Code changed |
| cancel an own message | Annulla l'invio | Cancel sending |
| setting for receipts | Conferme di consegna | Delivery confirmations |
| files | Importa un file, Esporta un file | Import a file, Export a file |
| encounters | Incontri | Encounters |
| switch for the whole node | Partecipa alla rete | Take part in the network |
| meaning of *delivered* | È arrivato sul dispositivo dell'altra persona. Non vuol dire che sia stato letto. | It reached the other person's device. That does not mean it has been read. |
| clock warning | Alcuni dispositivi vicini hanno un'ora diversa. Se quella di questo dispositivo è giusta, non cambiare nulla. | Some devices nearby have a different time. If the time of this device is right, change nothing. |
| meaning of *cancelled* | Chiede ai dispositivi che lo trasportano di scartarlo. Può essere già arrivato. | Asks the devices that carry it to discard it. It may have arrived already. |

First start: three short sentences on what DropNet does, what it does not do (it is a test version, not
reviewed by outside experts, not for emergencies) and which permissions it needs and why. Permissions
are asked when their function is used, never all at the start. A new message is notified without its
text or sender.

## 8. Test report

For tests with real devices the app can produce a text file that the user reads and shares by choice.
It can include device details, versions, counters and recent events with relative times. Review and
redact identifying information before sharing extracts as described in [TESTING.md](../TESTING.md#report).

## 9. Design and review requirements

- No central server, account, telemetry, commercial advertising or remote configuration. The Android app has no Internet
  permission.
- Only maintained libraries for cryptography. No key, token or text in logs.
- Everything that comes from outside has a limit: size, number, time and memory.
- Texts in English, Italian, French, Spanish, German and Portuguese, large text and screen readers supported, colours never the only sign.
- For each rule, aim for a regression test that fails when the rule is removed.

## 10. Whom to call and when

Two devices on the same table would spend their batteries greeting each other. After an encounter that was
started here, the same address is not called again before a pause:

| The encounter ended | Pause |
|---|---|
| moved | 10 s |
| idle | 15 minutes; 5 minutes if others cannot find this device at that moment (an iPhone whose app is not on the screen, the program on Windows and macOS) |
| failed | 10 s, doubled at each failure in a row, at most 5 minutes |

- Up to 3 s more, at random.
- After *idle* the pause is only 10 s once this node has something to offer that it did not have at the
  **start** of that encounter.
- The pause is kept by address and forgotten with it. Bluetooth addresses can change on a schedule
  controlled by the platform. Do not try to link a new address to an old one.
- An encounter started by the other side sets no pause here. While its link is open the same address is not
  called.

On the local network a stranger can have as many addresses as they like, and announce those of others:

- only addresses inside the subnets of the interfaces this node listens on are called, each from its own
  interface; an announcement is forgotten after three calls in a row that failed, or ten minutes after it was
  last confirmed;
- an address whose incoming link failed is not accepted again for 10 s, doubled at each failure in a row, at
  most 5 minutes; a completed encounter clears this;
- when the places for incoming links are taken, a new connection gets that of the oldest one that has not said
  a valid HELLO for 2 s.

In the model of `simulator/`, with 60 and 150 people, this rule needs about 700 encounters a day per phone
where pauses of at most 5 minutes that double from 10 s need 5,000, and it delivers as much. That is a
model, not a measurement with phones.
