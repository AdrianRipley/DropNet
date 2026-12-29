# Changelog

All releases are experimental pre-releases for synthetic messages only.
"Unverified" means not yet tested on physical phones.

## Unreleased (0.7.0-dev)

Includes the work of 0.6.0-dev, which was never released. Existing checks use
computers, emulators and a virtual radio. The cryptography has had
**no external review**. This version cannot talk to v0.5.0-demo or earlier.

### Added
- **[Protocol 4](protocol/SPEC.md)**, shared by all versions: encrypted envelopes of two sizes without
  address or hop count, receipts that clear delivered copies, cancelling, weekly receive keys, shorter
  comparison of what two devices have, and `.dropnet` files.
- **App for iPhone, iPad and Mac** and **program for computers and Raspberry Pi**, which can also run
  without identity and only carry messages of others.
- **Programs that include Python** for Windows and Linux, and a carrier in one file for Linux computers that have it.
- **Local network** link next to Bluetooth, on Apple devices and computers.
- Storage reports, matching receipts when they return and lifetimes of 1, 3 or 7 days.
- One text to up to ten verified contacts as separate messages in separate chats.
- [Android release procedure](docs/ANDROID_RELEASE.md), optional external signing and
  a manual workflow for unsigned candidates. Application ID unchanged, version code 5.
- A Linux carrier waits when its clock is clearly wrong. Optional Bluetooth searches every
  4 seconds for a powered carrier that moves.
- Optional opening at login on Mac, off at first.
- Identities and verified contacts, contact codes scanned with the camera or pasted, safety numbers.
- Texts in English, Italian, French, Spanish, German and European Portuguese (machine-written translations,
  not yet checked by native speakers); a test report that the user shares by choice.
- [Shared test vectors](protocol/vectors/README.md), [nodes of different languages against each
  other](protocol/interop/README.md) and [a virtual Bluetooth bench](testbed/README.md).
- **[Small carrier in C](carrier/README.md)** for Bluetooth boards: it stores and passes on envelopes and
  receipts, without identity or keys. Tested on a computer only. Its Zephyr firmware has never run on a board.
