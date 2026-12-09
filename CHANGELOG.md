# Changelog

All releases are experimental pre-releases for synthetic messages only.
"Unverified" means not yet tested on physical phones.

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
