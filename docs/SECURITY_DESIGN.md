# Security design: identities and sealed messages (wire v3)

Status (2026-12-23; unreleased, development version 0.6.0-dev): **unaudited, not verified on physical phones.** Interoperability is
tested only between the Kotlin core (JVM) and the Python reference (`simulator/dropnet/sealed.py`).
Do not rely on it for anything sensitive.

## Construction

- **Libraries, no custom primitives.** Android: Bouncy Castle `bcprov-jdk18on` 1.87,
  lightweight API only (`HPKE`, `Ed25519Signer`, `X25519PrivateKeyParameters`); the JCA provider
  is never registered. Python: `cryptography` 51.0.1 (`hazmat.primitives.hpke`, OpenSSL).
- **Keys.** Per install, independent Ed25519 (signing) and X25519 (HPKE receive) key pairs.
  `F = SHA-256("DropNet/contact/1" || EdPub || XPub)`; routing ID = `F[0:16]`.
  No rotation: a key change is a new identity and requires re-pairing.
- **Header** `H = 0x03 || dst16 || created varint(ms) || ttl varint(ms) || hopLimit u8`
  (canonical LEB128 as in wire v2; ttl 1 ms..7 days, hopLimit <= 16).
  Frame: `0xD3 || H || hops u8 || enc32 || ciphertext+tag16`.
- **Inner** `M = senderRoutingID16 || utf8Len u16be || UTF-8`;
  `sig = Ed25519("DropNet/sig/3" || H || recipientF || M)`;
  plaintext `M || sig || zeros`, padded to the smallest of 128 / 256 / 464 bytes.
  Max text: **382 UTF-8 bytes**; max frame 582 bytes (within the 586-byte DATA v2 bound).
  No compression (it would leak length).
- **Encryption.** HPKE Base (RFC 9180), DHKEM(X25519, HKDF-SHA256) / HKDF-SHA256 /
  ChaCha20-Poly1305, `info = "DropNet/hpke/3" || H`, empty AAD, fresh encapsulation per message.
  A test-only hook (Kotlin `ephemeralIkm`) fixes the ephemeral key for vectors.
- **Receive order.** Reject malformed, expired, or `created > now + 5 min`; decrypt; require the
  smallest bucket and zero padding; verify the signature against the **pinned key of a Verified
  contact** whose routing ID equals the inner sender; only then insert into the inbox and record
  `(sender, id)` until expiry + 5 min, in one SQLite transaction (policy: core `SealedReceive`).
  Before any decryption, copies addressed to this node pass `SealedOpenGate`: at most 64 per
  link and 256 per 10 minutes node-wide (monotonic clock), with a small reserve for each neighbour,
  charged per attempt; over budget they get ACK 0 and are not decrypted. Copies already known, or
  already found unreadable with the present contacts, are answered without using that budget. Failures are counted in a
  diagnostics table and never reserve inbox rows.
- **Relays** see the frame as opaque bytes, apply the existing queue/per-link/node-wide quotas and
  dedup by `id`, and change only `hops`. Because `H` is authenticated, TTL and hop limits are
  enforced as hard limits at decode time instead of being clamped.
- **Wire.** v3 is a bit in the existing GATT CAPS bitmap, selected only when both sides advertise
  it (nodes without an identity advertise v1/v2 only). Sealed frames are offered and accepted only
  on v3 links and are never converted to v1/v2. Recipients ACK sealed copies with status 1, whether
  or not they opened, exactly like a relay that stores them. The first hop count is random (0-3).
- **Contacts.** Pending / Verified / Key changed; only Verified enables send and receive.
  A different key under the petname of a never-verified Pending contact replaces it (still
  Pending: nothing was pinned); only a Verified contact moves to Key changed, keeping the old pin
  until the user re-verifies the new safety number (core `ContactRules`). Pairing
  by QR or pasted text `dropnet:1:` + base64url-nopad(EdPub || XPub); safety number = `F` as
  unpadded Base32 in groups of four. Petnames are local only.
- **Plaintext rule.** Legacy v1/v2 mode stays, labelled NON CIFRATO. The app refuses plaintext to
  any contact's routing ID, never sends own plaintext already queued for it, and drops incoming
  plaintext whose source claims a contact's routing ID.
