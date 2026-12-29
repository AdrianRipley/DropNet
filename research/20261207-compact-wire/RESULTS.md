# Compact wire v2: measurements (2026-12-07)

> Historical record. Protocol 4 replaced this format. The paths below refer to
> `v0.5.0-demo`. Read the old script with
> `git show v0.5.0-demo:simulator/scripts/measure_wire.py`.

Source: `simulator/scripts/measure_wire.py --sim --json research/20261207-compact-wire/measurements.json`
(base commit 641681a plus this change). Every byte count below is an exact serialized length from
`simulator/dropnet/wire.py`, which is byte-identical to `android/core` (shared vectors in
`simulator/tests/fixtures/wire_v2_vectors.txt`, also copied to `android/core/src/test/resources/`).
Fragment counts are computed for fixed ATT value sizes. **Nothing here was measured on BLE hardware;
fewer bytes/fragments is a proxy for airtime/energy, not a measured energy saving.**

## What changed (v2, opt-in, negotiated)

| Frame | v1 (frozen, still decoded) | v2 |
|---|---|---|
| DATA | `DNDT` magic 4 + ver 1 + flags 1 + 3 UUID 48 + created i64 8 + expires i64 8 + hops 1 + limit 1 + len u16 2 = **74 B header** | tag `0xD2` 1 + flags 1 + 3 UUID 48 + created varint (ms, 6 B for 2025 epochs) + TTL varint (4 B for 24 h) + hops 1 + limit 1 + len varint 1-2 = **63-64 B header**; flag bit0 = raw DEFLATE body |
| Summary | 16 B header + 8 B/token | tag 1 + varint count 1-3 + salt 8 + **4 B/token** |
| Digest (new) | - | 18-20 B: tag, count, salt, SHA256(salt ‖ sorted v1 tokens)[:8] |
| Fragment | 12 B header (magic 2, ver, flags, i32 id, u16 index, u16 count) | **5 B** (tag, u16 id, u8 index, u8 count) |

Selection: `wire.negotiate(local, peer)` / `WireVersion.negotiate` returns the highest common version;
a peer that advertised nothing is v1. All encoders default to v1, so nothing changes until the BLE
transport (owned elsewhere: `BleTransport.kt`) advertises and negotiates `{1,2}`. Decoders dispatch
on the first byte (`decode_data_any`, `DataWire.decodeAny`, `decode_summary_any`, `FragmentCodec.decode`);
v2 tags 0xD2/0xC2/0xC3/0xF2 cannot start a v1 frame (v1 starts with `D`=0x44).
Existing vectors (`data_vector.hex`, `compact_vectors.*`), the simulator `compact` policy and all
campaign fixtures are untouched.

## DATA frames (13-text synthetic IT/EN corpus, hand-written, no user data)

| text B | sim model (96+text) | v1 | v2 no-deflate | v2 | deflated | frags @20 v1→v2 | frags @182 v1→v2 | on-air @20 (frame+frag headers) v1→v2 |
|---:|---:|---:|---:|---:|:-:|---|---|---|
| 2 | 98 | 76 | 65 | 65 | no | 10→5 | 1→1 | 196→90 |
| 9 | 105 | 83 | 72 | 72 | no | 11→5 | 1→1 | 215→97 |
| 20 | 116 | 94 | 83 | 83 | no | 12→6 | 1→1 | 238→113 |
| 30 | 126 | 104 | 93 | 93 | no | 13→7 | 1→1 | 260→128 |
| 39 | 135 | 113 | 102 | 102 | no | 15→7 | 1→1 | 293→137 |
| 59 | 155 | 133 | 122 | 122 | no | 17→9 | 1→1 | 337→167 |
| 71 | 167 | 145 | 134 | 129 | yes | 19→9 | 1→1 | 373→174 |
| 86 | 182 | 160 | 149 | 140 | yes | 20→10 | 1→1 | 400→190 |
| 147 | 243 | 221 | 211 | 180 | yes | 28→12 | 2→2 | 557→240 |
| 250 | 346 | 324 | 314 | 230 | yes | 41→16 | 2→2 | 816→310 |
| 118 (repetitive) | 214 | 192 | 181 | 86 | yes | 24→6 | 2→1 | 480→116 |
| 36 (emoji) | 132 | 110 | 99 | 99 | no | 14→7 | 1→1 | 278→134 |
| 512 (`x`*512) | 608 | 586 | 576 | 72 | yes | 74→5 | 4→1 | 1474→97 |

Mean over the 11 "typical" texts (9..280 text bytes): text 78.64 B; v1 frame 152.64 B → v2 121.45 B
(**-20.4 %**); fragments at 20-byte values 19.45 → 8.55 (**-56 %**); on-air bytes incl. fragment headers
at 20 B values 386.09 → 164.18 (**-57.5 %**); at 182 B values 167.91 → 127.36 (-24.2 %); at 244/512 B
values 165.73/164.64 → 126.45 (-23.7 %/-23.2 %).
Header-only saving is 10-11 B/frame; DEFLATE wins only above ~60-70 text bytes for natural language
and is skipped otherwise (rule: compress only if strictly shorter). At the default 20-byte ATT value,
most of the win comes from the 12→5-byte fragment header (8 → 15 payload bytes per fragment).

