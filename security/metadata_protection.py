# SPDX-License-Identifier: GPL-3.0-or-later
"""
Metadata protection for DropNet security foundations.

Provides:
- Sender/recipient anonymization (onion routing lite)
- Padding strategies for traffic analysis resistance
- Ephemeral node IDs per contact
- Cover traffic generation
"""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict, Any, Callable
from collections import deque

from .crypto import (
    CryptoError,
    X25519KeyPair,
    Ed25519KeyPair,
    sha256,
    blake2b,
    hkdf,
    random_bytes,
    constant_time_compare,
    CHACHA20POLY1305_KEY_BYTES,
    CHACHA20POLY1305_NONCE_BYTES,
    ChaCha20Poly1305,
)


class PaddingStrategy(Enum):
    """Padding strategy for traffic analysis resistance."""
    NONE = "none"                    # No padding
    FIXED_BLOCK = "fixed_block"      # Pad to fixed block size
    RANDOM_RANGE = "random_range"    # Pad to random size within range
    EXPONENTIAL = "exponential"      # Exponential padding buckets
    CONSTANT_RATE = "constant_rate"  # Constant rate cover traffic


class AnonymityMode(Enum):
    """Anonymity mode for metadata protection."""
    NONE = "none"                    # Direct delivery, no anonymity
    EPHEMERAL_IDS = "ephemeral_ids"  # Per-contact ephemeral IDs
    ONION_ROUTING_LITE = "onion_lite"  # Single-hop onion routing
    MIXNET = "mixnet"                # Full mixnet (future)


@dataclass(frozen=True)
class EphemeralIdentity:
    """Ephemeral identity for a single contact/session."""
    # Ephemeral signing key (Ed25519)
    signing_key: Ed25519KeyPair
    # Ephemeral agreement key (X25519)
    agreement_key: X25519KeyPair
    # Contact this identity is for
    contact_id: str
    # Creation time
    created_at: float
    # Expiry time
    expires_at: float
    # Derivation seed (for reproducibility)
    seed: bytes

    @property
    def is_expired(self) -> bool:
        return time.time() > self.expires_at

    @property
    def ephemeral_id(self) -> str:
        """Short identifier for this ephemeral identity."""
        return sha256(self.signing_key.public_key)[:8].hex()


@dataclass
class PaddingConfig:
    """Configuration for padding strategy."""
    strategy: PaddingStrategy = PaddingStrategy.FIXED_BLOCK
    block_size: int = 256           # For FIXED_BLOCK
    min_size: int = 64              # For RANDOM_RANGE
    max_size: int = 1024            # For RANDOM_RANGE
    bucket_base: int = 64           # For EXPONENTIAL
    bucket_count: int = 8           # For EXPONENTIAL
    cover_traffic_interval: float = 1.0  # For CONSTANT_RATE (seconds)
    cover_traffic_size: int = 256   # For CONSTANT_RATE