- **Storage.** The 64-byte private key blob is wrapped with an Android Keystore AES-256-GCM key
  (not user-authentication bound, so background receive works), fresh IV per write, stored in
  `noBackupFilesDir`; `allowBackup="false"` in the manifest. An unreadable blob disables sealed
  messaging; it is never silently replaced.

## Threat model

Protects message **content and sender authenticity** against relays and BLE observers, and
against forged, replayed, re-addressed or tampered envelopes, provided both endpoints are intact
and the contact was verified correctly.

## Explicit non-protections

- **Metadata:** `dst` is a stable routing ID (recipient linkable across messages), plus the locally derived `id`,
  timing, created/ttl/hops and the size bucket are visible to relays.
- **BLE presence:** advertising reveals a DropNet node, its proximity and radio addresses.
- **No forward secrecy:** static X25519 keys; a later key compromise reveals recorded traffic.
- **Compromised device:** root, malware, an unlocked phone or the Keystore itself expose keys
  and messages; the attacker can impersonate the user.
- **No deniability:** the recipient holds a transferable Ed25519 signature.
- **Sybil / spam:** relays cannot read content; sealed spam and fake identities are limited only
  by existing quotas. Recipients drop unknown senders, after an HPKE decryption each; that cost
  is bounded by the open budget, which a flooder can also exhaust to delay genuine messages
  (they stay queued at the sender and are retried on later links).
- **QR substitution / wrong pairing:** pasting or scanning the wrong code pins the wrong key;
  only the safety-number comparison protects against it.
- **Delivery:** relays can drop or delay; no receipts. Post-quantum attacks, groups and
  plaintext mode are out of scope.

## Review hardening (2026-12-09)

- **Key validation at import:** Ed25519 keys must pass Bouncy Castle `validatePublicKeyFull`
  (canonical encoding, on curve, not small order, prime-order subgroup). X25519 keys must be
  canonical (u < p, top bit clear) and not of small order. Invalid codes are refused with an
  error; stored rows that fail validation are skipped, and any library error during `open` maps
  to `BAD_SIGNATURE` or a counted `sealed_error`, never a crash. Since 2026-12-16 the Python
  reference applies the same Ed25519 rule with a small pure-Python check
  (`simulator/dropnet/ed25519_check.py`: RFC 8032 decoding, reject the neutral point, require
  [L]P = neutral); both suites reject the shared list `invalid_public_keys.txt`.
- **Test-only ephemeral hook** is `internal` (`Sealed.sealWith`); the public `seal` always uses a
  fresh encapsulation.
- **Relay dedup by content:** each node derives the ID from the first 16 bytes of
  `SHA-256("DropNet/id/3" || H || body)`, interpreted as a big-endian UUID with
  all bits preserved. The relay key is `s:<lowercase UUID>`. Forwarding changes
  only the hop count, outside the hash. Recipients dedup by verified `(sender, id)`.
- **Clock rollback (revised 2026-12-16):** sealed admission uses max(wall clock, persisted
  high-water mark) for expiry/future checks and relay-queue expiry (core `SealedClock`). The mark
  is stored in its own table, never in the discard counters. It may lead the wall clock by at
  most 24 h: if it leads by more, the jump is treated as a glitch, the mark is reset to the wall
  clock and `clock_reset` is counted, so one bad forward jump cannot block reception
  permanently. Replay records are kept until 24 h after `expiry + 5 min`, so a jump within the
  bound neither blocks reception for longer than the jump nor erases records early.
  **Trade-off:** after a forward jump of more than 24 h that is later corrected, replay records
  pruned while the clock was ahead are gone, so a captured copy that is live again by the
  corrected clock could be delivered once more. A rollback of more than 24 h below the mark is
  likewise accepted as the new time. We prefer bounded recovery over fail-closed blocking;
  `SystemClock.elapsedRealtime` was not used because it resets at reboot and would not survive
  a restart.
- **Immutability:** keys, fingerprints, routing IDs, frame `dst`/`body` and the opened sender ID
  are returned as copies.
- **No plaintext fallback:** malformed sealed bytes and stripped capabilities (v2 or v1 links)
  make sealed frames fail; no path re-encodes them as v1/v2 (tested in `SealedHardeningTest`).
- **Not done:** an RFC 9180 appendix test vector for the BC suite was not added, because the exact
  vector bytes were not available offline. Interop is checked only against OpenSSL through Python.
