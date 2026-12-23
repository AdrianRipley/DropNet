# Changelog

All releases are experimental pre-releases for synthetic messages only.
"Unverified" means not yet tested on physical phones.

## Unreleased (0.6.0-dev)

Not on any phone yet: checked with JVM tests, on emulators without radio, and on simulated radio
links with a local bench that is not in this repository.

### Added
- **Sealed messages (wire v3):** identities, verified contacts, content encrypted for the
  recipient and signed. The cryptography has had **no external review**.
- **A usable main screen:** contact picker, received messages, own messages with the number of
  neighbours that took them and a Cancel button, network status, drafts that survive rotation.
- **Self-sustaining node:** optional start after a phone restart, participation that resumes by itself
  when Bluetooth returns, notification for a new sealed message (without its text).
- **Lost identity:** if the keys can no longer be read, the app says so and never replaces them
  silently.
- App icon.

### Changed
- **Storage that keeps moving:** 512 copies; relayed copies stay at most 48 h, and a full phone makes room
  by replacing copies from the neighbour that occupies most, or that already had two hours.
- **Complete inventories** on v2/v3 links, offers in random order, known copies answered before
  any quota: no message can be kept out for ever by the others.
- **Growing pauses** between encounters with the same neighbour when there is nothing new.
- Own messages last 3 days with hop limit 11 (were 24 hours and 8).
- **Less to observe:** random ID on every link, random first hop count, recipients answer like
  relays, sealed message ID derived from its content.
- Plaintext messages can be written only in test builds. Plaintext of released versions is still relayed.
- CI also builds the release, runs lint, and opens the app on Android 10 and 15 emulators.

### Still missing
- Any test on physical phones: radio, range, battery, Doze and manufacturer battery savers.
- External review of the cryptography.
- Delivery receipts from the recipient, camera scanning of contact codes, other platforms.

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