class MetadataProtector:
    """
    Protects metadata through padding, ephemeral IDs, and cover traffic.
    """

    def __init__(
        self,
        config: Optional[PaddingConfig] = None,
        anonymity_mode: AnonymityMode = AnonymityMode.EPHEMERAL_IDS,
    ):
        self.config = config or PaddingConfig()
        self.anonymity_mode = anonymity_mode

        # Ephemeral identity cache: contact_id -> EphemeralIdentity
        self._ephemeral_identities: Dict[str, EphemeralIdentity] = {}

        # Cover traffic state
        self._cover_traffic_active = False
        self._cover_traffic_callback: Optional[Callable[[bytes], None]] = None
        self._last_cover_traffic = 0.0

        # Padding RNG (separate from crypto RNG)
        self._padding_rng = random.Random(secrets.randbits(64))

    # --- Ephemeral Identity Management ---

    def get_ephemeral_identity(
        self,
        contact_id: str,
        master_seed: bytes,
        ttl_seconds: float = 3600,  # 1 hour default
    ) -> EphemeralIdentity:
        """
        Get or create ephemeral identity for a contact.

        Derives ephemeral keys from master seed + contact ID + time window.
        """
        now = time.time()
        time_window = int(now // ttl_seconds)

        # Check cache
        cached = self._ephemeral_identities.get(contact_id)
        if cached and not cached.is_expired:
            return cached

        # Derive seed for this time window
        seed_material = master_seed + contact_id.encode() + time_window.to_bytes(8, 'big')
        seed = sha256(seed_material)

        # Derive keys from seed
        # Use HKDF to derive both signing and agreement seeds
        signing_seed = hkdf(seed, b"", b"DropNet-EPH-SIGN-v1", 32)
        agreement_seed = hkdf(seed, b"", b"DropNet-EPH-AGREE-v1", 32)

        # Create key pairs
        signing_key = Ed25519KeyPair.from_seed(signing_seed)
        agreement_key = X25519KeyPair.from_private_key(agreement_seed)

        ephemeral = EphemeralIdentity(
            signing_key=signing_key,
            agreement_key=agreement_key,
            contact_id=contact_id,
            created_at=now,
            expires_at=now + ttl_seconds,
            seed=seed,
        )

        self._ephemeral_identities[contact_id] = ephemeral
        return ephemeral

    def rotate_ephemeral_identity(
        self,
        contact_id: str,
        master_seed: bytes,
        ttl_seconds: float = 3600,
    ) -> EphemeralIdentity:
        """Force rotation of ephemeral identity."""
        # Invalidate cache
        self._ephemeral_identities.pop(contact_id, None)
        return self.get_ephemeral_identity(contact_id, master_seed, ttl_seconds)

    def clear_ephemeral_identities(self) -> None:
        """Clear all cached ephemeral identities."""
        self._ephemeral_identities.clear()

    # --- Padding ---

    def pad_message(self, message: bytes) -> bytes:
        """Apply padding strategy to message."""
        if self.config.strategy == PaddingStrategy.NONE:
            return message

        elif self.config.strategy == PaddingStrategy.FIXED_BLOCK:
            return self._pad_fixed_block(message)

        elif self.config.strategy == PaddingStrategy.RANDOM_RANGE:
            return self._pad_random_range(message)

        elif self.config.strategy == PaddingStrategy.EXPONENTIAL:
            return self._pad_exponential(message)

        elif self.config.strategy == PaddingStrategy.CONSTANT_RATE:
            return self._pad_constant_rate(message)

        return message

    def _pad_fixed_block(self, message: bytes) -> bytes:
        """Pad to nearest block size."""
        block_size = self.config.block_size
        padding_needed = block_size - (len(message) % block_size)
        if padding_needed == block_size:
            padding_needed = 0
        padding = random_bytes(padding_needed)
        return message + padding

    def _pad_random_range(self, message: bytes) -> bytes:
        """Pad to random size within range."""
        min_size = max(self.config.min_size, len(message))
        max_size = self.config.max_size
        target_size = self._padding_rng.randint(min_size, max_size)
        padding_needed = target_size - len(message)
        padding = random_bytes(padding_needed)
        return message + padding

    def _pad_exponential(self, message: bytes) -> bytes:
        """Pad to exponential bucket."""
        bucket_base = self.config.bucket_base
        bucket_count = self.config.bucket_count

        # Find bucket
        for i in range(bucket_count):
            bucket_size = bucket_base * (2 ** i)
            if len(message) <= bucket_size:
                padding_needed = bucket_size - len(message)
                padding = random_bytes(padding_needed)
                return message + padding

        # Larger than max bucket - pad to next power of 2
        max_bucket = bucket_base * (2 ** (bucket_count - 1))
        next_bucket = max_bucket * 2
        padding_needed = next_bucket - len(message)
        padding = random_bytes(padding_needed)
        return message + padding

    def _pad_constant_rate(self, message: bytes) -> bytes:
        """Pad for constant rate (adds dummy data if needed)."""
        # For constant rate, we ensure minimum size
        min_size = self.config.cover_traffic_size
        if len(message) < min_size:
            padding_needed = min_size - len(message)
            padding = random_bytes(padding_needed)
            return message + padding
        return message

    def unpad_message(self, padded: bytes, original_size: Optional[int] = None) -> bytes:
        """Remove padding (if original size known) or return as-is."""
        # Most padding schemes are not reversible without knowing original size
        # This is a placeholder for schemes that support it
        if original_size is not None and original_size <= len(padded):
            return padded[:original_size]
        return padded

    # --- Cover Traffic ---

    def start_cover_traffic(
        self,
        send_callback: Callable[[bytes], None],
        interval: Optional[float] = None,
        size: Optional[int] = None,
    ) -> None:
        """Start generating cover traffic."""
        self._cover_traffic_callback = send_callback
        self._cover_traffic_active = True
        if interval:
            self.config.cover_traffic_interval = interval
        if size:
            self.config.cover_traffic_size = size

    def stop_cover_traffic(self) -> None:
        """Stop generating cover traffic."""
        self._cover_traffic_active = False
        self._cover_traffic_callback = None

    def tick_cover_traffic(self, now: Optional[float] = None) -> bool:
        """
        Generate cover traffic if interval elapsed.

        Returns True if cover traffic was sent.
        """
        if not self._cover_traffic_active or not self._cover_traffic_callback:
            return False

        now = now or time.time()
        if now - self._last_cover_traffic >= self.config.cover_traffic_interval:
            # Generate dummy message
            dummy = random_bytes(self.config.cover_traffic_size)
            self._cover_traffic_callback(dummy)
            self._last_cover_traffic = now
            return True
        return False

    # --- Onion Routing Lite (Single-Hop) ---

    @dataclass(frozen=True)
    class OnionLayer:
        """Single layer of onion encryption."""
        next_hop: str              # Next hop ephemeral ID
        payload: bytes             # Encrypted payload for next hop
        mac: bytes                 # Authentication tag

    def create_onion_message(
        self,
        final_recipient: str,
        payload: bytes,
        path: List[str],  # List of ephemeral IDs (relays)
        session_keys: Dict[str, bytes],  # ephemeral_id -> shared key
    ) -> bytes:
        """
        Create a single-hop onion message.

        path: [relay1, relay2, ..., final_recipient]
        Encrypts from innermost to outermost.
        """
        if not path:
            raise ValueError("Path cannot be empty")

        if path[-1] != final_recipient:
            raise ValueError("Last hop must be final recipient")

        # Encrypt from innermost outward
        current_payload = payload

        # Each layer: encrypt for next hop
        for hop in reversed(path):
            if hop not in session_keys:
                raise ValueError(f"No session key for hop: {hop}")

            key = session_keys[hop]
            cipher = ChaCha20Poly1305(key)

            # Create layer header: next_hop (ephemeral ID) + encrypted payload
            # Next hop is the next element in path, or empty for final
            idx = path.index(hop)
            next_hop = path[idx + 1] if idx + 1 < len(path) else ""

            layer_data = next_hop.encode() + b"\x00" + current_payload
            nonce = random_bytes(CHACHA20POLY1305_NONCE_BYTES)
            encrypted, _ = cipher.encrypt(layer_data, b"", nonce)

            # Layer format: nonce(12) + encrypted_payload
            current_payload = nonce + encrypted

        return current_payload

    def peel_onion_layer(
        self,
        onion: bytes,
        our_session_key: bytes,
    ) -> tuple[str, bytes]:
        """
        Decrypt one layer of onion.

        Returns (next_hop, remaining_onion).
        """
        if len(onion) < CHACHA20POLY1305_NONCE_BYTES + 16:  # nonce + min ciphertext
            raise CryptoError("Onion too short")

        nonce = onion[:CHACHA20POLY1305_NONCE_BYTES]
        encrypted = onion[CHACHA20POLY1305_NONCE_BYTES:]

        cipher = ChaCha20Poly1305(our_session_key)
        decrypted = cipher.decrypt(encrypted, nonce, b"")

        # Parse: next_hop\0payload
        parts = decrypted.split(b"\x00", 1)
        if len(parts) != 2:
            raise CryptoError("Invalid onion layer format")

        next_hop = parts[0].decode()
        remaining = parts[1]

        return next_hop, remaining


class TrafficAnalyzer:
    """
    Analyzes traffic patterns for metadata leakage detection.

    Can be used to test padding effectiveness.
    """

    def __init__(self, window_size: int = 1000):
        self.window_size = window_size
        self.message_sizes: deque = deque(maxlen=window_size)
        self.message_times: deque = deque(maxlen=window_size)
        self.message_directions: deque = deque(maxlen=window_size)  # 'in' or 'out'

    def record_message(self, size: int, direction: str, timestamp: Optional[float] = None) -> None:
        """Record a message for analysis."""
        self.message_sizes.append(size)
        self.message_times.append(timestamp or time.time())
        self.message_directions.append(direction)

    def get_size_distribution(self) -> Dict[str, Any]:
        """Get message size distribution statistics."""
        if not self.message_sizes:
            return {}

        sizes = list(self.message_sizes)
        return {
            "count": len(sizes),
            "min": min(sizes),
            "max": max(sizes),
            "mean": sum(sizes) / len(sizes),
            "median": sorted(sizes)[len(sizes) // 2],
            "unique_sizes": len(set(sizes)),
        }

    def get_timing_analysis(self) -> Dict[str, Any]:
        """Get timing pattern analysis."""
        if len(self.message_times) < 2:
            return {}

        times = list(self.message_times)
        intervals = [times[i+1] - times[i] for i in range(len(times)-1)]

        return {
            "message_count": len(times),
            "mean_interval": sum(intervals) / len(intervals),
            "min_interval": min(intervals),
            "max_interval": max(intervals),
            "burst_detected": any(i < 0.1 for i in intervals),  # <100ms
        }

    def get_direction_ratio(self) -> Dict[str, float]:
        """Get in/out message ratio."""
        if not self.message_directions:
            return {"in": 0.0, "out": 0.0}

        dirs = list(self.message_directions)
        total = len(dirs)
        inbound = dirs.count('in')
        outbound = dirs.count('out')

        return {
            "in": inbound / total,
            "out": outbound / total,
        }

    def detect_correlation(self, other: 'TrafficAnalyzer') -> float:
        """
        Detect correlation with another traffic stream.

        Returns correlation coefficient (0-1).
        Simple size-based correlation for now.
        """
        if len(self.message_sizes) < 10 or len(other.message_sizes) < 10:
            return 0.0

        # Align by time (simplified)
        sizes1 = list(self.message_sizes)[-100:]
        sizes2 = list(other.message_sizes)[-100:]

        # Pad shorter
        min_len = min(len(sizes1), len(sizes2))
        sizes1 = sizes1[-min_len:]
        sizes2 = sizes2[-min_len:]

        # Pearson correlation
        mean1 = sum(sizes1) / min_len
        mean2 = sum(sizes2) / min_len

        num = sum((a - mean1) * (b - mean2) for a, b in zip(sizes1, sizes2))
        den1 = sum((a - mean1) ** 2 for a in sizes1)
        den2 = sum((b - mean2) ** 2 for b in sizes2)

        if den1 == 0 or den2 == 0:
            return 0.0

        return abs(num / (den1 * den2) ** 0.5)


# --- Anonymous Credentials (Blind Signatures) ---

class BlindSignature:
    """
    Blind signature implementation for anonymous credentials.

    Uses Chaum's blind RSA signature scheme (simplified with Ed25519).
    Note: This is a simplified implementation. Production should use
    a proper blind signature scheme like Blind RSA or BBS+.
    """

    @staticmethod
    def blind_message(message: bytes, blinding_factor: bytes) -> bytes:
        """Blind a message for signing."""
        # Hash message with blinding factor
        return sha256(message + blinding_factor)

    @staticmethod
    def unblind_signature(
        blinded_signature: bytes,
        blinding_factor: bytes,
        public_key: bytes,
    ) -> bytes:
        """Unblind a signature."""
        # Simplified - real implementation depends on scheme
        # This is a placeholder for the concept
        return sha256(blinded_signature + blinding_factor + public_key)

    @staticmethod
    def verify_unblinded(message: bytes, signature: bytes, public_key: bytes) -> bool:
        """Verify an unblinded signature."""
        # Placeholder
        return False


# --- Mixnet Stub (Future) ---

class MixnetClient:
    """
    Stub for future mixnet integration.

    Would provide multi-hop anonymous routing through a mix network.
    """

    def __init__(self):
        self.connected = False
        self.mix_nodes: List[Dict[str, Any]] = []

    def connect(self, mix_nodes: List[Dict[str, Any]]) -> bool:
        """Connect to mixnet."""
        self.mix_nodes = mix_nodes
        self.connected = True
        return True

    def send_anonymous(
        self,
        recipient: str,
        message: bytes,
        hops: int = 3,
    ) -> bool:
        """Send message through mixnet."""
        if not self.connected:
            return False
        # Would implement Sphinx packet construction
        return True

    def receive_anonymous(self) -> Optional[bytes]:
        """Receive message from mixnet."""
        return None


# --- Configuration ---

@dataclass
class MetadataProtectionConfig:
    """Complete metadata protection configuration."""
    padding: PaddingConfig = field(default_factory=PaddingConfig)
    anonymity_mode: AnonymityMode = AnonymityMode.EPHEMERAL_IDS
    ephemeral_id_ttl_seconds: float = 3600
    enable_cover_traffic: bool = False
    cover_traffic_interval: float = 1.0
    cover_traffic_size: int = 256
    onion_routing_enabled: bool = False
    max_onion_hops: int = 3


DEFAULT_METADATA_CONFIG = MetadataProtectionConfig()