## Summaries / inventories (UUID-string IDs)

| IDs | v0.2 inventory model | DNCS v1 | DNCS v2 | digest v2 | frags @20 v1→v2 |
|---:|---:|---:|---:|---:|---|
| 0 | 8 | 16 | 10 | 18 | 1→1 |
| 1 | 46 | 24 | 14 | 18 | 3→1 |
| 5 | 198 | 56 | 30 | 18 | 7→2 |
| 10 | 388 | 96 | 50 | 18 | 12→4 |
| 20 | 768 | 176 | 90 | 18 | 22→6 |
| 40 | 1528 | 336 | 170 | 18 | 42→12 |
| 100 | 3808 | 816 | 410 | 18 | 102→28 |
| 256 | 9736 | 2064 | 1035 | 19 | over 1024 B frame bound |

The digest (external-review idea 1) is implemented as a codec only: when both peers' digests for the
contact salt match, the full summary exchange can be skipped (18 B instead of 2×summary, e.g. 2×170 B
for 40 IDs). It is not wired into the simulator policy, so no delivery effect is claimed.

## Collision math

* **32-bit summary tokens** (`SHA256(salt‖id)[:4]`, the prefix of the v1 token). A candidate message
  not held by the peer is wrongly suppressed iff its token equals one of the peer's n tokens:
  P ≈ n / 2^32 per candidate per contact (n=40: 9.3e-9; n=1000: 2.3e-7; max n=65535: 1.5e-5).
  With c candidates, expected false suppressions per contact ≈ c·n/2^32. The salt changes per contact,
  so a suppressed message is independently re-offered at the next contact; no persistent loss.
  v1 tokens: n/2^64. This is not authentication; an adversary can still forge summaries (as in v1).
* **Digest**: false "same set" requires a 64-bit truncated SHA-256 collision (~2^-64 per comparison)
  or a v1-token collision within the sets (already the v0.3 approximation).
* **16-bit fragment transfer IDs**: only need uniqueness among concurrently reassembling transfers
  of one peer (Reassembler allows ≤2 per peer, keyed by peer+id+version). With random IDs the chance
  two concurrent transfers collide is 1/65536; a sequential per-link counter makes it 0. A collision
  is detected as conflicting count/duplicate and drops that frame (retry path), not silent corruption
  unless count and chunk bytes also coincide.
* **IDs not shortened**: message/source/destination stay full 16-byte UUIDs. Truncating them would
  save up to 24 B/frame but the Kotlin `Message` model, dedup and ACK matching use full UUIDs;
  a truncated destination collision would misdeliver. Rejected for now (review idea 2, binary IDs, is
  already the case in DATA; "short handle in non-first fragments" would save ≤1 B over the 2-byte v2 id).

## DEFLATE safety

Raw DEFLATE (RFC 1951) via stdlib `zlib` (wbits −15) and `java.util.zip` (`nowrap=true`), level 9.
Declared uncompressed length ≤512; inflation stops at length+1 and the frame is rejected unless output
equals the declared length, the stream ended, and no input bytes remain; compressed body must be
strictly shorter than the text. Vectors include a 4096→512 zip bomb, short output, trailing data,
garbage, and non-shrinking bodies; both suites reject all. Compressed bytes can differ between zlib
builds (e.g. Android's), so shared vectors require byte equality only for uncompressed frames;
compressed vectors are checked by decode on both sides (and Kotlin round-trip).

## Small simulator comparison (LABELLED: small, not the campaign)

5 seeds × {40,100,240} contacts, loss 0.25, capacity 65536, policies epidemic and compact (15 runs each
per variant), same generator/seeds as the campaign. Message size is monkeypatched only inside the script.
Caveat: campaign texts are `synthetic-<i>-` + 8..160 × `x`, which DEFLATE compresses unrealistically
well; the v2 row therefore overstates the compression share. Smaller frames fit more transfers into
the fixed 1024-byte contact budget, so delivery also rises; loss probability per frame is unchanged.

| variant | epidemic delivered / total B / B per delivered | compact delivered / total B (control) / B per delivered |
|---|---|---|
| legacy model (96 B metadata, DNCS v1) | 184 / 1,316,721 / 7156.1 | 212 / 1,258,325 (257,256) / 5935.5 |
| actual DNDT v1 (74 B) + DNCS v1 | 204 / 1,299,074 / 6368.0 | 221 / 1,237,534 (261,976) / 5599.7 |
| compact wire v2 (DATA v2 + DNCS v2) | 268 / 1,126,192 / 4202.2 | 317 / 950,439 (213,746) / 2998.2 |

## Open risks

* Not on hardware; energy is not measured. BLE link-layer overhead per fragment is not included.
* `BleTransport.kt` must still advertise `{1,2}` and call `WireVersion.negotiate`; until then v1 is used.
  `FragmentCodec.valueBytesForMtu(mtu)` / `wire.value_bytes_for_mtu` and the `fragmentVersion`
  parameter of `BoundedTransfer` (default v1) are ready for that wiring.
* Compression leaks length-of-compressed-text information (CRIME-style) once encryption exists;
  revisit before adding encryption, or disable via `compress=false`.
* Simulator `compact` policy and campaign still model v1; the v2 numbers above are script-only.
