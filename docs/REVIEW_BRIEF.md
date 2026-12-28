<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Independent review of protocol 4

Please assess whether the documented guarantees follow from the design and
whether the implementations agree with it. Record the exact revision, build
tools, libraries and platforms reviewed. Use synthetic fixtures only. Send
findings [privately](../SECURITY.md#report-privately).

## Scope and assumptions

Start with the [specification](../protocol/SPEC.md) sections 2–6, 8 and
10–13, the [security design](SECURITY_DESIGN.md) and the [threat model](THREAT_MODEL.md).
Assume carriers can observe, delay, duplicate or discard traffic and that
a contact code may be wrong. Separate intact endpoints from copied databases,
lost devices and restored state. No anonymity, delivery guarantee or full
forward secrecy is claimed.

| Area | Questions to settle |
|---|---|
| Contacts | Do all full nodes accept the same canonical codes and public keys? Does display require local verification? Does either choice after a code change require confirmation? |
| Sealing and opening | Do implementations agree on the public header, recipient binding, signed fields, padding, expiry and authenticated receive-key announcements? Does each selected recipient get an independent ordinary envelope? |
| Storage and display | Is a storage reply separate from opening? Which replay records, queues and contact bindings survive restart, migration, deletion and restore? Can an earlier receipt be mistaken for delivery to a replacement? |
| Receipts | Do implementations agree on matching and lifetime? Which confirmations are still private after cancellation, replacement or withdrawal? What can an observer infer from a public match? |
| Key lifetime | When does one-way traffic use permanent keys? What do a clock correction, missed maintenance or interrupted deletion mean for retained keys, saved text and recoverability? |
| Carrier and file boundary | Do full nodes and the keyless C carrier agree on public fields, identifiers, receipt handling and expiry? Document visible metadata and assumptions about local storage. |

## Starting points

- [Kotlin core](../android/core/src/main/kotlin/org/dropnet/core/) — `Contacts.kt`,
  `Sealing.kt`, `Inbox.kt`, `Hold.kt`, `Node.kt` and `Store.kt`.
  Follow key storage into the [Android app](../android/app/src/main/java/org/dropnet/demo/).
- [Swift core](../apple/DropNetCore/Sources/DropNetCore/) — `PublicKeyCheck.swift`,
  `Envelope.swift`, `Opening.swift`, `Node.swift` and `Storage.swift`.
  Check the [host keychain](../apple/App/Sources/Host/Keychain.swift).
- [Python node](../node/dropnet_node/) — `envelope.py`, `ed25519_check.py`,
  `keys.py`, `node.py` and `store.py`. Distinguish the identity-free mode.
- [C carrier](../carrier/core/) — `wire.c`, `link.c`, `store.c` and the project's
  own `sha256.c`. Its role covers public data only.
- [Shared examples](../protocol/vectors/README.md), [whole-node checks](../protocol/interop/README.md)
  and [host checks](../TESTING.md#automated-checks) cover selected cases.
  Agreement alone cannot establish that the design is sound.

## Requested report

Return a table of guarantees and assumptions by platform. Distinguish design
limits, documentation gaps and implementation differences. For each finding
give severity, conditions, user impact, source locations, evidence, a proposed
correction and a synthetic regression case. Suggest any missing interoperability
fixtures separately from the fixed corpus. State exclusions, unresolved questions
and which fixes need another check. Flag critical issues privately at once.
Hold wider distribution until critical findings are resolved and rechecked.