- Background discovery on Android wakes the app when a neighbour is near, where the system allows it.
- Comparison of local policies in the [simulator](simulator/ENERGY_TRIAL.md#local-policy-comparisons).
- [User guide](docs/GUIDE.md).
- [Participation study](simulator/PARTICIPATION_STUDY.md): in simulated towns, how delivery changes when more or
  fewer people carry for others and when many phones go silent.

### Changed
- The apps and the computer program wait for a participation choice. The computer program
  asks once after updating, because earlier builds saved "on" without asking. Reports for sharing use major OS versions
  and elapsed times and omit device model and maker.
- A changed contact code needs confirmation even to keep the previous one.
  Outstanding sends to the earlier code can be stopped together. Copies already
  handed over may still arrive there.
- New screens: conversations, contacts and network; messages with their state and a way to cancel.
- **Running by itself:** optional start after a restart of an Android phone, resuming when Bluetooth
  returns, notification of a new message without its text or sender.
- If the keys can no longer be read, the app says so and never replaces them silently.
- Storage that keeps moving: limits per neighbour, a full device makes room, own messages are never
  evicted. Offers in random order; growing pauses when there is nothing new.
- **Shorter Bluetooth transfers:** only the last part of each frame waits for a confirmation where the system
  allows it. Android can handle up to two outgoing calls and asks for the faster radio mode.
- Imports on Apple devices write to storage in groups.
- New application icon on Android.
- CI builds the Android, Apple and computer versions, opens the Android app on emulators and lets nodes
  written in three languages meet. It also builds the C carrier and its firmware, checks downloaded
  dependencies against stored hashes and compares two builds of the Android app.
- A person's own delivery confirmation is kept even when the receipt table is full or the envelope was
  refused for carrying. A contact code that returns after a change must be confirmed again in every app.
- Long conversations on Android can be read in both directions and messages off the screen stay unread.
  Unreadable keys can be retried, damaged ones replaced on confirmation while chats are kept, and an
  interrupted erase resumes before anything is opened.
- Bluetooth on Android: crossed calls agree on one direction, service discovery gives up after 4 seconds
  and leaves time for incoming calls, and **Stop** checks that the choice was saved.
- The apps and the computer page say why nothing moves: participation paused, Bluetooth unavailable,
  messages held until the sender is verified, no completed meeting in the last hour. A travelling message
  shows how many times it was carried, in the same words everywhere.
- The Apple apps start their links before housekeeping and release due confirmations first.
- The C carrier reclaims space before an encounter, gives each neighbour a turn and stops if Bluetooth
  cannot confirm a disconnection in time.
- Linux looks again at once when a caller never subscribes and warns when Bluetooth address privacy is
  off or unknown.
- The specification and threat model describe what many changing visitors can displace from storage,
  with a [study script](simulator/scripts/store_trial.py).
- CI runs the minified Android app on emulators, compares version numbers and shared limits across the
  implementations, tests virtual Bluetooth in both roles and gathers unsigned candidates on version tags.

### Fixed
- Turning confirmations off, or removing a contact, now drops the confirmations still waiting at once, on
  every platform.
- Limits on imported files, stored copies, receive keys and full storage now follow the same rules in the
  three implementations. A new envelope is always tried for opening before it can be evicted.
- Bluetooth and local network links end cleanly after timeouts, refusals and lost connections. A computer
  whose system refuses a scan keeps answering calls, and local announcements cannot redirect calls.
- Confirmations waiting for a contact are dropped when that contact's key is replaced, also in data saved by
  earlier builds. A late reply can no longer change a message that has expired.
- A receipt for something never carried no longer takes the place of a more useful one.
- The local page of the computer program checks its session again before acting, shows failed changes and marks
  as read only messages that were displayed. It works better with keyboard, enlarged text and narrow windows.
- The command line keeps private text out of its errors, checks exported files and makes them private.
- The computer program needs much less memory when several meetings run together.
- Interoperability runs fail on invalid selections and on nodes that do not stop properly.
- Simulator: corrected timing, receipts and quotas, and a new [energy trial](simulator/ENERGY_TRIAL.md).
- Android and Apple apps upgrade their private database at first start. An older build may no
  longer open it afterwards.

### Removed
- Plaintext messages, including carrying those of older versions, and wire formats 1, 2 and 3.
  Demo messages are skipped. An in-place update can [leave the old plaintext on disk](docs/ANDROID_RELEASE.md#the-plaintext-demo).

### Still missing
- Evidence on radio range, battery use, background operation and power restrictions.
- External review of the design and the code.

## v0.5.0-demo

### Added
- **Battery-aware scanning:** hardware `ScanFilter` on the DropNet service UUID and a duty-cycled
  scan schedule (idle: 1 s every 10 s in LOW_POWER; for 60 s after a peer: 4 s on / 4 s off).
  Defaults come from the simulator energy model. *Unverified.*
- **Opt-in background participation:** a foreground service (`connectedDevice`) started only
  by the user, with a persistent notification and a Stop action. *Unverified on screen-off,
  Doze and OEM battery savers.*
- **Compact wire v2:** negotiated over a GATT capability characteristic; varint DATA header,
  optional bounded DEFLATE, 32-bit summary tokens, inventory digest, 5-byte fragment header,
  fragments sized from the negotiated MTU (up to 517 requested). Peers running v0.4.0-demo
  stay on v1. Codec measurements: about −57% bytes on air at 20-byte values, about −23% at
  larger MTUs. *Over-the-air behaviour unverified.*
- **Early close:** v2 links close as soon as both sides are done, instead of after 90 s.
- **Share target:** "Share → DropNet" pre-fills the composer from other apps (plain text,
  up to 512 bytes); nothing is sent automatically.
- **Simulator energy model** (off by default) with sourced parameters and a duty-cycle sweep.
  Model estimates, not measurements.

### Changed
- Release builds use R8 and resource shrinking (unsigned release APK ≈ 71 KB).
- Absolute 45 s transfer lifetime is enforced even while the BLE output queue is busy.
- CI Python reproduction timeout raised to 30 minutes.

### Still missing
- Physical three-phone relay test, range and energy measurements.
- Encryption and authentication: messages are **plaintext**.
- Background wake-on-match scanning.

## v0.4.0-demo

First public runnable demo: Python simulator (2,160 runs), local UDP demo,
Android foreground BLE prototype and SQLite/codec tests on emulator.
