# DropNet reference simulator v0.1

Goal: complete a reproducible offline store-carry-forward experiment before hardware exists.
Use Python >=3.11 standard library. This reference core validates protocol logic;
an eventual native Android implementation will need a port and shared conformance vectors.
Do not claim this Python module is directly usable as native Kotlin.

Model:
- Discrete chronological encounter events between named nodes; no hidden global route oracle.
- Message IDs unique, source/destination, creation and absolute expiry (seconds), UTF-8 text <=512 bytes,
  hop count and configurable hop limit. Fixed, explicitly assumed metadata size for wire accounting.
- Unicast only in this milestone. No encryption, signatures, anonymity, public SOS trust, actual BLE,
  battery model or physical mobility calibration. Clearly mark these unimplemented.
- Node queue persisted in SQLite on disk, reopen on restart; bounded payload+metadata storage.
  Explicit drop-new policy; expire before admissions. Bound dedup state too (e.g. expiry + capacity).
  Dedup means no duplicate application delivery while retained; explain bounded-cache tradeoff.
- Baseline epidemic forwarding among honest participants versus direct-delivery baseline.
  Budget contact bytes, finite duration and rate; failed transfers consume bytes/time.
  No partial durable transfers (all-or-nothing abstract transport), configurable loss probability.
  Sequential half-duplex transmission; do not allow packet to hop backwards in time.
  Destination acceptance must occur strictly before expiry. Include deterministic contact ordering.
  Transport counters separate attempts, accepted transfers, duplicates, lost transfers, byte budget,
  TTL/hop/storage rejection and local delivery. Delivery recorded at recipient, not relay receipt.
  Store acknowledgments need not propagate globally; do not make source know delivery magically.

Mandatory deterministic scenarios and assertions:
1 A->B, A goes offline, B closes/reopens persistent store, then B->C; one delivery, exact latency.
2 disconnected components: zero delivery.
3 expired before encounter AND expires during transfer: zero delivery.
4 repeated contacts/cycles: no duplicate app delivery; retained dedup survives restart.
5 tiny storage: explicit rejection, storage bound upheld.
6 100% link loss: zero delivery, retry bytes accounted.
7 zero/insufficient contact budget: no delivery.
8 hop limit enforced; destination-hop semantics documented.
9 malformed/oversize UTF-8 message rejection (512 bytes, not characters).
10 direct delivery as comparison, and no same-contact multi-hop artifact.

Stochastic campaign: at least 30 paired seeds per condition, 20 nodes, 40 generated messages,
fixed horizon, synthetic encounters with several contact densities and loss probabilities.
Both policies must use identical exogenous contacts/messages per seed. Specify loss RNG coupling;
do not imply exact same random losses if algorithms consume randomness differently.
Report per-run counts and aggregate delivery fraction, run-to-run spread and 95% confidence interval
over independent seeded runs, delivered-only median latency with survivor-bias caveat,
attempted bytes per generated/delivered message, peak queue bytes. No fabricated radio values.
Include storage-limited sweep and convergence/paired comparisons if practical.

Outputs: JSON/CSV metrics, event trace of relay restart demo, static self-contained HTML report
with SVG plots (no dependencies, no network) and an Italian interpretation in README or report.
Use timestamped output folders, never overwrite prior results. Preserve input seeds/config.
All report numbers must be derived from actual runs. Include command, environment/version,
source SHA256 manifest and schema/assumptions. Tests must check invariants and regressions.

## v0.2 inventory comparison (2026-11-08)

