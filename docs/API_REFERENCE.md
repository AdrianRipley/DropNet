<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet API Reference

Complete API documentation for the Kotlin core (`android/core`), the Python simulator (`simulator/dropnet`), and shared binary formats.

---

## Table of Contents

1. [Kotlin Core API (android/core)](#kotlin-core-api-androidcore)
   - [Transfer.kt — Fragmentation & Reassembly](#transferkt--fragmentation--reassembly)
   - [Protocol.kt — DataCodec, CompactCodec, Message](#protocolkt--datacodec-compactcodec-message)
   - [NodeStore.kt — SQLite Persistence](#nodestorekt--sqlite-persistence)
2. [Python Simulator API (simulator/dropnet)](#python-simulator-api-simulatordropnet)
   - [core.py — Store, Simulator, Contact, Message](#corepy--store-simulator-contact-message)
   - [compact.py — Compact Summary Codec](#compactpy--compact-summary-codec)
   - [local_node.py — UDP Loopback Prototype](#local_nodepy--udp-loopback-prototype)
3. [Shared Binary Formats](#shared-binary-formats)
   - [DATA (DNDT) Frame](#data-dndt-frame)
   - [Compact Summary (DNCS) Frame](#compact-summary-dncs-frame)
   - [Fragment (DF) Frame](#fragment-df-frame)
   - [App Envelope (Android)](#app-envelope-android)
4. [Version Compatibility Matrix](#version-compatibility-matrix)

---

## Kotlin Core API (android/core)

Package: `org.dropnet.core`

### Transfer.kt — Fragmentation & Reassembly

#### `FragmentCodec`

ATT-value framing, independent of Android Bluetooth implementation.

| Constant | Value | Description |
|----------|-------|-------------|
| `HEADER_BYTES` | 12 | Fragment header size |
| `MAX_FRAME_BYTES` | 1024 | Maximum app frame payload |
| `MAX_FRAGMENTS` | 128 | Maximum fragments per frame |
| `MAX_VALUE_BYTES` | 512 | Maximum ATT characteristic value |
| `MAGIC` | 0x4446 (`DF`) | Frame magic bytes |

**Functions**

```kotlin
fun fragment(
    frame: ByteArray,
    transferId: Int,
    maxValueBytes: Int = 20
): List<ByteArray>
```
- Splits `frame` (1..1024 bytes) into fragments fitting `maxValueBytes` (13..512)
- Returns list of fragment byte arrays with 12-byte header each
- Throws `IllegalArgumentException` if constraints violated

```kotlin
fun decode(value: ByteArray): Fragment
```
- Parses a single fragment, validates magic (`DF`), version (1), reserved (0)
- Returns `Fragment(transferId, index, count, payload)`
- Throws on invalid header, length, or index/count bounds

**Fragment Data Class**
```kotlin
data class Fragment(
    val transferId: Int,
    val index: Int,
    val count: Int,
    val payload: ByteArray
)
```

#### `Reassembler`

Bounded incomplete frame reassembly. Uses monotonic clock (not UTC).

```kotlin
class Reassembler(
    private val maxTransfers: Int = 8,
    private val maxPerPeer: Int = 2,
    private val timeoutMillis: Long = 10000,
)
```

| Parameter | Default | Range | Description |
|-----------|---------|-------|-------------|
| `maxTransfers` | 8 | 1..32 | Global incomplete transfers |
| `maxPerPeer` | 2 | 1..maxTransfers | Per-peer incomplete transfers |
| `timeoutMillis` | 10000 | 1..60000 | First-fragment timeout |

**Properties**
- `activeTransfers: Int` — Current incomplete assemblies
- `bufferedBytes: Int` — Total payload bytes buffered

**Methods**

```kotlin
fun expire(nowMillis: Long)
```
- Removes assemblies older than `timeoutMillis`
- Requires monotonic non-decreasing `nowMillis`

```kotlin
fun clearPeer(peer: String)
```
- Removes all assemblies for a peer (on disconnect)

```kotlin
fun clear()
```
- Removes all assemblies

```kotlin
fun accept(peer: String, fragment: ByteArray, nowMillis: Long): CompletedFrame?
```
- Processes a fragment; returns `CompletedFrame` when all fragments received
- Returns `null` for duplicates or incomplete
- Throws on conflicting fragments, count mismatch, or capacity exceeded

**CompletedFrame Data Class**
```kotlin
data class CompletedFrame(val transferId: Int, val bytes: ByteArray)
```

#### `BoundedTransfer`

Bounded whole-frame retry after missing application ACK. Caller paces fragments via GATT callbacks and matches ACK's message UUID before acknowledging.

```kotlin
class BoundedTransfer(
    frame: ByteArray,
    val transferId: Int,
    maxValueBytes: Int = 20,
    private val maxAttempts: Int = 2,
    private val ackTimeoutMillis: Long = 3000,
    private val lifetimeMillis: Long = 15000,
)
```

| Parameter | Default | Range | Description |
|-----------|---------|-------|-------------|
| `maxAttempts` | 2 | 1..3 | Whole-frame retry limit |
| `ackTimeoutMillis` | 3000 | 1..30000 | ACK wait per attempt |
| `lifetimeMillis` | 15000 | ackTimeout..60000 | Absolute deadline from start |

**Properties**
- `attempts: Int` — Attempts emitted (read-only)
- `finished: Boolean` — Transfer terminal state
- `succeeded: Boolean` — ACK received before deadline

**Methods**

```kotlin
fun start(nowMillis: Long): List<ByteArray>
```
- Begins transfer, returns initial fragment list
- Requires `nowMillis >= 0`, not already started

```kotlin
fun poll(nowMillis: Long, allowRetry: Boolean = true): List<ByteArray>
```
- Checks lifetime; returns retry fragments if `allowRetry` and timeout elapsed
- `allowRetry = false` when output queue busy (Android pattern)
- Returns empty list when finished or waiting

```kotlin
fun acknowledge(nowMillis: Long)
```
- Caller MUST validate ACK matches this transfer's message UUID first
- Marks `succeeded = true` if within lifetime and attempts not exhausted
- Late ACKs after deadline are rejected

```kotlin
fun reject()
```
- Marks transfer finished without success (e.g., explicit NACK)

---

### Protocol.kt — DataCodec, CompactCodec, Message

#### `Message`

Synthetic plaintext message. Timestamps are UTC epoch milliseconds.

```kotlin
data class Message(
    val id: UUID,
    val source: UUID,
    val destination: UUID,
    val created: Long,
    val expires: Long,
    val text: String,
    val hops: Int = 0,
    val hopLimit: Int = 8,
)
```

**Constraints**
- `0 <= created < expires`
- `0 <= hops <= hopLimit <= 255`
- `text` UTF-8 ≤ 512 bytes

**Methods**
```kotlin
fun isLive(now: Long): Boolean = now >= created && now < expires
fun forwarded(now: Long): Message
```
- Increments `hops`, validates message is live and hop limit not reached

#### `DataCodec`

Actual DATA bytes (74-byte header + ≤512 bytes text). Not the simulator's assumed 96-byte metadata.

| Constant | Value | Description |
|----------|-------|-------------|
| `HEADER_BYTES` | 74 | Fixed header size |
| `MAX_BYTES` | 586 | HEADER + 512 max text |
| `MAGIC` | 0x444E4454 (`DNDT`) | Frame magic |

**Wire Format (Big Endian)**

| Offset | Bytes | Field |
|--------|-------|-------|
| 0 | 4 | `DNDT` |
| 4 | 1 | Version: `1` |
| 5 | 1 | Reserved: `0` |
| 6 | 16 | Message UUID |
| 22 | 16 | Source UUID |
| 38 | 16 | Destination UUID |
| 54 | 8 | Created (UTC ms, signed) |
| 62 | 8 | Expires (UTC ms, signed) |
| 70 | 1 | Hops (unsigned) |
| 71 | 1 | Hop limit (unsigned) |
| 72 | 2 | Text byte length (0..512) |
| 74 | variable | UTF-8 text |

**Methods**

```kotlin
fun encode(message: Message): ByteArray
```
- Returns complete DATA frame

```kotlin
fun decode(frame: ByteArray): Message
```
- Structural validation only

```kotlin
fun decodeForReceive(frame: ByteArray, now: Long): Message
```
- Adds network admission checks: `hops > 0` and `isLive(now)`

#### `CompactCodec`

Byte-compatible with Python v0.3 DNCS format, including unsigned token order.

| Constant | Value | Description |
|----------|-------|-------------|
| `HEADER_BYTES` | 16 | Fixed header |
| `TOKEN_BYTES` | 8 | Per fingerprint |
| `MAX_TOKENS` | 65535 | Max tokens per frame |
| `MAX_BYTES` | 524304 | Header + MAX_TOKENS × 8 |
| `MAGIC` | 0x444E4353 (`DNCS`) | Frame magic |

**Wire Format**

| Offset | Bytes | Field |
|--------|-------|-------|
| 0 | 4 | `DNCS` |
| 4 | 1 | Version: `1` |
| 5 | 1 | Kind: `1` |
| 6 | 2 | Token count (unsigned) |
| 8 | 8 | Salt (raw unsigned 64-bit) |
| 16 | 8×count | Tokens (strictly increasing, unsigned order) |

**Methods**

```kotlin
fun fingerprint(id: String, salt: Long): Long
```
- Returns first 8 bytes of SHA-256(salt_be || UTF8(id))
- `id`: 1..128 UTF-8 bytes
- `salt`: raw 64-bit (all bit patterns valid)

```kotlin
fun encodeSummary(salt: Long, tokens: Collection<Long>): ByteArray
```
- Deduplicates, sorts by unsigned value
- Returns complete DNCS frame

```kotlin
fun decodeSummary(frame: ByteArray): Summary
```
- Validates magic, version, kind, count, length, token order
- Returns `Summary(salt, tokens)`

```kotlin
fun planFrames(ids: Collection<String>, salt: Long, quota: Int): List<ByteArray>
```
- **Fixed schedule decided before transmission**
- Sorts tokens by unsigned value
- Empty inventory or quota < 24 → empty list
- Complete summary repeated twice if both copies fit quota
- Otherwise one bounded summary with lowest tokens that fit

**Summary Data Class**
```kotlin
data class Summary(val salt: Long, val tokens: List<Long>) {
    fun contains(id: String): Boolean = CompactCodec.fingerprint(id, salt) in tokens
}
```

---

### NodeStore.kt — SQLite Persistence

```kotlin
class NodeStore(
    context: Context,
    name: String,
    val nodeId: UUID,
    private val capacity: Int = 65536,
    private val dedupCapacity: Int = 256
) : SQLiteOpenHelper(context, name, null, 1)
```

**Tables**
- `queue(id PK, created, expires, body BLOB, size)` — Relay queue
- `seen(seq PK, id UNIQUE, expires)` — Dedup cache (bounded by count + expiry)
- `inbox(seq PK, id, received, body BLOB)` — Delivered messages (latest 100)
- `identity(id)` — Node UUID persistence

**Acceptance Enum**
```kotlin
enum class Acceptance(val wire: Int) {
    REJECTED(0), RELAY(1), DELIVERED(2), DUPLICATE(3)
}
```

**Methods**

```kotlin
@Synchronized fun accept(message: Message, now: Long = System.currentTimeMillis()): Acceptance
```
- Returns acceptance state after atomic transaction
- Expires queue/seen before admission
- Checks dedup (seen ∪ queue)
- Enforces capacity (queue bytes ≤ capacity)
- Destination → inbox (bypasses queue capacity)
- Relay → queue
- Evicts oldest `seen` entries beyond `dedupCapacity`
- Truncates inbox to 100 entries

```kotlin
@Synchronized fun queued(now: Long = System.currentTimeMillis()): List<Message>
```
- Returns live queue messages ordered by `created, id`

```kotlin
@Synchronized fun inventory(now: Long = System.currentTimeMillis()): List<String>
```
- Returns `queue.id ∪ seen.id` (live IDs only, delivery audit excluded)

```kotlin
@Synchronized fun inbox(): List<Message>
```
- Returns delivered messages newest first

```kotlin
@Synchronized fun usedBytes(): Long
```
- Returns `SUM(queue.size)`

---

## Python Simulator API (simulator/dropnet)

### core.py — Store, Simulator, Contact, Message

#### Constants

```python
METADATA_BYTES = 96  # Assumed constant overhead (NOT actual wire format)
```

#### `Message`

```python
@dataclass(frozen=True)
class Message:
    id: str
    source: str
    destination: str
    created: float
    expires: float
    text: str
    hops: int = 0
    hop_limit: int = 8

    @property
    def size(self):
        return METADATA_BYTES + len(self.text.encode('utf-8'))
```

**Validation** (in `__post_init__`)
- IDs/names: non-empty UTF-8 ≤ 128 bytes
- `text`: UTF-8 ≤ 512 bytes
- `0 <= created < expires` (finite)
- `0 <= hops <= hop_limit <= 255`

#### `Store`

Bounded logical queue and dedup cache, persisted atomically in SQLite.

```python
class Store:
    def __init__(self, path, node, capacity=65536, dedup_capacity=2048)
```

| Parameter | Description |
|-----------|-------------|
| `path` | SQLite file path |
| `node` | Node name (string) |
| `capacity` | Queue byte limit (payload + METADATA_BYTES) |
| `dedup_capacity` | Max retained dedup entries |

**Tables**
- `config(node, capacity, dedup_capacity)` — Immutable on reopen
- `queue(id PK, source, destination, created, expires, text, hops, hop_limit, size)`
- `seen(id PK, expires, ordinal)` — Ordinal for oldest-admitted eviction
- `deliveries(id, time, created)` — Append-only audit (outside quota)
- `state(key PK, value)` — `peak` queue bytes, `ordinal` counter

**Properties**
- `used` — Current queue bytes
- `peak` — Historical max queue bytes

**Methods**

```python
def expire(self, now)
```
- Deletes expired queue and seen entries

```python
def messages(self, now)
```
- Returns live queue messages as `Message` objects, ordered by `created, id`

```python
def inventory(self, now) -> frozenset[str]
```
- Returns `queue.id ∪ seen.id` (live only)

```python
def accept(self, message, now) -> str
```
Returns one of:
- `'ttl_rejected'` — Expired at admission
- `'duplicates'` — ID in seen ∪ queue
- `'storage_rejected'` — Queue full (relay only)
- `'local_delivery'` — Destination accepts
- `'accepted_transfers'` — Relay accepts

```python
def deliveries(self) -> list[tuple[str, float, float]]
```
- Returns `(id, delivery_time, created)` from audit table

```python
def check(self)
```
- Asserts invariants (capacity, dedup count, SQLite integrity)

#### `Contact`

```python
@dataclass(frozen=True)
class Contact:
    start: float
    a: str
    b: str
    duration: float
    rate: float
    budget: int
    loss: float = 0.0
```

**Validation**
- Finite non-negative `start, duration, rate`; `rate > 0`
- `budget >= 0` integer
- `0 <= loss <= 1`
- `a != b`

#### `Simulator`

Contact snapshots, sequential half-duplex, independent completion events.

```python
class Simulator:
    def __init__(self, stores, policy='epidemic', loss_seed=0, trace=False)
```

| Policy | Description |
|--------|-------------|
| `'epidemic'` | Forward all candidates both directions |
| `'direct'` | Only forward to destination |
| `'inventory'` | Exchange full ID snapshots (v0.2) |
| `'compact'` | Exchange salted fingerprints (v0.3+) |
| `'prophet'` | PRoPHET-style delivery predictability |
| `'spray_and_wait'` | Spray copies, then wait |
| `'bubble_rap'` | Bubble Rap social forwarding |

**Methods**

```python
def run(self, messages=(), contacts=(), horizon=math.inf) -> Counter
```
- Processes events chronologically to `horizon`
- Returns `counters` with all metrics

**Key Counters**
| Counter | Description |
|---------|-------------|
| `generated` | Messages created |
| `source_local_delivery` | Source = destination |
| `source_accepted_transfers` | Source relay accepted |
| `source_storage_rejected` | Source queue full |
| `source_ttl_rejected` | Source expired |
| `attempts` | DATA transfer initiated |
| `attempted_bytes` | Payload bytes attempted |
| `completed_transfers` | Transfer completions |
| `local_delivery` | Application deliveries |
| `duplicates` | Dedup hits |
| `lost_transfers` | Loss draws |
| `ttl_rejected` | Expired at transfer time |
| `hop_rejected` | Hop limit reached |
| `storage_rejected` | Relay queue full |
| `budget_rejected` | Contact budget/duration exceeded |
| `control_attempts` | Inventory/compact frames sent |
| `control_bytes` | Control bytes sent |
| `control_losses` | Control frames lost |
| `failed_handshakes` | Inventory handshake failures |
| `inventory_skips` | Candidates suppressed by inventory |
| `compact_summary_received` | Compact summaries received |
| `compact_fallback_directions` | Directions with no summary |
| `compact_partial_frames` | Partial summaries sent |
| `compact_repeat_frames` | Complete summaries repeated |
| `pending_control_attempts` | In-flight at horizon |

```python
@property
def pending_control_attempts(self) -> int
```
- In-flight control completions at observation horizon

---

### compact.py — Compact Summary Codec

Binary inventory summaries shared by simulation and local transport.

```python
HEADER = struct.Struct('>4sBBHQ')
MAGIC = b'DNCS'
VERSION = 1
KIND = 1
TOKEN_BYTES = 8
MAX_TOKENS = 65535
MAX_FRAME_BYTES = HEADER.size + MAX_TOKENS * TOKEN_BYTES
MAX_MODELED_DATA_BYTES = 608  # 512 payload + 96 metadata
```

#### `fingerprint(message_id, salt) -> bytes`
- 8-byte token: SHA-256(salt_be || UTF8(id))[:8]
- `salt`: unsigned 64-bit
- `message_id`: 1..128 UTF-8 bytes

#### `Summary` (dataclass)
```python
@dataclass(frozen=True)
class Summary:
    salt: int
    tokens: frozenset[bytes]

    def contains(self, message_id) -> bool
```

#### `encode_summary(salt, tokens) -> bytes`
- `tokens`: iterable of 8-byte values
- Deduplicates, sorts by unsigned value
- Returns packed frame

#### `decode_summary(frame) -> Summary`
- Validates magic, version, kind, count, length, strict token order
- Returns `Summary`

#### `plan_frames(ids, salt, quota) -> list[bytes]`
- **Fixed schedule decided before transmission**
- Returns 0, 1, or 2 frames per direction
- Complete inventory repeated twice if both fit
- Otherwise one bounded summary with lowest tokens
- Empty if no tokens or quota < 24

#### `control_budget(budget, duration, rate) -> int`
- Control allowance = min(budget//4, max(0, budget - 608))
- 608 = max modeled DATA size
- Effective budget = min(budget, floor(duration * rate))

#### `contact_salt(ordinal, start, a, b) -> int`
- Deterministic per-contact nonce
- JSON: `[ordinal, start, a, b]` → SHA-256[:8] as unsigned 64-bit
- Independent of loss RNG

---

### local_node.py — UDP Loopback Prototype

Local-only executable transport probe; not Bluetooth or secure transport.

#### Constants
```python
HEADER = struct.Struct('>4sQBH')
MAGIC = b'DNLP'
SUMMARY, DATA = 1, 2
MAX_DATAGRAM = 8192
MAX_WIRE_HOPS = 65535
```

#### Wire Envelope
```python
def packet(session, kind, body) -> bytes
def unpack_packet(data) -> (session, kind, body)
```
| Offset | Bytes | Field |
|--------|-------|-------|
| 0 | 4 | `DNLP` |
| 4 | 8 | Session (unsigned 64-bit) |
| 12 | 1 | Kind (1=SUMMARY, 2=DATA) |
| 13 | 2 | Body length |
| 15 | variable | Body |

#### Message Encoding (JSON)
```python
def encode_message(message) -> bytes  # JSON body
def decode_message(data) -> Message
```
- Hop fields limited to uint16 for wire

#### `LocalNode`

```python
class LocalNode:
    def __init__(self, store, sock)
```

**Methods**

```python
def begin(self, peer_port, session, summary_quota=128) -> dict
```
- Snapshots queue, plans compact frames
- Returns `{'frames': n, 'queued': m}`

```python
def send(self, kind, body) -> int
```
- Sends datagram to peer
- Updates counters

```python
def send_summaries(self) -> dict
```
- Sends all planned summary frames
- Returns `{'datagrams': n, 'bytes': m}`

```python
def offer(self, max_bytes=8192) -> dict
```
- Offers DATA messages filtered by received summaries
- Returns `{'datagrams': n, 'bytes': m, 'skipped': s, 'fallback': bool}`

```python
def receive(self, data, address)
```
- Processes incoming datagram
- Validates session/peer
- Updates store, counters, events

```python
def drain(self, timeout=0.05) -> dict
```
- Receives up to 256 datagrams or timeout
- Returns `{'received': n}`

```python
def command(self, cmd) -> dict
```
JSON command interface:
- `'begin'` — Start contact
- `'seed'` — Inject local message
- `'summaries'` — Send summary frames
- `'offer'` — Send DATA offers
- `'drain'` — Receive loop
- `'drop'` — Inject loss for testing
- `'malformed'` — Inject malformed frame
- `'status'` — Full state dump
- `'stop'` — Shutdown

---

## Shared Binary Formats

### DATA (DNDT) Frame

**Android Core / Kotlin** — `DataCodec.encode/decode`

```
┌────────────────────────────────────────────────────────────────────┐
│ 74-byte fixed header                                              │
├──────┬─────┬─────┬────────┬────────┬────────┬──────┬──────┬──────┤
│ 4    │ 1   │ 1   │ 16     │ 16     │ 16     │ 8    │ 8    │ 1    │
│ DNDT │ ver │ rsv │ msg_id │ src_id │ dst_id │created│expires│hops │
├──────┼─────┼─────┼────────┼────────┼────────┼──────┼──────┼──────┤
│ 0    │ 4   │ 5   │ 6      │ 22     │ 38     │ 54   │ 62   │ 70   │
└──────┴─────┴─────┴────────┴────────┴────────┴──────┴──────┴──────┘
                                                                   │
                    ┌─────────────────────────────────────────────┘
                    ▼
         ┌──────┬──────┬────────────────────────┐
         │ 1    │ 1    │ 2                      │
         │hoplim│text_│ UTF-8 text             │
         │     │ len  │ (exactly text_len bytes)│
         └──────┴──────┴────────────────────────┘
            71    72     74
```

- All integers big-endian
- `created`, `expires`: signed 64-bit UTC milliseconds
- `hops`, `hop_limit`: unsigned 8-bit
- `text_len`: unsigned 16-bit (0..512)
- Max frame: 586 bytes

### Compact Summary (DNCS) Frame

**Shared Kotlin/Python** — `CompactCodec` / `compact.py`

```
┌────────────────────────────────────────────────────────────────────┐
│ 16-byte header                                                    │
├──────┬─────┬─────┬──────┬────────────────────────────────────────┤
│ 4    │ 1   │ 1   │ 2    │ 8                                       │
│ DNCS │ ver │kind │count │ salt                                    │
├──────┼─────┼─────┼──────┼────────────────────────────────────────┤
│ 0    │ 4   │ 5   │ 6    │ 8                                       │
└──────┴─────┴─────┴──────┴────────────────────────────────────────┘
                                                                   │
         ┌─────────────────────────────────────────────────────────┘
         ▼
┌────────────────────────────────────────────────────────────────────┐
│ 8-byte tokens × count (strictly increasing, unsigned order)       │
├────────┬────────┬────────┬────────┬────────┬────────┬────────┬─────┤
│token 0 │token 1 │token 2 │token 3 │ ...    │token N-1            │
├────────┼────────┼────────┼────────┼────────┼────────┼────────┼─────┤
│ 16     │ 24     │ 32     │ 40     │        │ 16+8*(N-1)          │
└────────┴────────┴────────┴────────┴────────┴────────┴────────┴─────┘
```

- `ver = 1`, `kind = 1`
- `count`: unsigned 16-bit (0..65535)
- `salt`: raw unsigned 64-bit (all bit patterns valid)
- Token = first 8 bytes of SHA-256(salt_be || UTF8(message_id))
- Tokens sorted by **unsigned** comparison
- Max frame: 524,304 bytes (16 + 8×65535)

### Fragment (DF) Frame

**Android Core** — `FragmentCodec`

```
┌────────────────────────────────────────────────────────────────────┐
│ 12-byte header                                                    │
├──────┬─────┬─────┬──────────┬────────┬────────┬──────────────────┤
│ 2    │ 1   │ 1   │ 4          │ 2      │ 2      │ variable       │
│ DF   │ ver │ rsv │ transferId │ index  │ count  │ payload        │
├──────┼─────┼─────┼──────────┼────────┼────────┼──────────────────┤
│ 0    │ 2   │ 3   │ 4          │ 8      │ 10     │ 12             │
└──────┴─────┴─────┴──────────┴────────┴────────┴──────────────────┘
```

- `ver = 1`, `rsv = 0`
- `transferId`: raw 32-bit (scoped to peer/contact)
- `index`: zero-based, unsigned 16-bit
- `count`: total fragments, unsigned 16-bit (1..128)
- `payload`: non-empty, max `maxValueBytes - 12`
- At default 20-byte ATT value: 8 bytes payload/fragment
- Max app frame: 1024 bytes → 74 fragments at MTU=20

### App Envelope (Android)

One-byte type prefix before fragmentation:

| Type | Value | Body |
|------|-------|------|
| HELLO | 1 | Sender node UUID (16 bytes) |
| SUMMARY | 2 | Complete DNCS frame |
| DATA | 3 | Complete DNDT frame |
| ACK | 4 | Message UUID (16) + status (1) |

**ACK Status**
| Value | Meaning |
|-------|---------|
| 0 | Rejected |
| 1 | Relay accepted (durable) |
| 2 | Destination accepted (durable) |
| 3 | Duplicate retained |

---

## Version Compatibility Matrix

| Component | Simulator (Python) | Android Core (Kotlin) | Android App | Local Prototype |
|-----------|-------------------|----------------------|-------------|-----------------|
| **Message ID** | String (1..128 UTF-8) | UUID (canonical string) | UUID | String |
| **Time** | Abstract seconds (float) | UTC ms (signed 64-bit) | UTC ms | Wall-clock seconds |
| **DATA Format** | Abstract (METADATA_BYTES=96) | **DNDT** (74-byte header) | DNDT | JSON + envelope |
| **Compact Summary** | **DNCS** v0.3 ✓ | **DNCS** v0.3 ✓ | DNCS v0.3 | DNCS v0.3 |
| **Inventory (v0.2)** | Full ID frames | Not implemented | Not implemented | Not implemented |
| **Fragmentation** | N/A (full messages) | **DF** (12-byte header) | DF + GATT | DNLP envelope |
| **Transport** | Discrete events, half-duplex | BLE GATT (ATT 20 bytes) | BLE GATT | UDP loopback |
| **Retry** | Per-contact, full message | **BoundedTransfer** (2 attempts) | BoundedTransfer | N/A |
| **ACK** | Implicit (simulator) | Explicit app ACK (4 types) | App ACK | N/A |
| **Storage** | SQLite (queue + seen + audit) | SQLite (queue + seen + inbox) | NodeStore | SQLite (same schema) |
| **Dedup** | Expiry + count (oldest-admit) | Expiry + count (256) | 256 + queue IDs | 256 |

### Wire Compatibility Notes

- **DNCS (Compact Summary)**: Byte-identical between Python v0.3+, Kotlin, and local prototype. Test vectors in `compact_vectors.json`.
- **DNDT (DATA)**: Android-only format. Simulator uses abstract 96-byte metadata. Local prototype uses JSON.
- **DF (Fragment)**: Android-only. Not used in simulator or local prototype.
- **DNLP (Local envelope)**: Local prototype only. Not used elsewhere.

### Test Vectors

- `android/core/src/test/resources/compact_vectors.json` — 4 DNCS fixtures (empty, Unicode, multi-token, max ID)
- `android/core/src/test/resources/data_vector.hex` — 1 DNDT fixture
- `simulator/tests/fixtures/compact_vectors.json` — Same 4 DNCS fixtures

---