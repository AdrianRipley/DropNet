<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet Architecture Diagrams

Mermaid diagrams for system context, containers, components, sequences, and deployment.

---

## Table of Contents

1. [System Context Diagram](#system-context-diagram)
2. [Container Diagram](#container-diagram)
3. [Component Diagram](#component-diagram)
4. [Sequence Diagrams](#sequence-diagrams)
   - [Message Flow (Store-Carry-Forward)](#message-flow-store-carry-forward)
   - [Contact Exchange (Compact Summaries)](#contact-exchange-compact-summaries)
   - [Contact Exchange (Inventory v0.2)](#contact-exchange-inventory-v02)
   - [Restart Recovery](#restart-recovery)
   - [Android BLE Transport](#android-ble-transport)
5. [Deployment Diagram](#deployment-diagram)

---

## System Context Diagram

```mermaid
C4Context
title System Context — DropNet v0.4

Person(user, "User", "Participates with synthetic text messages")
System_Boundary(b0, "DropNet System") {
    System(sim, "Simulator (Python)", "Offline reference model, campaigns, validation")
    System(android, "Android App", "Foreground BLE transport demo")
    System(core, "Android Core (Kotlin/JVM)", "Shared protocol: Transfer, Compact, Codec, NodeStore")
    System(local, "Local Prototype (Python)", "UDP loopback, process restart demo")
}

System_Ext(ble, "Bluetooth LE", "Radio transport (GATT)")
System_Ext(sqlite, "SQLite", "Local persistence")
System_Ext(gh, "GitHub", "Source, issues, releases, CI")

Rel(user, android, "Installs APK, sends synthetic messages")
Rel(user, sim, "Runs campaigns, validates")
Rel(user, local, "Runs local demo (A→B→C restart)")
Rel(android, ble, "GATT write/notify, ATT 20 bytes")
Rel(android, sqlite, "Queue, dedup, inbox, identity")
Rel(sim, sqlite, "Per-node stores, campaigns")
Rel(local, sqlite, "Independent per-process stores")
Rel(core, android, "Provides Transfer, Compact, DataCodec, NodeStore")
Rel(core, sim, "Conformance: Compact codec (DNCS)")
Rel(gh, sim, "Source, fixtures, workflows")
Rel(gh, android, "Source, Gradle, APK artifacts")
```

---

## Container Diagram

```mermaid
C4Container
title Container Diagram — DropNet v0.4

Container_Boundary(sim, "Simulator (Python)") {
    Container(core_py, "dropnet/core.py", "Python 3.11+", "Store, Simulator, Contact, Message, policies")
    Container(compact_py, "dropnet/compact.py", "Python 3.11+", "DNCS codec: fingerprint, plan_frames, control_budget")
    Container(inventory_py, "dropnet/inventory.py", "Python 3.11+", "v0.2 full-ID inventory frames")
    Container(local_py, "dropnet/local_node.py", "Python 3.11+", "UDP loopback, DNLP envelope, JSON messages")
    ContainerDb(sqlite_sim, "SQLite (per node)", "File per node", "queue, seen, deliveries, state")
}

Container_Boundary(android, "Android (Kotlin/JVM)") {
    Container(core_kt, "android/core", "Kotlin 1.9, JVM", "Transfer, Reassembler, BoundedTransfer, DataCodec, CompactCodec, Message")
    Container(nodestore, "NodeStore", "Android SQLite", "queue, seen, inbox, identity tables")
    Container(bletransport, "BleTransport", "Android BLE APIs", "GATT server/client, advertising, scanning, fragmentation")
    Container(ui, "Demo UI (MainActivity)", "Android Views", "Participation toggle, message input, status display")
    Container(selftest, "SelfTestInstrumentation", "AndroidJUnitRunner", "Native persistence, codec, restart test")
}

Container_Boundary(shared, "Shared Specifications") {
    Container(protocol, "docs/PROTOCOL.md", "Markdown", "Wire formats, clocks, ACK, compatibility")
    Container(spec, "simulator/SPEC.md", "Markdown", "Simulator assumptions, campaign parameters")
    Container(threat, "docs/THREAT_MODEL.md", "Markdown", "Adversaries, trust boundaries, gaps")
    Container(vectors, "compact_vectors.json", "JSON/TSV", "Cross-language DNCS test vectors")
}

Rel(core_py, sqlite_sim, "Reads/writes")
Rel(compact_py, core_py, "Used by Simulator (compact policy)")
Rel(inventory_py, core_py, "Used by Simulator (inventory policy)")
Rel(local_py, sqlite_sim, "Independent per-process stores")
Rel(local_py, compact_py, "Uses DNCS codec")
Rel(core_kt, nodestore, "Uses for persistence")
Rel(bletransport, core_kt, "Uses Transfer, CompactCodec, DataCodec")
Rel(bletransport, nodestore, "Accepts messages, queues relay")
Rel(ui, bletransport, "Starts/stops participation")
Rel(selftest, nodestore, "Tests persistence, restart")
Rel(selftest, core_kt, "Tests codec conformance")
Rel(core_kt, protocol, "Implements")
Rel(core_py, protocol, "Implements (DNCS shared)")
Rel(compact_py, protocol, "Implements")
Rel(vectors, core_kt, "Conformance tests")
Rel(vectors, core_py, "Conformance tests")
```

---

## Component Diagram

```mermaid
C4Component
title Component Diagram — Transport, Store, Codec, Policy

Container_Boundary(core_kt, "android/core (Kotlin)") {
    Component(fragment_codec, "FragmentCodec", "Kotlin", "ATT framing: 12-byte header, max 128 fragments, 1024-byte frame")
    Component(reassembler, "Reassembler", "Kotlin", "Bounded reassembly: 8 global, 2/peer, 10s timeout, monotonic clock")
    Component(bounded_transfer, "BoundedTransfer", "Kotlin", "Whole-frame retry: 2 attempts, 3s ACK timeout, 15s lifetime")
    Component(data_codec, "DataCodec", "Kotlin", "DNDT encode/decode: 74-byte header + ≤512B UTF-8")
    Component(compact_codec, "CompactCodec", "Kotlin", "DNCS encode/decode/planFrames: 16-byte header + 8B tokens")
    Component(message, "Message", "Kotlin", "UUID ids, UTC ms, hops, hopLimit, 512B text limit")
}

Container_Boundary(nodestore, "NodeStore (Android SQLite)") {
    Component(queue_table, "queue table", "SQL", "id PK, created, expires, body BLOB, size")
    Component(seen_table, "seen table", "SQL", "seq PK, id UNIQUE, expires, ordinal for LRU eviction")
    Component(inbox_table, "inbox table", "SQL", "seq PK, id, received, body BLOB (latest 100)")
    Component(identity_table, "identity table", "SQL", "Node UUID persistence across restarts")
    Component(accept, "accept()", "Kotlin", "Atomic txn: expire → dedup → capacity → queue/inbox → evict seen")
    Component(inventory, "inventory()", "Kotlin", "queue.id ∪ seen.id (live only)")
}

Container_Boundary(bletransport, "BleTransport") {
    Component(link, "Link (peer state)", "Kotlin", "GATT, ready, peerId, seq, queue, assembler, transfer, summaries")
    Component(advertise, "Advertising", "Android BLE", "Service UUID, connectable, low power")
    Component(scan, "Scanning", "Android BLE", "Filtered by service UUID, balanced mode")
    Component(gatt_client, "GATT Client", "Android BLE", "Connect → discover → notify → write fragments")
    Component(gatt_server, "GATT Server", "Android BLE", "RX write, TX notify, CCC subscription")
    Component(contact_fsm, "Contact FSM", "Kotlin", "HELLO → summaries (2s) → DATA offers → ACK polling → close")
}

Container_Boundary(sim_py, "Simulator (Python)") {
    Component(store, "Store", "Python", "SQLite: queue, seen (ordinal), deliveries, state(peak, ordinal)")
    Component(simulator, "Simulator", "Python", "Event queue (heapq), policies, RNG, counters, trace")
    Component(contact_model, "Contact", "Python", "start, a, b, duration, rate, budget, loss")
    Component(message_model, "Message", "Python", "String IDs, float seconds, METADATA_BYTES=96")
    Component(policy_epidemic, "Epidemic", "Python", "Forward all snapshot candidates both directions")
    Component(policy_direct, "Direct", "Python", "Only forward to destination")
    Component(policy_inventory, "Inventory", "Python", "Two frames (a→b, b→a), 8+Σ(2+max(32,ID)), abort on loss")
    Component(policy_compact, "Compact", "Python", "DNCS: control_budget, contact_salt, plan_frames, independent directions")
    Component(policy_prophet, "PRoPHET", "Python", "Delivery predictability metrics")
    Component(policy_spray, "SprayAndWait", "Python", "Spray copies, then wait for destination")
    Component(policy_bubble, "BubbleRap", "Python", "Social centrality forwarding")
}

Rel(bounded_transfer, fragment_codec, "Uses for fragmentation")
Rel(reassembler, fragment_codec, "Uses for decoding")
Rel(link, bounded_transfer, "Creates per DATA message")
Rel(link, reassembler, "Reassembles inbound fragments")
Rel(link, compact_codec, "Encodes/decodes summaries")
Rel(link, data_codec, "Encodes/decodes DATA")
Rel(link, nodestore, "accept(), queued(), inventory()")
Rel(contact_fsm, link, "Manages per-peer Link lifecycle")
Rel(gatt_client, link, "Callbacks → link.receive/sent")
Rel(gatt_server, link, "Callbacks → link.receive/sent")
Rel(simulator, store, "accept(), messages(), inventory(), deliveries()")
Rel(simulator, policy_epidemic, "Selects candidates")
Rel(simulator, policy_direct, "Selects candidates")
Rel(simulator, policy_inventory, "Selects candidates + control exchange")
Rel(simulator, policy_compact, "Selects candidates + DNCS control")
Rel(policy_compact, compact_codec, "fingerprint, planFrames, decode")
Rel(policy_inventory, contact_model, "Exchanges inventory frames")
```

---

## Sequence Diagrams

### Message Flow (Store-Carry-Forward)

```mermaid
sequenceDiagram
    autonumber
    participant A as Node A (Sender)
    participant B as Node B (Relay)
    participant C as Node C (Recipient)
    participant StoreA as SQLite A
    participant StoreB as SQLite B
    participant StoreC as SQLite C

    Note over A,C: Initial state: C unreachable
    A->>StoreA: Create message (id=M1, src=A, dst=C, hops=0)
    StoreA-->>A: accepted_transfers (queued)
    
    Note over A,B: Contact A↔B begins
    A->>B: HELLO (A's UUID)
    B->>A: HELLO (B's UUID)
    
    par Compact Summary Exchange
        A->>B: SUMMARY (DNCS frame, salt=S1)
        B->>A: SUMMARY (DNCS frame, salt=S1)
    end
    
    Note over A,B: A filters candidates using B's summary
    A->>B: DATA (DNDT frame, M1, hops=1)
    B->>StoreB: accept(M1, hops=1)
    StoreB-->>B: RELAY (queued, dedup updated)
    B->>A: ACK (status=1, relay accepted)
    A->>StoreA: Mark M1 relay-custody (local policy)
    
    Note over A: A goes offline / screen off
    Note over B: B restarts (process death)
    B->>StoreB: Reopen (queue persists, M1 retained)
    
    Note over B,C: Contact B↔C begins
    B->>C: HELLO (B's UUID)
    C->>B: HELLO (C's UUID)
    
    par Compact Summary Exchange
        B->>C: SUMMARY (DNCS frame, salt=S2)
        C->>B: SUMMARY (DNCS frame, salt=S2)
    end
    
    Note over B,C: B offers M1 (C's summary doesn't contain M1)
    B->>C: DATA (DNDT frame, M1, hops=2)
    C->>StoreC: accept(M1, hops=2)
    StoreC-->>C: DELIVERED (inbox, delivery audit)
    C->>B: ACK (status=2, destination accepted)
    B->>StoreB: Mark M1 delivered (local policy, retain until expiry)
    
    Note over B,C: Repeat contact B↔C (C already has M1)
    B->>C: DATA (DNDT frame, M1, hops=2)
    C->>StoreC: accept(M1)
    StoreC-->>C: DUPLICATE (dedup hit)
    C->>B: ACK (status=3, duplicate retained)
```

### Contact Exchange (Compact Summaries)

```mermaid
sequenceDiagram
    autonumber
    participant A as Node A
    participant B as Node B
    participant StoreA as Store A
    participant StoreB as Store B
    participant Compact as CompactCodec

    Note over A,B: Contact starts at t=0, duration=8s, budget=1024B, rate=128B/s
    Note over A,B: Control allowance = min(1024/4, 1024-608) = 256B total, 128B per direction
    
    A->>StoreA: inventory(now) → {M1, M2, M3, ..., M20}
    B->>StoreB: inventory(now) → {M5, M6, M7, ..., M25}
    
    A->>Compact: planFrames({M1..M20}, salt=S, quota=128)
    B->>Compact: planFrames({M5..M25}, salt=S, quota=128)
    
    Note over Compact: S = contact_salt(ordinal, start, "A", "B")
    Note over Compact: 128B fits 14 tokens (16+14*8=128)
    Note over Compact: A sends lowest 14 fingerprints, B sends lowest 14
    
    A->>B: SUMMARY frame (16+14*8=128B)
    B->>A: SUMMARY frame (16+14*8=128B)
    
    alt Both summaries received (no loss)
        A->>Compact: decodeSummary(B's frame) → Summary(S, tokens_B)
        B->>Compact: decodeSummary(A's frame) → Summary(S, tokens_A)
        
        A->>StoreA: queued() → candidates
        B->>StoreB: queued() → candidates
        
        Note over A: For each candidate, if summary_B.contains(id) → skip
        Note over B: For each candidate, if summary_A.contains(id) → skip
        
        A->>B: DATA for non-skipped candidates
        B->>A: DATA for non-skipped candidates
    else A's summary lost (loss draw)
        B->>Compact: decodeSummary(A's frame) → Summary(S, tokens_A)
        A receives nothing → no summary for B
        
        B filters using A's summary
        A falls back: forwards ALL candidates (epidemic)
        
        B->>A: DATA for filtered candidates
        A->>B: DATA for ALL candidates
    end
    
    Note over A,B: Each direction independent; missing summary = suppress none
    Note over A,B: Complete small summary repeated twice if both copies fit
```

### Contact Exchange (Inventory v0.2)

```mermaid
sequenceDiagram
    autonumber
    participant A as Node A
    participant B as Node B
    participant StoreA as Store A
    participant StoreB as Store B

    Note over A,B: Contact starts, inventory policy
    Note over A,B: Two sequential frames: A→B then B→A
    Note over A,B: Frame cost = 8 + Σ(2 + max(32, UTF8(ID))) per ID
    Note over A,B: Either frame loss = ABORT contact (no payload, no fallback)
    
    A->>StoreA: inventory(now) → IDs_A (queue ∪ seen)
    B->>StoreB: inventory(now) → IDs_B (queue ∪ seen)
    
    A->>B: INVENTORY frame (IDs_A)
    alt Frame fits budget/duration AND no loss
        B receives IDs_A snapshot
        B->>A: INVENTORY frame (IDs_B)
        alt Frame fits budget/duration AND no loss
            A receives IDs_B snapshot
            
            Note over A,B: Both succeeded → filter candidates
            A->>StoreA: queued() → candidates_A
            B->>StoreB: queued() → candidates_B
            
            A filters: skip if id in IDs_B
            B filters: skip if id in IDs_A
            
            A->>B: DATA for filtered candidates_A
            B->>A: DATA for filtered candidates_B
        else Frame loss OR doesn't fit
            Note over A,B: ABORT — no payload exchanged
        end
    else Frame loss OR doesn't fit
        Note over A,B: ABORT — no payload exchanged
    end
    
    Note over A,B: Snapshots taken at contact START
    Note over A,B: Received/new copies during contact NOT added to offers
    Note over A,B: No live receiver query; snapshots can be stale
```

### Restart Recovery

```mermaid
sequenceDiagram
    autonumber
    participant A as Node A (Sender)
    participant B as Node B (Relay)
    participant C as Node C (Recipient)
    participant StoreB as SQLite B (persisted)

    Note over A,B,C: Initial relay: A→B succeeds, B persists M1
    A->>B: DATA (M1, hops=1)
    B->>StoreB: accept(M1) → RELAY (queue + seen)
    B->>A: ACK (status=1)
    StoreB-->>B: M1 durable on disk (queue + seen + WAL)
    
    Note over B: App process dies (crash, OOM, user swipe, reboot)
    Note over StoreB: SQLite file intact (queue, seen, identity)
    
    B->>StoreB: Reopen (onCreate/onUpgrade/onOpen)
    StoreB-->>B: Validates identity matches nodeId
    StoreB-->>B: Queue has M1 (expires future), seen has M1
    
    Note over B,C: New contact B↔C (A absent)
    B->>StoreB: inventory(now) → includes M1
    B->>C: SUMMARY (includes fingerprint(M1))
    C->>B: SUMMARY (does not contain M1)
    
    Note over B: Filters using C's summary → M1 not skipped
    B->>C: DATA (M1, hops=2)
    C->>StoreC: accept(M1) → DELIVERED (inbox + audit)
    C->>B: ACK (status=2)
    
    Note over B,C: Repeat contact B↔C
    B->>C: DATA (M1, hops=2)  # Still in queue until expiry
    C->>StoreC: accept(M1) → DUPLICATE (seen hit)
    C->>B: ACK (status=3)
    
    Note over B: M1 remains in queue+seen until expires
    Note over B: After dedup eviction (capacity 256), M1 could be delivered again
```

### Android BLE Transport

```mermaid
sequenceDiagram
    autonumber
    participant AppA as App A (Client)
    participant AppB as App B (Server)
    participant GATTA as GATT Client A
    participant GATTB as GATT Server B
    participant StoreA as NodeStore A
    participant StoreB as NodeStore B

    Note over AppA,AppB: App starts: advertise + scan (service UUID)
    
    AppA->>GATTA: scan (filtered)
    AppB->>GATTB: advertise (connectable)
    GATTA->>GATTB: CONNECT
    GATTB-->>GATTA: CONNECTED
    GATTA->>GATTB: Discover services
    GATTB-->>GATTA: Service + RX/TX + CCC
    GATTA->>GATTB: Write CCC (enable notify on TX)
    GATTB-->>GATTA: CCC success
    
    Note over AppA,AppB: GATT ready → Link.activate()
    AppA->>AppB: HELLO (UUID_A) via FragmentCodec (20B ATT values)
    AppB->>AppA: HELLO (UUID_B) via FragmentCodec
    
    Note over AppA,AppB: Both receive HELLO → peerId set
    AppA->>StoreA: inventory() → IDs
    AppB->>StoreB: inventory() → IDs
    AppA->>CompactCodec: planFrames(IDs_A, random_salt, 128)
    AppB->>CompactCodec: planFrames(IDs_B, random_salt, 128)
    AppA->>AppB: SUMMARY frames (fragmented)
    AppB->>AppA: SUMMARY frames (fragmented)
    
    Note over AppA,AppB: Wait 2s for summaries, then fallback
    AppA->>StoreA: queued() → snapshot
    AppB->>StoreB: queued() → snapshot
    AppA filters using B's summaries
    AppB filters using A's summaries
    
    loop For each candidate message
        AppA->>BoundedTransfer: start(now) → fragments
        AppA->>GATTA: Write RX characteristic (fragments)
        GATTA->>GATTB: ATT write (20B each)
        GATTB->>AppB: onCharacteristicWrite → reassemble
        AppB->>Reassembler: accept(fragment)
        AppB->>DataCodec: decode(frame) → Message
        AppB->>StoreB: accept(message) → RELAY/DELIVERED/DUPLICATE
        AppB->>AppA: ACK (fragmented) via TX notify
        AppA->>Reassembler: accept(ACK fragment)
        AppA->>BoundedTransfer: acknowledge(now)
        alt ACK = 1 (relay) or 2 (dest)
            BoundedTransfer: succeeded = true, finished = true
        else ACK = 0 (rejected) or 3 (duplicate)
            BoundedTransfer: reject/acknowledge
        end
        AppA: nextMessage()
    end
    
    Note over AppA,AppB: Contact lifetime 90s or queue empty
    AppA->>AppB: Close (disconnect)
    AppB->>StoreB: clearPeer(), cooldown 10-13s
```

---

## Deployment Diagram

```mermaid
C4Deployment
title Deployment Diagram — Phone ↔ Phone ↔ Phone

Deployment_Node(phone_a, "Phone A", "Android 8+ (API 26)") {
    Container(app_a, "DropNet App", "Debug APK", "Foreground service (activity)")
    ContainerDb(sqlite_a, "SQLite", "app_database.sqlite", "queue, seen, inbox, identity")
    ExecutionEnvironment(ble_a, "BLE Controller", "Hardware", "GATT client + server")
}

Deployment_Node(phone_b, "Phone B", "Android 8+ (API 26)") {
    Container(app_b, "DropNet App", "Debug APK", "Foreground service (activity)")
    ContainerDb(sqlite_b, "SQLite", "app_database.sqlite", "queue, seen, inbox, identity")
    ExecutionEnvironment(ble_b, "BLE Controller", "Hardware", "GATT client + server")
}

Deployment_Node(phone_c, "Phone C", "Android 8+ (API 26)") {
    Container(app_c, "DropNet App", "Debug APK", "Foreground service (activity)")
    ContainerDb(sqlite_c, "SQLite", "app_database.sqlite", "queue, seen, inbox, identity")
    ExecutionEnvironment(ble_c, "BLE Controller", "Hardware", "GATT client + server")
}

Deployment_Node(laptop, "Laptop (Development)", "Linux/macOS/Windows") {
    Container(sim, "Simulator", "Python 3.11+", "Campaign runner, validator")
    Container(local, "Local Demo", "Python 3.11+", "UDP loopback, 3 processes")
    ContainerDb(sqlite_sim, "SQLite", "per-node .sqlite", "Campaign stores (temp)")
    Container(ide, "Android Studio / CLI", "Gradle 9.4.1", "Build, test, install APK")
    Container(adb, "adb", "Platform tools", "Install, logcat, instrument")
}

Rel(app_a, ble_a, "GATT API", "BluetoothManager, GattServer, GattClient")
Rel(app_b, ble_b, "GATT API", "BluetoothManager, GattServer, GattClient")
Rel(app_c, ble_c, "GATT API", "BluetoothManager, GattServer, GattClient")
Rel(app_a, sqlite_a, "SQLiteOpenHelper", "NodeStore")
Rel(app_b, sqlite_b, "SQLiteOpenHelper", "NodeStore")
Rel(app_c, sqlite_c, "SQLiteOpenHelper", "NodeStore")
Rel(ble_a, ble_b, "BLE Radio", "2.4 GHz, GATT write/notify, ATT MTU ~20-512")
Rel(ble_b, ble_c, "BLE Radio", "2.4 GHz, GATT write/notify, ATT MTU ~20-512")
Rel(ide, phone_a, "USB/TCP", "adb install, logcat, shell")
Rel(ide, phone_b, "USB/TCP", "adb install, logcat, shell")
Rel(ide, phone_c, "USB/TCP", "adb install, logcat, shell")
Rel(sim, sqlite_sim, "sqlite3 module", "Campaign stores")
Rel(local, sqlite_sim, "sqlite3 module", "Demo stores (persist across restart)")
```

### Physical Test Topology (3 Phones)

```mermaid
graph LR
    subgraph "Test Scenario: A → B → C Relay"
        A[Phone A\nSender\nScreen ON]
        B[Phone B\nRelay\nScreen ON → OFF → ON]
        C[Phone C\nRecipient\nScreen ON]
    end
    
    A -.->|Contact 1: A↔B\nBLE GATT\n~10-30s| B
    B -.->|Contact 2: B↔C\nBLE GATT\n~10-30s| C
    B -.->|Repeat Contact\nB↔C\nVerify dedup| C
    
    style A fill:#e1f5fe
    style B fill:#fff3e0
    style C fill:#e8f5e9
```

---

## Diagram Rendering

These diagrams use [Mermaid](https://mermaid.js.org/) syntax. Render them in:

- **GitHub/GitLab** — Native in Markdown files
- **VS Code** — Mermaid Preview extension
- **Obsidian/Notion** — Built-in Mermaid support
- **CLI** — `mmdc -i ARCHITECTURE_DIAGRAMS.md -o diagrams/`
- **Online** — [Mermaid Live Editor](https://mermaid.live/)

---