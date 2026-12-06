# SPDX-License-Identifier: GPL-3.0-or-later
"""
Cryptographic primitives for DropNet security foundations.

Provides NaCl/libsodium bindings for:
- X25519: Elliptic curve Diffie-Hellman key agreement
- Ed25519: Digital signatures
- ChaCha20-Poly1305: Authenticated encryption with associated data (AEAD)

All operations use libsodium via PyNaCl for constant-time implementations
and side-channel resistance.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from typing import Final

try:
    import nacl.bindings as sodium
    from nacl.bindings import crypto_box_keypair, crypto_sign_keypair
    from nacl.bindings import crypto_box, crypto_box_open
    from nacl.bindings import crypto_sign, crypto_sign_open
    from nacl.bindings import crypto_aead_chacha20poly1305_ietf_encrypt
    from nacl.bindings import crypto_aead_chacha20poly1305_ietf_decrypt
    from nacl.bindings import crypto_scalarmult, crypto_scalarmult_base
    from nacl.bindings import crypto_hash_sha256, crypto_hash_sha512
    from nacl.bindings import crypto_kdf_derive_from_key
    from nacl.bindings import crypto_generichash_blake2b
    from nacl.exceptions import CryptoError
    LIBSODIUM_AVAILABLE = True
except ImportError:
    LIBSODIUM_AVAILABLE = False

# Constants
X25519_PUBLIC_KEY_BYTES: Final = 32
X25519_PRIVATE_KEY_BYTES: Final = 32
X25519_SHARED_KEY_BYTES: Final = 32

ED25519_PUBLIC_KEY_BYTES: Final = 32
ED25519_PRIVATE_KEY_BYTES: Final = 64  # seed + public key
ED25519_SIGNATURE_BYTES: Final = 64

CHACHA20POLY1305_KEY_BYTES: Final = 32
CHACHA20POLY1305_NONCE_BYTES: Final = 12
CHACHA20POLY1305_TAG_BYTES: Final = 16

HKDF_CONTEXT_BYTES: Final = 32

# Domain separation tags
DOMAIN_KEY_EXCHANGE: Final = b"DropNet-IK-v1"
DOMAIN_MESSAGE_ENCRYPTION: Final = b"DropNet-MSG-v1"
DOMAIN_IDENTITY_SIGNING: Final = b"DropNet-ID-v1"
DOMAIN_RATCHET_CHAIN: Final = b"DropNet-RATCHET-v1"
DOMAIN_HKDF_SALT: Final = b"DropNet-HKDF-v1"


class CryptoError(Exception):
    """Raised when a cryptographic operation fails."""
    pass


def _require_libsodium() -> None:
    """Ensure libsodium is available."""
    if not LIBSODIUM_AVAILABLE:
        raise CryptoError("PyNaCl (libsodium) not available. Install with: pip install pynacl")


def random_bytes(n: int) -> bytes:
    """Generate cryptographically secure random bytes."""
    return secrets.token_bytes(n)


def constant_time_compare(a: bytes, b: bytes) -> bool:
    """Constant-time comparison to prevent timing attacks."""
    if len(a) != len(b):
        return False
    result = 0
    for x, y in zip(a, b):
        result |= x ^ y
    return result == 0


# --- X25519 Key Agreement ---

@dataclass(frozen=True)
class X25519KeyPair:
    """X25519 key pair for key agreement."""
    private_key: bytes
    public_key: bytes

    def __post_init__(self):
        if len(self.private_key) != X25519_PRIVATE_KEY_BYTES:
            raise ValueError(f"Private key must be {X25519_PRIVATE_KEY_BYTES} bytes")
        if len(self.public_key) != X25519_PUBLIC_KEY_BYTES:
            raise ValueError(f"Public key must be {X25519_PUBLIC_KEY_BYTES} bytes")

    @classmethod
    def generate(cls) -> X25519KeyPair:
        """Generate a new X25519 key pair."""
        _require_libsodium()
        pk, sk = crypto_box_keypair()
        return cls(private_key=sk, public_key=pk)

    @classmethod
    def from_private_key(cls, private_key: bytes) -> X25519KeyPair:
        """Derive key pair from private key."""
        _require_libsodium()
        if len(private_key) != X25519_PRIVATE_KEY_BYTES:
            raise ValueError(f"Private key must be {X25519_PRIVATE_KEY_BYTES} bytes")
        public_key = crypto_scalarmult_base(private_key)
        return cls(private_key=private_key, public_key=public_key)

    def shared_secret(self, peer_public_key: bytes) -> bytes:
        """Compute shared secret with peer's public key (X25519 ECDH)."""
        _require_libsodium()
        if len(peer_public_key) != X25519_PUBLIC_KEY_BYTES:
            raise ValueError(f"Peer public key must be {X25519_PUBLIC_KEY_BYTES} bytes")
        return crypto_scalarmult(self.private_key, peer_public_key)


