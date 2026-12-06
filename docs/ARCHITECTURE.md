# Architecture Overview — DropNet

**Store-carry-forward text communication between participating devices.**

---

## 🏗️ High-Level Components

```
┌─────────────────────────────────────────────────────────────┐
│                    DropNet Architecture                      │
├─────────────────────┬─────────────────────┬─────────────────┤
│   Simulator         │   Android Core      │   Android App   │
│   (Python)          │   (Kotlin/JVM)      │   (Kotlin)      │
├─────────────────────┼─────────────────────┼─────────────────┤
│ • dropnet/core.py   │ • Transfer.kt       │ • BleTransport  │
│ • dropnet/compact.py│ • Compact.kt        │ • NodeStore     │
│ • dropnet/inventory │ • NodeStore         │ • UI Demo       │
│ • scripts/*         │ • Codec conformance │ • SelfTest      │
└─────────────────────┴─────────────────────┴─────────────────┘
         │                    │                    │
         └────────────────────┴────────────────────┘
                              │
                    ┌─────────┴─────────┐
                    │   Shared Specs    │
                    │ • PROTOCOL.md     │
                    │ • SPEC.md         │
                    │ • Test vectors    │
                    └───────────────────┘
```

---

## 🔄 Message Flow (Store-Carry-Forward)

```
A (sender)                    B (relay)                    C (recipient)
   │                            │                            │
   ├─ Create message ──────────►│                            │
   │                            │                            │
   │         (C unreachable)    │                            │
   │                            │                            │
   │              Contact A↔B   │                            │
   │────── DATA fragments ─────►│                            │
   │◄──── ACK (relay accept) ───│                            │
   │                            │                            │
   │         (A goes offline)   │                            │
   │                            │                            │
   │              (B restarts)  │                            │
   │                            │  SQLite persists queue     │
   │                            │                            │
   │              Contact B↔C   │                            │
   │                            │──── DATA fragments ──────►│
   │                            │◄──── ACK (dest accept) ───│
   │                            │                            │
   │              (repeat B↔C)  │                            │
   │                            │  Dedup: NO 2nd delivery   │
```

---

## 📦 Core Data Structures

### Transfer (Android Core — `Transfer.kt`)
```kotlin
class BoundedTransfer(
    payload: ByteArray,           // Full message bytes
    maxAttempts: Int = 2,         // Max whole-frame retries
    ackTimeoutMillis: Long = 15000,  // ACK wait per attempt
    lifetimeMillis: Long = 45000,    // ABSOLUTE deadline (NEW)
    maxValueBytes: Int = 20       // ATT MTU conservative
)
```
**Key invariant**: `lifetimeMillis` = hard deadline, always checked. Retry only when `allowRetry = true` (queue idle).

### Compact Summary (Shared — `dropnet/compact.py` + `Compact.kt`)
```
┌──────────────────────────────────────────────────────────────┐
│ 16-byte header:  magic(4) | version(1) | salt(8) | flags(3) │
├──────────────────────────────────────────────────────────────┤
│ 8-byte fingerprints × N (salted SHA-256, truncated)          │
└──────────────────────────────────────────────────────────────┘
```
- **Per-contact salt** → fingerprints change each contact
- **Bounded**: max 14 fingerprints per direction (128 bytes @ 1024 budget)
- **Not authentication** — collisions possible, honest nodes assume same ID = same content

### Inventory (Simulator v0.2 — `dropnet/inventory.py`)
```
Frame: 8-byte header + Σ(2 + max(32, UTF-8 ID length)) per ID
```
- Two sequential frames (a→b then b→a)
- Either frame loss = abort contact (no payload)
- Zero duplicates by design (but higher overhead)

---

## ⏱️ Timing & Limits

| Parametro | Simulatore | Android | Note |
|-----------|------------|---------|------|
| **Message max** | 512 bytes UTF-8 | 512 bytes UTF-8 | Payload only |
| **Metadata overhead** | 96 bytes (assunto) | 74-byte header + GATT | Diverso! |
| **Lifetime/TTL** | 1800s (source) | 45s (transfer) | Android più aggressivo |
| **Hop limit** | 8 | 8 | Include destination hop |
| **Contact duration** | 8s | 90s | Modello vs realtà |
| **Rate** | 128 B/s | 20 bytes/ATT | Conservative MTU |
| **Budget/contact** | 1024 bytes | ~180 bytes DATA | GATT overhead extra |
| **Queue capacity** | 2048 / 65536 B | 64 KiB send/recv | Simulatore parametrico |

