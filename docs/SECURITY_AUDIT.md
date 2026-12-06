<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# DropNet Security Audit

Threat model summary, current gaps, planned mitigations, and audit checklist for v0.4.

---

## Table of Contents

1. [Threat Model Summary](#threat-model-summary)
2. [Current Security Gaps](#current-security-gaps)
3. [Planned Mitigations](#planned-mitigations)
4. [Audit Checklist](#audit-checklist)
5. [Security Testing Performed](#security-testing-performed)
6. [Responsible Disclosure](#responsible-disclosure)

---

## Threat Model Summary

### Assets
| Asset | Description | Sensitivity |
|-------|-------------|-------------|
| Message contents | Synthetic plaintext text (≤512 bytes) | Low (demo only) |
| Metadata | Source/destination UUIDs, timestamps, hops | Medium (relationships) |
| Queue state | Stored messages, dedup cache | Medium (persistence) |
| Device availability | Radio on/off, participation | Low |
| Battery budget | BLE scan/connect/transfer energy | Medium (DoS vector) |

### Trust Boundaries
```
┌─────────────────────────────────────────────────────────────┐
│                    DEVICE TRUST BOUNDARY                    │
├─────────────────────────────────────────────────────────────┤
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐  │
│  │  App Process │    │   SQLite     │    │  BLE Stack   │  │
│  │  (untrusted  │    │  (trusted    │    │  (untrusted  │  │
│  │   input)     │◄───│   storage)   │    │   remote)    │  │
│  └──────────────┘    └──────────────┘    └──────────────┘  │
└─────────────────────────────────────────────────────────────┘
                    │                   │
                    ▼                   ▼
            ┌───────────────┐   ┌───────────────┐
            │  Local User   │   │  Remote Peer  │
            │  (trusted)    │   │  (UNTRUSTED)  │
            └───────────────┘   └───────────────┘
```

### Adversary Capabilities
| Adversary | Capabilities | In Scope? |
|-----------|--------------|-----------|
| Passive observer | Sniff BLE radio, read plaintext | Yes (demonstrated) |
| Active MITM | Inject/modify/drop frames | Yes (no auth) |
| Malicious peer | Lie about inventory, ACKs, IDs | Yes (no auth) |
| Sybil attacker | Many fake identities | Yes (no admission control) |
| Flood attacker | Exhaust queue, battery, radio | Partial (local quotas only) |
| Device compromise | Extract SQLite, keys | Out of scope (OS) |
| Supply chain | Malicious APK/build | Out of scope (reproducible builds) |

### Security Properties (Current v0.4)
| Property | Status | Notes |
|----------|--------|-------|
| Confidentiality | ❌ None | Plaintext DATA, no encryption |
| Integrity | ❌ None | No signatures, MACs, authenticated ACKs |
| Authentication | ❌ None | UUIDs are labels, not keys |
| Authorization | ❌ None | No admission control, no trusted contacts |
| Non-repudiation | ❌ None | No signed receipts |
| Availability | ⚠️ Partial | Local quotas only, no radio DoS protection |
| Privacy/Unlinkability | ❌ None | Static UUIDs, observable contacts |
| Forward Secrecy | ❌ None | No key exchange |
| Replay Protection | ⚠️ Partial | Expiry + dedup (bounded retention) |

---

## Current Security Gaps

### 1. No Encryption (Confidentiality)
**Impact**: Any observer with BLE sniffer reads all message contents, metadata, summaries.
**Location**: `DataCodec.encode()` (Kotlin), `Message` (Python), `BleTransport` GATT
**Evidence**: `PROTOCOL.md` §DATA representation — "DATA text is plaintext"
**Test**: Run local demo, capture UDP/PCAP — all text visible

### 2. No Authentication (Identity)
**Impact**: Any peer can claim any UUID. Source/destination spoofing trivial.
**Location**: `Message.id`, `Message.source`, `Message.destination` (UUID strings)
**Evidence**: `THREAT_MODEL.md` §Authentication — "UUIDs are labels, not public keys"
**Test**: Modify local_node.py to send forged source UUID — accepted

### 3. No Integrity (Message/ACK)
**Impact**: Relay can modify text, expiry, hops. ACKs can be forged.
**Location**: `DataCodec.decode()` — no signature verification
**Evidence**: `THREAT_MODEL.md` — "A peer can forge a source/destination, message ID, control summary or receipt, alter text"
**Test**: Flip bit in DATA frame payload — passes decode, stored modified

### 4. No Authorization (Admission Control)
**Impact**: Any peer can flood queue, exhaust capacity, drain battery.
**Location**: `NodeStore.accept()` — only checks capacity, not identity
**Evidence**: `THREAT_MODEL.md` §Sybil — "no admission authority, anti-Sybil mechanism or per-human fairness rule"
**Test**: Rapid connect/disconnect with many fake peers — fills queue

### 5. No End-to-End Receipt
**Impact**: Sender never knows if destination received. Relay ACK ≠ delivery.
**Location**: `BoundedTransfer.acknowledge()` — only validates relay ACK (status=1)
**Evidence**: `PROTOCOL.md` §Retry — "A relay ACK does not become an end-to-end receipt"
**Test**: A→B→C, kill C before second contact — A gets relay ACK but no delivery

### 6. No Metadata Protection
**Impact**: Source, destination, timing, contact graph exposed.
**Location**: `Message.source`, `Message.destination`, `Contact` timing
**Evidence**: `THREAT_MODEL.md` §Privacy — "source/destination UUIDs, message sizes, timing and contact metadata can expose relationships"
**Test**: Observe contact pattern — infer social graph

### 7. No Anti-Spam / Rate Limiting
**Impact**: Single peer can consume all radio time, queue space, battery.
**Location**: `BleTransport` — 64 KiB/contact cap, but no per-peer rate limit across contacts
**Evidence**: `THREAT_MODEL.md` §Flood — "Local quotas do not prevent many cooperating or spoofed peers"
**Test**: Simulate 100 peers each sending 1 message — queue fills, legitimate dropped

### 8. Bounded Dedup ≠ Exactly-Once
**Impact**: After dedup eviction (256 entries), same message delivered again.
**Location**: `NodeStore` — `dedupCapacity=256`, `seen` table eviction
**Evidence**: `PROTOCOL.md` §Dedup — "After dedup eviction a still-live message can be delivered again"
**Test**: `test_bounded_dedup_tradeoff` in `test_core.py` — demonstrates re-delivery

### 9. Clock Trust (Expiry)
**Impact**: Clock skew or manipulation changes message acceptance.
**Location**: `Message.isLive(now)` — uses wall clock `System.currentTimeMillis()`
**Evidence**: `THREAT_MODEL.md` §Clock — "Clock errors or deliberate timestamp manipulation can change acceptance"
**Test**: Set device clock forward — messages expire early; backward — accept expired

### 10. No Radio/Physical Validation
**Impact**: All "performance" claims are synthetic; no real BLE measurements.
**Location**: Simulator assumptions vs Android reality
**Evidence**: `README.md` — "Not Bluetooth measurements"; `ANDROID.md` — "successful compilation and emulator tests do not establish interoperability, range or reliability"
**Gap**: No energy measurement, range test, background behavior, OS kill handling

---

## Planned Mitigations

### v0.5 — Contact Verification (Q1 2027)
| Mitigation | Description | Components |
|------------|-------------|------------|
| Contact verification codes | Display 4-digit SAS on both devices; user confirms | UI, BleTransport |
| Ephemeral key exchange | X25519 per-contact, derive session keys | Crypto, BleTransport |
| Authenticated summaries | HMAC-SHA256 on DNCS with session key | CompactCodec, BleTransport |

### v0.6 — End-to-End Encryption (Q2 2027)
| Mitigation | Description | Components |
|------------|-------------|------------|
| Double Ratchet (Signal) | Per-message encryption, forward secrecy | Crypto, DataCodec |
| PreKey bundles | Offline key exchange via QR/out-of-band | UI, KeyStore |
| Sealed sender | Hide source from relays | Protocol, BleTransport |

### v0.7 — Metadata Protection (Q3 2027)
| Mitigation | Description | Components |
|------------|-------------|------------|
| Anonymous credentials | Blind signatures for participation | Crypto, Identity |
| Cover traffic | Fixed-rate dummy frames | BleTransport, Scheduler |
| Unlinkable IDs | Rotating pseudonyms per epoch | Protocol, NodeStore |

### v0.8 — Availability Hardening (Q4 2027)
| Mitigation | Description | Components |
|------------|-------------|------------|
| Proof-of-work admission | Hashcash for queue entry | NodeStore, BleTransport |
| Reputation scoring | Peer behavior tracking | BleTransport, Store |
| Battery-aware scheduling | Defer when low battery | BleTransport, Android APIs |

### v1.0 — Audited Release (2028+)
- Independent security audit (code + protocol)
- Formal verification of core protocol (TLA+/ProVerif)
- Fuzzing campaign (AFL, libFuzzer on codecs)
- Real-device penetration testing

---

## Audit Checklist

### Protocol Design
- [ ] Threat model documented and reviewed
- [ ] Security properties explicitly listed (CIA + privacy)
- [ ] Trust assumptions stated and justified
- [ ] No secret algorithms (Kerckhoffs's principle)
- [ ] Version negotiation / downgrade protection
- [ ] Clear separation: protocol vs implementation bugs

### Cryptography
- [ ] No custom crypto (use libsodium, Tink, BouncyCastle)
- [ ] Algorithms: AES-GCM / ChaCha20-Poly1305, X25519, Ed25519, HKDF, SHA-256
- [ ] Key derivation: separate keys per purpose (enc, auth, ratchet)
- [ ] Nonce/IV management: never reuse, random or counter
- [ ] Key storage: Android Keystore / StrongBox / TEE
- [ ] Key rotation: forward secrecy, post-compromise security
- [ ] Constant-time comparisons for MACs/tags

### Authentication & Authorization
- [ ] Mutual authentication before data exchange
- [ ] Identity binding to keys (not UUID strings)
- [ ] Admission control: allowlist / web-of-trust / PAKE
- [ ] Rate limiting per identity, not per transport connection
- [ ] Revocation / expiration of credentials

### Data Protection
- [ ] Encryption at rest (SQLite): SQLCipher or Android Keystore-wrapped keys
- [ ] Encryption in transit: all frames (HELLO, SUMMARY, DATA, ACK)
- [ ] Metadata minimization: no unnecessary fields in frames
- [ ] Secure deletion: overwrite keys, not just delete rows

### Implementation
- [ ] Memory safety: Kotlin/JVM (bounds checked), Python (bounds checked)
- [ ] Input validation: all parsers reject malformed (done: strict checks)
- [ ] No deserialization of untrusted objects (done: no Java serialization)
- [ ] Side-channel resistance: constant-time fingerprint comparison
- [ ] Fuzzing: codec parsers, fragment reassembly, SQLite inputs
- [ ] Dependency scanning: OWASP Dependency Check, `gradle dependencyCheck`

### Testing
- [ ] Unit tests for all security boundaries (done: codec, transfer, store)
- [ ] Integration tests: MITM, replay, forge, flood
- [ ] Penetration testing: BLE stack, GATT, advertising
- [ ] Fuzzing campaigns: continuous in CI
- [ ] Regression tests for every fixed vulnerability

### Operations
- [ ] Reproducible builds: verified byte-for-byte APK
- [ ] Signed releases: Play App Signing / self-signed with verification
- [ ] Vulnerability disclosure: SECURITY.md, coordinated disclosure
- [ ] Incident response: key compromise, protocol break
- [ ] Audit trail: immutable logs for security events

### Privacy
- [ ] Data minimization: collect only what's needed
- [ ] Purpose limitation: synthetic demo only
- [ ] User control: start/stop, clear data, export
- [ ] No telemetry / analytics / crash reporting without consent
- [ ] GDPR/CCPA readiness (if applicable)

---

## Security Testing Performed

### Automated (CI)
| Test | Scope | Status |
|------|-------|--------|
| Unit tests (Kotlin) | Codec conformance, fragment bounds, retry logic, malformed rejection | ✅ 19 tests pass |
| Unit tests (Python) | Protocol logic, policies, SQLite invariants, dedup tradeoff | ✅ 66 tests pass |
| Campaign validation | 2160 runs + 1620 v0.2 + 1080 v0.1 byte-identical | ✅ PASSED |
| Manifest verification | SHA256 of all source files locked in campaign output | ✅ PASSED |

### Manual (Documented)
| Test | Description | Result |
|------|-------------|--------|
| Malformed DATA rejection | `DataCodec.decode()` rejects bad magic, length, UTF-8 | ✅ |
| Malformed fragment rejection | `FragmentCodec.decode()` rejects bad header, count, index | ✅ |
| Reassembly bounds | `Reassembler` enforces 8 global, 2/peer, 1024 bytes, 10s timeout | ✅ |
| Duplicate fragment handling | Equal dup: no memory increase, no timeout refresh | ✅ |
| Conflicting fragment rejection | Different payload same index → assembly discarded | ✅ |
| Bounded retry | `BoundedTransfer` max 2 attempts, 3s ACK timeout, 15s lifetime | ✅ |
| Late ACK rejection | ACK after lifetime or final attempt deadline rejected | ✅ |
| Dedup eviction re-delivery | `test_bounded_dedup_tradeoff` — proves re-delivery possible | ✅ |
| Restart persistence | `test_restart_and_exact_latency` — SQLite survives process death | ✅ |
| Inventory handshake failure | Either frame loss → abort contact, no payload | ✅ |
| Compact fallback | Missing summary → epidemic forwarding, not block | ✅ |

### Not Performed (Gaps)
| Test | Reason |
|------|--------|
| BLE radio penetration testing | No physical devices in CI |
| Energy measurement | No hardware profiling setup |
| Background/doze mode behavior | App is foreground-only |
| OS kill / OOM recovery | Not tested on real devices |
| Clock skew scenarios | Manual test only |
| Sybil/flood simulation at scale | Simulator only, no radio |
| Fuzzing of codec parsers | Not integrated in CI |
| Dependency vulnerability scan | Not configured |

---

## Responsible Disclosure

See [SECURITY.md](../SECURITY.md) for reporting process.

**Current Policy**: This is a research prototype (v0.4). No security guarantees. Do not use for sensitive data. Report vulnerabilities privately — no bounty program.

**Contact**: security@adrianripley.dev (or GitHub Security Advisory)

---

## Appendix: Attack Scenarios (Illustrative)

### Scenario 1: Passive Tracking
```
Attacker places BLE sniffer in public space
    │
    ├─► Observes DropNet service UUID advertising
    ├─► Correlates MAC addresses (if not randomized) or connection patterns
    ├─► Reads plaintext DATA: message content, source/dest UUIDs, timestamps
    └─► Builds social graph: who meets whom, when, how often
Mitigation: v0.7 — rotating pseudonyms, cover traffic, encrypted metadata
```

### Scenario 2: Message Injection
```
Attacker connects to victim's GATT server
    │
    ├─► Sends forged HELLO with arbitrary UUID
    ├─► Sends forged SUMMARY (empty or crafted fingerprints)
    ├─► Sends forged DATA with chosen text, spoofed source/dest
    ├─► Victim accepts (no auth), stores in queue, may relay
    └─► Victim's contacts receive injected message
Mitigation: v0.5 — authenticated handshake, v0.6 — E2E encryption + signatures
```

### Scenario 3: Selective Forwarding / Censorship
```
Malicious relay receives message for target
    │
    ├─► Can read destination UUID (plaintext)
    ├─► Can drop message (simulate loss)
    ├─► Can send fake ACK (status=1) to sender
    ├─► Sender believes relay accepted; message never reaches destination
    └─► No end-to-end receipt to detect
Mitigation: v0.6 — E2E receipts, v0.5 — contact verification
```

### Scenario 4: Battery Exhaustion
```
Attacker repeatedly connects, sends max-size frames
    │
    ├─► Victim's BleTransport accepts (queue cap 64 KiB/contact)
    ├─► Each contact: 90s max, radio active
    ├─► Attacker rotates MAC / identity (no admission control)
    ├─► Victim's battery drains, queue fills, legitimate messages dropped
    └─► DoS achieved with minimal attacker effort
Mitigation: v0.8 — proof-of-work admission, reputation, rate limiting
```

### Scenario 5: Replay After Dedup Eviction
```
Legitimate message M delivered to recipient
    │
    ├─► Recipient's dedup entry for M evicted (capacity 256, time passes)
    ├─► Attacker captures M (plaintext) from earlier contact
    ├─► Attacker replays M in new contact
    ├─► Recipient accepts (no dedup entry), delivers again
    └─► Application sees duplicate (no replay protection)
Mitigation: v0.6 — E2E encryption with message IDs bound to session keys
```

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| v0.4 | 2026-12-05 | Initial audit document |
| v0.3 | 2026-11 | Compact summaries added (DNCS) |
| v0.2 | 2026-10 | Inventory exchange added |
| v0.1 | 2026-09 | Baseline epidemic/direct |

---

*This document reflects the security posture of DropNet v0.4 as of 2026-12-06. It will be updated with each release.*