# --- Ed25519 Signatures ---

@dataclass(frozen=True)
class Ed25519KeyPair:
    """Ed25519 key pair for digital signatures."""
    private_key: bytes  # 64 bytes (seed + public key)
    public_key: bytes   # 32 bytes

    def __post_init__(self):
        if len(self.private_key) != ED25519_PRIVATE_KEY_BYTES:
            raise ValueError(f"Private key must be {ED25519_PRIVATE_KEY_BYTES} bytes")
        if len(self.public_key) != ED25519_PUBLIC_KEY_BYTES:
            raise ValueError(f"Public key must be {ED25519_PUBLIC_KEY_BYTES} bytes")

    @classmethod
    def generate(cls) -> Ed25519KeyPair:
        """Generate a new Ed25519 key pair."""
        _require_libsodium()
        pk, sk = crypto_sign_keypair()
        return cls(private_key=sk, public_key=pk)

    @classmethod
    def from_seed(cls, seed: bytes) -> Ed25519KeyPair:
        """Derive key pair from 32-byte seed."""
        _require_libsodium()
        if len(seed) != 32:
            raise ValueError("Seed must be 32 bytes")
        # PyNaCl's crypto_sign_keypair doesn't expose seed-based derivation directly
        # Use the seed as the private key prefix
        pk = crypto_scalarmult_base(seed)  # This is not correct for Ed25519
        # Proper way: use nacl.signing.SigningKey
        from nacl.signing import SigningKey
        signing_key = SigningKey(seed)
        return cls(private_key=signing_key.encode(), public_key=signing_key.verify_key.encode())

    def sign(self, message: bytes) -> bytes:
        """Sign a message (detached signature)."""
        _require_libsodium()
        signature = crypto_sign(message, self.private_key)
        return signature[:ED25519_SIGNATURE_BYTES]

    def verify(self, message: bytes, signature: bytes) -> bool:
        """Verify a signature."""
        _require_libsodium()
        if len(signature) != ED25519_SIGNATURE_BYTES:
            return False
        try:
            crypto_sign_open(signature + message, self.public_key)
            return True
        except CryptoError:
            return False


# --- ChaCha20-Poly1305 AEAD ---

@dataclass(frozen=True)
class ChaCha20Poly1305:
    """ChaCha20-Poly1305 authenticated encryption."""
    key: bytes

    def __post_init__(self):
        if len(self.key) != CHACHA20POLY1305_KEY_BYTES:
            raise ValueError(f"Key must be {CHACHA20POLY1305_KEY_BYTES} bytes")

    @classmethod
    def generate_key(cls) -> bytes:
        """Generate a random encryption key."""
        return random_bytes(CHACHA20POLY1305_KEY_BYTES)

    def encrypt(self, plaintext: bytes, associated_data: bytes = b"", nonce: bytes | None = None) -> tuple[bytes, bytes]:
        """
        Encrypt plaintext with AEAD.

        Returns (ciphertext, nonce). If nonce not provided, generates random nonce.
        Ciphertext includes authentication tag.
        """
        _require_libsodium()
        if nonce is None:
            nonce = random_bytes(CHACHA20POLY1305_NONCE_BYTES)
        elif len(nonce) != CHACHA20POLY1305_NONCE_BYTES:
            raise ValueError(f"Nonce must be {CHACHA20POLY1305_NONCE_BYTES} bytes")

        ciphertext = crypto_aead_chacha20poly1305_ietf_encrypt(
            plaintext, associated_data, nonce, self.key
        )
        return ciphertext, nonce

    def decrypt(self, ciphertext: bytes, nonce: bytes, associated_data: bytes = b"") -> bytes:
        """Decrypt ciphertext with AEAD. Raises CryptoError on authentication failure."""
        _require_libsodium()
        if len(nonce) != CHACHA20POLY1305_NONCE_BYTES:
            raise ValueError(f"Nonce must be {CHACHA20POLY1305_NONCE_BYTES} bytes")
        try:
            return crypto_aead_chacha20poly1305_ietf_decrypt(
                ciphertext, associated_data, nonce, self.key
            )
        except CryptoError as e:
            raise CryptoError("Authentication failed") from e


# --- Key Derivation (HKDF-SHA256) ---

def hkdf_extract(salt: bytes, input_key_material: bytes) -> bytes:
    """HKDF-Extract: derive pseudorandom key from input key material and salt."""
    _require_libsodium()
    # Use crypto_generichash_blake2b as HMAC-SHA256 replacement
    # For proper HKDF, we'd use HMAC-SHA256; libsodium provides blake2b
    # We'll use a proper implementation
    import hmac
    import hashlib
    return hmac.new(salt, input_key_material, hashlib.sha256).digest()


def hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    """HKDF-Expand: expand pseudorandom key to desired length."""
    _require_libsodium()
    import hmac
    import hashlib

    if length > 255 * 32:
        raise ValueError("Length too large")

    output = b""
    counter = 1
    while len(output) < length:
        h = hmac.new(prk, output[-32:] + info + bytes([counter]) if output else info + bytes([counter]), hashlib.sha256)
        output += h.digest()
        counter += 1
    return output[:length]


def hkdf(salt: bytes, input_key_material: bytes, info: bytes, length: int) -> bytes:
    """HKDF: combined extract and expand."""
    prk = hkdf_extract(salt, input_key_material)
    return hkdf_expand(prk, info, length)


def derive_key(master_key: bytes, context: bytes, subkey_id: int, length: int = 32) -> bytes:
    """
    Derive a subkey using HKDF with domain separation.

    Uses crypto_kdf_derive_from_key from libsodium which implements
    a key derivation function suitable for deriving multiple keys from a master.
    """
    _require_libsodium()
    if len(master_key) != 32:
        raise ValueError("Master key must be 32 bytes")
    if len(context) != 8:
        raise ValueError("Context must be 8 bytes")

    return crypto_kdf_derive_from_key(length, subkey_id, context, master_key)


# --- Hashing ---

def sha256(data: bytes) -> bytes:
    """SHA-256 hash."""
    _require_libsodium()
    return crypto_hash_sha256(data)


def sha512(data: bytes) -> bytes:
    """SHA-512 hash."""
    _require_libsodium()
    return crypto_hash_sha512(data)


def blake2b(data: bytes, key: bytes = b"", length: int = 32) -> bytes:
    """BLAKE2b hash with optional key."""
    _require_libsodium()
    return crypto_generichash_blake2b(data, key, length)


# --- Noise Protocol Helpers ---

def noise_ik_handshake_initiator(
    initiator_static: X25519KeyPair,
    responder_static_public: bytes,
    prologue: bytes = b""
) -> tuple[bytes, bytes, bytes]:
    """
    Perform Noise IK handshake as initiator.

    Returns (shared_secret, initiator_ephemeral_public, handshake_hash)
    """
    _require_libsodium()

    # Generate ephemeral key pair
    ephemeral = X25519KeyPair.generate()

    # Handshake hash initialization
    h = blake2b(prologue + b"Noise_IK_25519_ChaChaPoly_SHA256", length=32)

    # MixHash(responder_static_public)
    h = blake2b(h + responder_static_public, length=32)

    # -> e
    h = blake2b(h + ephemeral.public_key, length=32)

    # <- e, ee, s, es
    # We'll compute these in the responder function

    # For initiator, we compute:
    # ee = DH(ephemeral_private, responder_ephemeral_public)
    # es = DH(initiator_static_private, responder_ephemeral_public)
    # se = DH(initiator_ephemeral_private, responder_static_public)
    # ss = DH(initiator_static_private, responder_static_public)

    # This is a simplified version - full implementation in key_exchange.py
    raise NotImplementedError("Use key_exchange.NoiseIK for full handshake")


# --- Utility ---

def fingerprint_public_key(public_key: bytes) -> str:
    """Generate a human-readable fingerprint (first 8 hex chars of SHA-256)."""
    digest = sha256(public_key)
    return digest[:4].hex().upper()


def format_safety_number(key1: bytes, key2: bytes) -> str:
    """
    Format a Signal-style safety number from two public keys.

    Returns 5 groups of 5 digits (25 digits total).
    """
    # Hash both keys together
    combined = sha256(key1 + key2)
    # Convert to decimal and format
    num = int.from_bytes(combined, 'big')
    digits = f"{num:025d}"[-25:]  # Take last 25 digits
    return " ".join(digits[i:i+5] for i in range(0, 25, 5))


def verify_safety_number(key1: bytes, key2: bytes, safety_number: str) -> bool:
    """Verify a safety number matches the two keys."""
    expected = format_safety_number(key1, key2)
    # Normalize: remove spaces
    expected_clean = expected.replace(" ", "")
    provided_clean = safety_number.replace(" ", "").replace("-", "")
    return constant_time_compare(expected_clean.encode(), provided_clean.encode())


# --- Feature Flags ---

class SecurityConfig:
    """Security feature configuration."""

    def __init__(
        self,
        enabled: bool = False,
        require_verification: bool = True,
        min_safety_number_match: int = 2,  # Number of digit groups to verify
        key_rotation_interval_days: int = 90,
        ratchet_step_limit: int = 1000,
    ):
        self.enabled = enabled
        self.require_verification = require_verification
        self.min_safety_number_match = min_safety_number_match
        self.key_rotation_interval_days = key_rotation_interval_days
        self.ratchet_step_limit = ratchet_step_limit


DEFAULT_SECURITY_CONFIG = SecurityConfig(enabled=False)
