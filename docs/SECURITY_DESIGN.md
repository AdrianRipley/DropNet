# Security design: identities and sealed messages (wire v3)

Status (2026-12-09): **unaudited, not verified on physical phones.** Interoperability is
tested only between the Kotlin core (JVM) and the Python reference (`simulator/dropnet/sealed.py`).
Do not rely on it for anything sensitive.

## Construction

- **Libraries, no custom primitives.** Android: Bouncy Castle `bcprov-jdk18on` 1.87,
  lightweight API only (`HPKE`, `Ed25519Signer`, `X25519PrivateKeyParameters`); the JCA provider
  is never registered. Python: `cryptography` 51.0.1 (`hazmat.primitives.hpke`, OpenSSL).
- **Keys.** Per install, independent Ed25519 (signing) and X25519 (HPKE receive) key pairs.
  `F = SHA-256("DropNet/contact/1" || EdPub || XPub)`; routing ID = `F[0:16]`.
  No rotation: a key change is a new identity and requires re-pairing.
- **Header** `H = 0x03 || dst16 || id16 || created varint(ms) || ttl varint(ms) || hopLimit u8`
  (canonical LEB128 as in wire v2; ttl 1 ms..7 days, hopLimit <= 16, `id` random).
  Frame: `0xD3 || H || src16 (all zero) || hops u8 || enc32 || ciphertext+tag16`.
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
  `(sender, id)` until expiry + 5 min, in one SQLite transaction. Failures are counted in a
  diagnostics table and never reserve inbox rows.
- **Relays** see the frame as opaque bytes, apply the existing queue/per-link/node-wide quotas and
  dedup by `id`, and change only `hops`. Because `H` is authenticated, TTL and hop limits are
  enforced as hard limits at decode time instead of being clamped.
- **Wire.** v3 is a bit in the existing GATT CAPS bitmap, selected only when both sides advertise
  it (nodes without an identity advertise v1/v2 only). Sealed frames are offered and accepted only
  on v3 links and are never converted to v1/v2. Recipients ACK delivered sealed copies with status
  1 (not 2) so the previous hop does not learn who the recipient is.
- **Contacts.** Pending / Verified / Key changed; only Verified enables send and receive. Pairing
  by QR or pasted text `dropnet:1:` + base64url-nopad(EdPub || XPub); safety number = `F` as
  unpadded Base32 in groups of four. Petnames are local only.
- **Plaintext rule.** Legacy v1/v2 mode stays, labelled NON CIFRATO. The app refuses plaintext to
  any contact's routing ID, suppresses own queued plaintext to it, and drops incoming plaintext
  whose source claims a contact's routing ID.
- **Storage.** The 64-byte private key blob is wrapped with an Android Keystore AES-256-GCM key
  (not user-authentication bound, so background receive works), fresh IV per write, stored in
  `noBackupFilesDir`; `allowBackup="false"` in the manifest. An unreadable blob disables sealed
  messaging; it is never silently replaced.

## Threat model

Protects message **content and sender authenticity** against relays and BLE observers, and
against forged, replayed, re-addressed or tampered envelopes, provided both endpoints are intact
and the contact was verified correctly.

## Explicit non-protections

- **Metadata:** `dst` is a stable routing ID (recipient linkable across messages), plus `id`,
  timing, created/ttl/hops and the size bucket are visible to relays.
- **BLE presence:** advertising reveals a DropNet node, its proximity and radio addresses.
- **No forward secrecy:** static X25519 keys; a later key compromise reveals recorded traffic.
- **Compromised device:** root, malware, an unlocked phone or the Keystore itself expose keys
  and messages; the attacker can impersonate the user.
- **No deniability:** the recipient holds a transferable Ed25519 signature.
- **Sybil / spam:** relays cannot read content; sealed spam and fake identities are limited only
  by existing quotas. Recipients drop unknown senders, after an HPKE decryption each.
- **QR substitution / wrong pairing:** pasting or scanning the wrong code pins the wrong key;
  only the safety-number comparison protects against it.
- **Delivery:** relays can drop or delay; no receipts. Post-quantum attacks, groups and
  plaintext mode are out of scope.

## Review hardening (2026-12-09)

- **Key validation at import:** Ed25519 keys must pass Bouncy Castle `validatePublicKeyFull`
  (canonical encoding, on curve, not small order, prime-order subgroup). X25519 keys must be
  canonical (u < p, top bit clear) and not of small order. Invalid codes are refused with an
  error; stored rows that fail validation are skipped, and any library error during `open` maps
  to `BAD_SIGNATURE` or a counted `sealed_error`, never a crash. The Python reference checks only
  the X25519 rule.
- **Test-only ephemeral hook** is `internal` (`Sealed.sealWith`); the public `seal` always uses a
  fresh encapsulation.
- **Relay dedup by content:** relays key sealed copies by `s:<id>:<SHA-256(H || body)[0:16]>`
  (hops excluded), with at most 2 stored copies per clear id, so junk reusing a learned id cannot
  pre-empt the genuine copy. Recipients still dedup by verified `(sender, id)`.
- **Clock rollback:** sealed admission uses max(wall clock, persisted high-water mark) for
  expiry/future checks and replay-record pruning. A clock that jumped far ahead makes later
  messages look expired until real time catches up (a deliberate fail-closed trade-off).
- **Immutability:** keys, fingerprints, routing IDs, frame `dst`/`body` and the opened sender ID
  are returned as copies.
- **No plaintext fallback:** malformed sealed bytes and stripped capabilities (v2 or v1 links)
  make sealed frames fail; no path re-encodes them as v1/v2 (tested in `SealedHardeningTest`).
- **Not done:** an RFC 9180 appendix test vector for the BC suite was not added, because the exact
  vector bytes were not available offline. Interop is checked only against OpenSSL through Python.