---

## 🧪 Testing Layers

| Layer | Cosa testa | Comando |
|-------|------------|---------|
| **Unit (Python)** | Protocol logic, codecs, policies | `python3 -m unittest` |
| **Unit (Kotlin/JVM)** | Transfer, Compact, persistence | `gradlew :core:test` |
| **Integration (Sim)** | UDP loopback, process restart | `run_local_demo.py` |
| **Campaign (Sim)** | 2160 runs, stats, regression | `run_experiments.py` + `validate_campaign.py` |
| **Emulator (Android)** | Native SQLite persistence | `SelfTestInstrumentation` |
| **Physical (3 phones)** | BLE radio, real restart, dedup | `TEST_PLAN_3_PHONES.md` |

**Importante**: Ogni layer verifica proprietà diverse. Nessuno sostituisce l'altro.

---

## 🔐 Security Architecture (Current State)

```
┌─────────────────────────────────────────────────────────────┐
│                    THREAT MODEL (docs/THREAT_MODEL.md)      │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  ❌ NO encryption          → chiunque legga in transito    │
│  ❌ NO authentication      → relay può mentire su inventory │
│  ❌ NO metadata protection → mittente/destinatario visibili │
│  ❌ NO anti-spam           → flood possibile                │
│  ❌ NO end-to-end receipt  → A non sa se C ha ricevuto      │
│                                                             │
│  ✅ Solo testo sintetico   → nessuna informazione reale     │
│  ✅ Partecipazione volontaria → nodi scelgono se relay      │
│  ✅ Formati documentati    → implementazioni compatibili    │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

**Roadmap protezioni**: v0.6+ — contact verification, E2E encryption, metadata protection.

---

## 📈 Campaign Results Summary (2026-12-05)

| Policy | Best Delivery | Duplicates | Control Overhead | When Wins |
|--------|---------------|------------|------------------|-----------|
| **compact** | **28.2%** (240, no loss) | 0–7K | Medium | High density |
| **inventory** | 18.1% | **0** | ~44% of traffic | Efficiency |
| **epidemic** | 25.5% (40, no loss) | 66K max | High | Low density |
| **direct** | 7.6% | 766 | None | Baseline |

> Sintetico: 512B msg, 45s lifetime, 2 hop, 64 KiB/node, loss model esplicito.

---

## 🔧 Extending the System

### New Forwarding Policy (Simulator)
1. Aggiungi policy in `dropnet/core.py` → `ForwardingPolicy` enum
2. Implementa `select_candidates()` in `Simulator`
3. Aggiungi test in `tests/test_core.py`
4. Aggiorna `run_experiments.py` per includere policy
5. Lancia campagna + `validate_campaign.py`

### New Transport (Android)
1. Implementa `Transport` interface (vedi `BleTransport.kt`)
2. Gestisci `allowRetry` pattern: `poll(now, allowRetry = canQueue)`
3. Se `finished && !canQueue` → chiudi, conserva copia
4. Aggiungi test in `TransferTest.kt` per nuovo trasporto

### New Codec (Shared)
1. Specifica in `PROTOCOL.md` con test vectors
2. Implementa in `dropnet/compact.py` (Python)
3. Implementa in `Compact.kt` (Kotlin) — **byte-identical**
4. Aggiungi conformance test in entrambi i test suite

---

## 📁 Key Files Reference

| File | Purpose |
|------|---------|
| `simulator/dropnet/core.py` | Simulator engine, policies, SQLite |
| `simulator/dropnet/compact.py` | Compact summary codec (reference) |
| `simulator/dropnet/inventory.py` | Inventory policy v0.2 |
| `simulator/scripts/run_experiments.py` | Campaign runner |
| `simulator/scripts/validate_campaign.py` | Independent validator |
| `android/core/src/main/kotlin/org/dropnet/core/Transfer.kt` | Bounded transfer state machine |
| `android/core/src/main/kotlin/org/dropnet/core/Compact.kt` | Compact codec (Kotlin) |
| `android/app/src/main/java/org/dropnet/demo/BleTransport.kt` | BLE GATT transport |
| `docs/PROTOCOL.md` | Wire formats, clocks, ACK, compatibility |
| `docs/THREAT_MODEL.md` | Adversaries, trust assumptions |

---

*Architecture v1.0 — Commit `3f97446`*