Add `inventory` policy, retain `direct` and `epidemic` unchanged. Each accepted contact
snapshots both queues and unexpired IDs in queue UNION bounded seen cache, including
locally delivered IDs still retained. No global ledger/oracle. Exchange two inventory
frames, a->b then b->a, sequentially sharing the contact byte/time budget and loss
probability. Frame size = 8 header bytes + sum(2 + max(32, UTF8 ID length)).
The 32-byte padded ID field is an explicit conservative abstract representation;
it avoids evaluating only tiny synthetic IDs. No claim of BLE measured overhead.
If either frame cannot fit or is lost, abort this contact, without payload or fallback;
only attempted frames consume budget/time, even when lost. At successful completion
of both frames, filter snapshot payload candidates against peer inventory. No payload
received during this contact is offered back. Preserve expiry, hop and storage checks.
Inventory snapshots may become stale; do not secretly query receiver state at send time.

Keep legacy payload counters unchanged for exact baseline regression. Add separate
control attempts/completions/losses/bytes/time, inventory skips and failed-handshake
counts; total attempted bytes/time MUST include data and inventory, even failed frames.
Support pause/resume during handshake and payload; expose pending control attempts.
Document full-budget reservation at attempt start, as in v0.1.

Test queue/seen union, expired IDs, dedup retention and eviction, restart, both-direction
inventory, no payload before both success, frame loss at both stages, insufficient budget
and duration, exact control+data accounting, UTF8 sizes, expiry during exchange,
no new same-contact offers and single-shot vs paused execution.

Rerun original 18 conditions x30 seeds with ALL THREE policies =1620 runs. Keep generator,
ordering, loss model and seeds unchanged. Check all direct/epidemic legacy metrics equal
saved v0.1 results in fixtures/baselines/v0.1/runs.json. Report inventory vs epidemic
paired delivery delta, TOTAL bytes delta, relative total traffic change (ratio of totals),
payload/control breakdown, duplicates and handshake failure counts. Also keep direct
reference. Same seed does not imply same losses on corresponding attempts. Statistical
intervals describe seeded synthetic runs, not real-world uncertainty. Save all inputs,
hashes, new timestamped outputs and HTML report; never overwrite old results.

## v0.3 compact, loss-tolerant summaries (2026-11-08)

Retain all three older policies unchanged; add `compact`. Use a real, shared
binary codec: 16-byte header (magic, version, kind, token count, 64-bit salt)
and 8-byte SHA-256-derived salted fingerprints. These are not full identifiers:
a fingerprint collision can suppress a new message. This is not authentication.
The format is network byte order `>4sBBHQ`: magic `DNCS`, version 1, kind 1,
unique token count, unsigned salt; tokens strictly increasing, eight bytes each.
Fingerprint = SHA256(salt as 8 big-endian bytes || UTF-8 ID)[:8]. Decode rejects
bad magic/version/kind, length mismatch, duplicate or unsorted tokens. No frame
is emitted if not even one token fits. Equal fingerprints merge as one token;
their collision risk is part of the stated approximation, not resolved by IDs.
Salt changes per contact without consuming the loss RNG. Summaries include only
contact-start queue UNION live bounded seen state, never the delivery audit.
The simulator salt is the first eight SHA256 bytes of compact UTF-8 JSON
[contact ordinal, start, endpoint a, endpoint b], as an unsigned big-endian
integer. Both endpoints use that contact salt; decoders read the transmitted
salt and do not require identical host-side JSON number formatting.

