# Tutorial 5: Security Setup (Future)

*This tutorial covers planned security features for DropNet. Implementation is in progress.*

## Overview

DropNet's security model is designed around **store-carry-forward** constraints:
- No online trusted third parties
- Intermittent connectivity
- Untrusted relays
- Resource-constrained nodes

## Planned Security Features

### 1. Message Encryption

```
┌─────────────┐     Encrypted Payload      ┌─────────────┐
│   Sender    │ ─────────────────────────▶ │   Relay     │
│  (Alice)    │  AES-GCM / ChaCha20-Poly   │  (Charlie)  │
└─────────────┘                            └─────────────┘
                                                │
                                                ▼
                                         ┌─────────────┐
                                         │  Receiver   │
                                         │   (Bob)     │
                                         └─────────────┘
```

**Design**:
- Each message encrypted with recipient's public key
- Relay cannot read content, only forwards
- Forward secrecy via ephemeral keys per session

### 2. Authentication & Integrity

- **Message signatures**: Ed25519 signatures on message content
- **Contact authentication**: Mutual authentication during BLE handshake
- **Replay protection**: Nonce/timestamp in each message

### 3. Key Management

```
┌─────────────────────────────────────────────────────────────┐
│                    Key Hierarchy                            │
├─────────────────────────────────────────────────────────────┤
│  Root Identity Key (Ed25519)                                │
│       │                                                     │
│       ├─── Device Key (per device)                          │
│       │                                                     │
│       └─── Session Keys (ephemeral, per contact)            │
│            │                                                │
│            ├─── Encryption Key (ChaCha20-Poly)              │
│            └─── Authentication Key (HMAC)                   │
└─────────────────────────────────────────────────────────────┘
```

### 4. Forwarding Policies with Security

| Policy | Security Implication |
|--------|---------------------|
| `epidemic` | Encrypt for all potential recipients (broadcast encryption) |
| `direct` | Only encrypt for known destination |
| `prophet` | Encrypt for nodes with high delivery probability |
| `spray_and_wait` | Encrypt copies for spray targets |

## Implementation Plan

### Phase 1: Core Crypto (In Progress)
- [ ] Integrate `libsodium` / `cryptography` library
- [ ] Implement `SecureMessage` class
- [ ] Add encryption/decryption to `Store.accept()`
- [ ] Key generation and storage

### Phase 2: Key Exchange
- [ ] BLE pairing with key exchange
- [ ] Identity verification (QR codes, safety numbers)
- [ ] Contact key derivation

### Phase 3: Policy Integration
- [ ] Encryption-aware forwarding decisions
- [ ] Key distribution for multicast
- [ ] Revocation and key rotation

## API Preview

```python
# Future API
from dropnet.crypto import Identity, SecureMessage, KeyStore

# Generate identity
alice = Identity.generate()
bob = Identity.generate()

# Encrypt message for Bob
secure_msg = SecureMessage.encrypt(
    plaintext=b"Hello Bob!",
    recipient=bob.public_key,
    sender=alice
)

# Verify and decrypt
plaintext = secure_msg.decrypt(alice.private_key)
assert plaintext == b"Hello Bob!"
```

## Threat Model

| Threat | Mitigation |
|--------|------------|
| Eavesdropping on radio | End-to-end encryption |
| Malicious relay | Message signatures, cannot modify |
| Replay attacks | Nonces, timestamps, dedup cache |
| Impersonation | Identity keys, key verification |
| Traffic analysis | Padding, cover traffic (future) |
| Device compromise | Forward secrecy, key rotation |

## Configuration

```yaml
# config.yaml (future)
security:
  enabled: true
  cipher: "chacha20-poly1305"
  signature: "ed25519"
  key_rotation_days: 30
  max_message_age_days: 7
  require_verification: false  # TOFU by default
```

## Testing Security

```python
# Test encryption round-trip
def test_encryption():
    alice = Identity.generate()
    bob = Identity.generate()

    msg = SecureMessage.encrypt(b"secret", bob.public_key, alice)
    assert msg.verify_signature(alice.public_key)

    decrypted = msg.decrypt(bob.private_key)
    assert decrypted == b"secret"

# Test forward secrecy
def test_forward_secrecy():
    # Compromise long-term key shouldn't reveal past sessions
    pass
```

## Integration with Simulator

```python
# In simulator/dropnet/core.py (future)
class SecureMessage(Message):
    ciphertext: bytes
    nonce: bytes
    sender_pubkey: bytes
    signature: bytes

    def decrypt(self, private_key: bytes) -> bytes:
        # Verify signature, decrypt payload
        pass

class SecureStore(Store):
    def accept(self, message: SecureMessage, now: float) -> str:
        # Verify signature before storing
        # Store ciphertext only
        pass
```

## Resources

- [Noise Protocol Framework](https://noiseprotocol.org/) - Inspiration for handshake
- [Signal Protocol](https://signal.org/docs/) - Double ratchet for forward secrecy
- [libsodium](https://doc.libsodium.org/) - Recommended crypto library

## Next Steps

- Watch for security implementation in `simulator/dropnet/crypto.py`
- See `../examples/` for secure messaging examples (coming soon)
- Join discussion in GitHub Issues for threat model review