Effective contact bytes B=min(byte budget, floor(duration*rate)). Control allowance
is min(B//4, max(0,B-608)), split equally between directions; 608 is the existing
maximum modeled DATA size, not an actual radio packet size. Empty inventories
send nothing. If a complete summary fits twice in its directional allowance,
send it twice unconditionally; otherwise send one summary with the lowest salted
fingerprints that fit. A partial summary makes no claim about omitted IDs.
There are no free ACKs and no loss-dependent retry decision. Charge every frame,
including both repeated copies, to the same byte/time/loss model as before.

Receive each direction independently. After control attempts, suppress DATA only
when a successfully received peer summary contains its fingerprint. Without a
peer summary, use ordinary epidemic forwarding. Never abort DATA solely because
control was lost. Preserve candidate snapshots, scheduling, expiry, hop, storage,
and loss assumptions. Log control cap, received summaries, skips and fallback;
support paused execution. Tests must include malformed codec, partial samples,
collision injection, unilateral/bilateral control loss, unconditional repetition,
budget/time bounds, restart, expiry and pause/resume.

Run the original 18 conditions x30 seeds with all four policies =2160 runs.
Compare every prior field/counter of all 1620 v0.2 runs and preserve the 90 input
files byte-for-byte. Report compact versus BOTH epidemic and inventory with
paired delivery/total-byte intervals, ratios of total traffic, and pooled total
bytes per delivered message (including zero-delivery runs). Keep source manifests
and previous results immutable. Do not tune on the reported campaign or select
only favorable scenarios. Smaller frames do not lower the model's per-frame loss
probability; savings are byte/time savings, not measured radio reliability.

Reality step: run a separate-process, loopback-only UDP proof with independent
SQLite stores and the same compact summary codec, actual serialized datagrams,
synthetic content, relay restart, loss injection and dedup. Save results and
actual datagram-byte counts separately from simulator accounting. It is not BLE,
not Android, and not authenticated/encrypted. A future native implementation can
reuse the documented format and conformance vectors; hardware validation remains
necessary before any claims about range, background behavior or energy.

## v0.6 local abuse limits (2026-12-09)

Optional, **off by default** so every saved campaign is unchanged (`Store(..., limits=None)`,
`Simulator(..., encounter_max_messages=None, offer_shuffle_seed=None)`):

- `StoreLimits(max_messages, max_ttl, max_hop_limit, evict)`: queue entry cap; stored expiry
  clamped to `now + max_ttl` (peer value not trusted); hop limit lowered to `max_hop_limit`,
  copies with more hops refused (`hop_rejected`); with `evict`, rank-based eviction instead of
  drop-new for relayed copies (they never evict each other: every ranking field is
  sender-chosen), while an own message (generated here, hops = 0) may evict relayed copies,
  soonest expiry, then most hops, then ID. Own messages are never evicted. Destination copies never enter the queue. Evictions are
  counted in `Store.evicted`. The limits are not persisted in the SQLite config row.
- `encounter_max_messages`: per contact, a receiver stores at most this many new relay
  copies (`accepted_transfers` results; deliveries to itself are exempt). Checked when
  planning the next offer; skipped offers count as `encounter_budget_rejected`.
- `offer_shuffle_seed`: per-contact random candidate order from a separate RNG (the loss
  RNG is not consumed). Experimental; not used on Android.

Android defaults are tabled in docs/ANDROID.md. Since 2026-12-23 they differ from the options
above: a full phone replaces relayed copies by neighbour share and local age, relayed copies stay at
most 48 h, and pauses between encounters grow. The simulator models none of this; the Kotlin
`DeliveryEngineTest` runs whole encounters with the real policies instead. None of this is authentication or Sybil resistance.
Small flood scenario: `scripts/abuse_flood.py`, results in
`research/20261209-abuse-limits/RESULTS.md`.

## v0.4 compact wire v2 (2026-12-07)

Opt-in, negotiated binary formats in `dropnet/wire.py` and `android/core/.../WireV2.kt`:
DATA v2 (tag 0xD2, varint times/length, optional bounded raw DEFLATE), DNCS v2 summaries
(4-byte tokens), inventory digest (0xC3) and 5-byte fragment header (0xF2). v1 formats, vectors,
the `compact` policy and all campaign fixtures are unchanged; decoders dispatch on the first byte.
Shared vectors: `tests/fixtures/wire_v2_vectors.txt`. Layout, collision math and measurements:
`research/20261207-compact-wire/RESULTS.md`. Not measured on BLE hardware.

### Wire v2 over GATT: negotiation (2026-12-08, Android only)

Smallest safe mechanism, implemented in `android/core/.../GattLink.kt` (JVM-tested) and wired
in `BleTransport.kt`. **Not verified on physical phones.**

- A v2-capable GATT server adds characteristic `73ead004-…` (CAPS, read+write). Reading it
  returns `CA <bitmap>` (bit0 = v1, bit1 = v2; unknown bits ignored).
- The client, after connect, calls `requestMtu(517)` (3-s fallback to MTU 23), discovers,
  reads CAPS and writes `CB <version>` (write-with-response) **before** subscribing to TX.
  v2 is used only after the server confirms that write. The server accepts one SELECT per
  link, before subscription.
- Default is v1: a v0.4.0-demo server has no CAPS characteristic, a v0.4.0-demo client never
  writes it, and malformed/unreadable CAPS falls back to v1. v1 links keep v1 frames,
  20-byte `DF` fragments and the 13..20-byte server write check.
- On v2 links: fragments `F2` sized `min(MTU-3, 512)` (20 bytes until a larger MTU is
  reported); server writes accepted only in `6..min(MTU-3, 512)`; DATA `D2`; summaries `C2`.
  After HELLO each side sends app kind 5 (DIGEST, frame `C3`). A receiver whose own inventory
  digest under the peer's salt matches skips summaries and offers nothing; otherwise it sends
  its v2 summaries. Each side sends app kind 6 (DONE, empty) after its last offer; when both
  sides are done and no output/ACK is pending the link closes immediately (v1 links keep the
  90-s contact limit). Digest collision is safe: the other side still sends summaries or
  offers, and duplicates are acknowledged as such.

## Wire v3 sealed messages (2026-12-09; unreleased, after v0.5.0-demo)

Unaudited, not verified on phones. Full construction and non-protections:
`docs/SECURITY_DESIGN.md`; reference codec `dropnet/sealed.py` (optional `cryptography`
>= 47 with HPKE; tested with 51.0.1); Kotlin `android/core/.../Sealed.kt`. The simulator
campaign does not import it and its outputs are unchanged.

- DATA v3: `0xD3 | H | hops u8 | enc32 || ct || tag16`,
  `H = 0x03 | dst16 | created varint ms | ttl varint ms (1 ms..7 d) | hopLimit u8 (<=16)`.
  The ID is not transmitted: it is the first 16 bytes of `SHA-256("DropNet/id/3" || H || body)`.
- Inner `senderRoutingID16 | len u16be | UTF-8`, Ed25519 over
  `"DropNet/sig/3" || H || recipientF || M`; padded to 128/256/464 bytes; text <= 382 bytes.
- HPKE Base X25519/HKDF-SHA256/ChaCha20-Poly1305, `info = "DropNet/hpke/3" || H`.
- Negotiated as CAPS bit 3; only on v3 links; relays: opaque, same quotas, dedup by id,
  TTL/hop limits enforced as hard limits (header is authenticated, so never clamped).
- Shared vectors `tests/fixtures/sealed_v3_vectors.txt` (identical Android copy): k2p is
  sealed by Kotlin with a fixed test ephemeral key and opened by Python; p2k is sealed by
  Python and opened by Kotlin. Regenerate with `scripts/gen_sealed_vectors.py`.
- Shared `tests/fixtures/invalid_public_keys.txt` (identical Android copy): Ed25519 and X25519
  public keys both implementations must reject (small order, mixed order, non-canonical, off
  curve). Python checks Ed25519 with the pure-Python `dropnet/ed25519_check.py`.
- `sealed.receive` mirrors Kotlin `SealedReceive` (dedup by verified sender and id).
- Executed: `python3 -m unittest discover -s tests` (sealed tests skip without
  `cryptography`; the key check runs without it) and the Kotlin JVM tests `:core:test`.
  The Android instrumentation APK, including `RelaySelfTest`'s sealed path, runs on emulators in
  the Android workflow: see its result. Nothing is verified on phones; the cryptography is unaudited.
