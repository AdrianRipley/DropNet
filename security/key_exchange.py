# SPDX-License-Identifier: GPL-3.0-or-later
"""
Noise IK Pattern Key Exchange for DropNet.

Implements the Noise IK handshake pattern for contact-based key agreement:
- Initiator knows responder's static public key
- Responder learns initiator's static public key during handshake
- Provides mutual authentication and forward secrecy

Pattern: IK
Initiator                                      Responder
-----                                          ---------
<- s                                           ...
...
-> e, es, s, ss                                <- e, ee, se
...
Transport keys derived from handshake hash
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from .crypto import (
    CryptoError,
    X25519KeyPair,
    CHACHA20POLY1305_KEY_BYTES,
    CHACHA20POLY1305_NONCE_BYTES,
    blake2b,
    hkdf,
    DOMAIN_KEY_EXCHANGE,
    random_bytes,
    constant_time_compare,
)


class HandshakeRole(Enum):
    INITIATOR = "initiator"
    RESPONDER = "responder"


class HandshakeState(Enum):
    """Handshake state machine."""
    INIT = "init"
    WRITING_MESSAGE_1 = "writing_message_1"      # -> e, es, s, ss
    READING_MESSAGE_1 = "reading_message_1"      # <- e, ee, se
    WRITING_MESSAGE_2 = "writing_message_2"      # (empty for IK)
    READING_MESSAGE_2 = "reading_message_2"      # (empty for IK)
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class HandshakeResult:
    """Result of a completed Noise IK handshake."""
    # Derived transport keys
    initiator_to_responder_key: bytes  # For initiator -> responder messages
    responder_to_initiator_key: bytes  # For responder -> initiator messages

    # Handshake hash for channel binding
    handshake_hash: bytes

    # Peer's static public key (verified during handshake)
    peer_static_public: bytes

    # Our role in the handshake
    role: HandshakeRole

    # Ephemeral public keys (for debugging/audit)
    our_ephemeral_public: bytes
    peer_ephemeral_public: bytes


@dataclass
class NoiseIKState:
    """Internal state for Noise IK handshake."""
    role: HandshakeRole
    prologue: bytes

    # Static keys
    our_static: X25519KeyPair
    peer_static_public: Optional[bytes] = None  # Known for initiator, learned for responder

    # Ephemeral keys
    our_ephemeral: Optional[X25519KeyPair] = None
    peer_ephemeral_public: Optional[bytes] = None

    # Handshake hash
    h: bytes = field(default_factory=lambda: b"\x00" * 32)
    ck: bytes = field(default_factory=lambda: b"\x00" * 32)

    # Cipher state (for encrypting handshake payloads)
    k: Optional[bytes] = None
    n: int = 0

    # State machine
    state: HandshakeState = HandshakeState.INIT

    # Message buffers
    message_buffer: bytes = b""


class NoiseIK:
    """
    Noise IK Handshake Implementation.

    The IK pattern:
    - Initiator knows responder's static public key beforehand
    - Responder learns initiator's static public key during handshake
    - Both parties authenticate each other's static keys
    - Provides forward secrecy via ephemeral keys
    """

    PROTOCOL_NAME = b"Noise_IK_25519_ChaChaPoly_SHA256"
    HASH_LEN = 32

    def __init__(
        self,
        role: HandshakeRole,
        our_static: X25519KeyPair,
        peer_static_public: Optional[bytes] = None,
        prologue: bytes = b"",
    ):
        """
        Initialize Noise IK handshake.

        Args:
            role: INITIATOR or RESPONDER
            our_static: Our long-term static key pair
            peer_static_public: Peer's static public key (required for initiator)
            prologue: Optional prologue data for channel binding
        """
        if role == HandshakeRole.INITIATOR and peer_static_public is None:
            raise ValueError("Initiator must know responder's static public key")

        if len(prologue) > 255:
            raise ValueError("Prologue too long (max 255 bytes)")

        # Initialize handshake hash with protocol name
        h = blake2b(prologue + self.PROTOCOL_NAME, length=self.HASH_LEN)

        self._state = NoiseIKState(
            role=role,
            prologue=prologue,
            our_static=our_static,
            peer_static_public=peer_static_public,
            h=h,
            ck=h,  # ck starts as h
        )

    # --- Public API ---

    def write_message(self, payload: bytes = b"") -> bytes:
        """
        Write the next handshake message.

        Returns the encoded handshake message to send to peer.
        Raises CryptoError if called in wrong state.
        """
        if self._state.role == HandshakeRole.INITIATOR:
            return self._write_initiator_message(payload)
        else:
            return self._write_responder_message(payload)

    def read_message(self, message: bytes) -> bytes:
        """
        Read and process a handshake message from peer.

        Returns any payload carried in the message (empty for IK).
        Raises CryptoError on validation failure or wrong state.
        """
        if self._state.role == HandshakeRole.INITIATOR:
            return self._read_initiator_message(message)
        else:
            return self._read_responder_message(message)

    def is_completed(self) -> bool:
        """Check if handshake is complete."""
        return self._state.state == HandshakeState.COMPLETED

    def get_result(self) -> HandshakeResult:
        """Get handshake result. Must be called after completion."""
        if not self.is_completed():
            raise CryptoError("Handshake not completed")
        return self._derive_result()

    # --- Initiator Handshake ---

    def _write_initiator_message(self, payload: bytes) -> bytes:
        """Initiator writes message 1: -> e, es, s, ss"""
        if self._state.state != HandshakeState.WRITING_MESSAGE_1 and self._state.state != HandshakeState.INIT:
            raise CryptoError(f"Initiator: invalid state for write: {self._state.state}")

        if self._state.state == HandshakeState.INIT:
            # Generate ephemeral key pair
            self._state.our_ephemeral = X25519KeyPair.generate()
            self._state.state = HandshakeState.WRITING_MESSAGE_1

        # Message pattern: e, es, s, ss
        # e = our ephemeral public key
        e = self._state.our_ephemeral.public_key

        # MixHash(e)
        self._mix_hash(e)

        # es = DH(our_ephemeral, peer_static)
        es = self._state.our_ephemeral.shared_secret(self._state.peer_static_public)
        self._mix_key(es)

        # s = our static public key (encrypted)
        # Encrypt with current k, n
        s_ciphertext = self._encrypt_with_ad(self._state.our_static.public_key)
        self._mix_hash(s_ciphertext)

        # ss = DH(our_static, peer_static)
        ss = self._state.our_static.shared_secret(self._state.peer_static_public)
        self._mix_key(ss)

        # Build message: ||e|| ||s_ciphertext||
        message = e + s_ciphertext

        self._state.state = HandshakeState.COMPLETED
        return message

    def _read_initiator_message(self, message: bytes) -> bytes:
        """Initiator reads message 2 (empty for IK pattern)."""
        if self._state.state != HandshakeState.READING_MESSAGE_2:
            raise CryptoError(f"Initiator: invalid state for read: {self._state.state}")

        # IK has no message 2 from responder
        # But we need to process the responder's ephemeral if they send one
        # For standard IK, responder doesn't send a message 2
        # This is a placeholder for any response
        self._state.state = HandshakeState.COMPLETED
        return b""

    # --- Responder Handshake ---

    def _write_responder_message(self, payload: bytes) -> bytes:
        """Responder writes message 2 (empty for IK)."""
        if self._state.state != HandshakeState.WRITING_MESSAGE_2:
            raise CryptoError(f"Responder: invalid state for write: {self._state.state}")

        # In IK pattern, responder doesn't send a second message
        # The handshake completes after reading message 1
        self._state.state = HandshakeState.COMPLETED
        return b""

    def _read_responder_message(self, message: bytes) -> bytes:
        """Responder reads message 1: <- e, ee, se"""
        if self._state.state != HandshakeState.READING_MESSAGE_1 and self._state.state != HandshakeState.INIT:
            raise CryptoError(f"Responder: invalid state for read: {self._state.state}")

        if self._state.state == HandshakeState.INIT:
            # Generate our ephemeral key pair
            self._state.our_ephemeral = X25519KeyPair.generate()
            self._state.state = HandshakeState.READING_MESSAGE_1

        # Parse message: ||e|| ||s_ciphertext||
        if len(message) < 32 + 32 + 16:  # e(32) + s_ciphertext(32+16 tag)
            raise CryptoError("Message too short")

        peer_e = message[:32]
        s_ciphertext = message[32:]

        # Store peer ephemeral
        self._state.peer_ephemeral_public = peer_e

        # MixHash(e)
        self._mix_hash(peer_e)

        # ee = DH(our_ephemeral, peer_ephemeral)
        ee = self._state.our_ephemeral.shared_secret(peer_e)
        self._mix_key(ee)

        # Decrypt s (peer's static public key)
        peer_s = self._decrypt_with_ad(s_ciphertext)
        if len(peer_s) != 32:
            raise CryptoError("Invalid static public key length")
        self._state.peer_static_public = peer_s

        # MixHash(s_ciphertext)
        self._mix_hash(s_ciphertext)

        # se = DH(our_static, peer_ephemeral)
        se = self._state.our_static.shared_secret(peer_e)
        self._mix_key(se)

        # ss = DH(our_static, peer_static)
        ss = self._state.our_static.shared_secret(peer_s)
        self._mix_key(ss)

        self._state.state = HandshakeState.COMPLETED
        return b""

    # --- Internal Crypto Operations ---

    def _mix_hash(self, data: bytes) -> None:
        """Mix data into handshake hash: h = Hash(h || data)"""
        self._state.h = blake2b(self._state.h + data, length=self.HASH_LEN)

    def _mix_key(self, input_key_material: bytes) -> None:
        """
        Mix key material into chaining key and derive new cipher key.
        ck, k = HKDF(ck, input_key_material)
        """
        # HKDF with ck as salt, input_key_material as IKM
        # Output: 64 bytes = new_ck (32) || k (32)
        output = hkdf(self._state.ck, input_key_material, DOMAIN_KEY_EXCHANGE, 64)
        self._state.ck = output[:32]
        self._state.k = output[32:]
        self._state.n = 0

    def _encrypt_with_ad(self, plaintext: bytes) -> bytes:
        """Encrypt with current cipher state and associated data h."""
        if self._state.k is None:
            # No encryption key yet - send plaintext with zero-length tag
            # Actually, Noise requires encryption once k is set
            # For IK, k is set after first DH (es for initiator, ee for responder)
            raise CryptoError("Cipher key not initialized")

        # Use ChaCha20-Poly1305 with nonce = n (8 bytes LE) + 4 zero bytes
        from .crypto import ChaCha20Poly1305
        cipher = ChaCha20Poly1305(self._state.k)
        nonce = self._state.n.to_bytes(8, 'little') + b"\x00" * 4
        ciphertext, _ = cipher.encrypt(plaintext, self._state.h, nonce)
        self._state.n += 1
        return ciphertext

    def _decrypt_with_ad(self, ciphertext: bytes) -> bytes:
        """Decrypt with current cipher state and associated data h."""
        if self._state.k is None:
            raise CryptoError("Cipher key not initialized")

        from .crypto import ChaCha20Poly1305
        cipher = ChaCha20Poly1305(self._state.k)
        nonce = self._state.n.to_bytes(8, 'little') + b"\x00" * 4
        plaintext = cipher.decrypt(ciphertext, nonce, self._state.h)
        self._state.n += 1
        return plaintext

    def _derive_result(self) -> HandshakeResult:
        """Derive final transport keys from handshake state."""
        # Two keys from final ck: HKDF(ck, "", 2)
        # Actually Noise derives two keys: k1, k2 = HKDF(ck, zero_len, 2)
        # Using HKDF with empty input
        output = hkdf(self._state.ck, b"", DOMAIN_KEY_EXCHANGE, 64)

        if self._state.role == HandshakeRole.INITIATOR:
            initiator_to_responder = output[:32]
            responder_to_initiator = output[32:]
        else:
            # Responder's perspective: they receive on first key, send on second
            responder_to_initiator = output[:32]
            initiator_to_responder = output[32:]

        return HandshakeResult(
            initiator_to_responder_key=initiator_to_responder,
            responder_to_initiator_key=responder_to_initiator,
            handshake_hash=self._state.h,
            peer_static_public=self._state.peer_static_public,
            role=self._state.role,
            our_ephemeral_public=self._state.our_ephemeral.public_key,
            peer_ephemeral_public=self._state.peer_ephemeral_public,
        )


# --- High-level API ---

def perform_ik_handshake_initiator(
    our_static: X25519KeyPair,
    peer_static_public: bytes,
    prologue: bytes = b"",
    send_message: callable = None,
    recv_message: callable = None,
) -> HandshakeResult:
    """
    Perform full IK handshake as initiator.

    Args:
        our_static: Our static key pair
        peer_static_public: Peer's static public key
        prologue: Optional prologue
        send_message: Callback to send bytes (blocking)
        recv_message: Callback to receive bytes (blocking)

    If send/recv not provided, returns handshake object for manual driving.
    """
    handshake = NoiseIK(
        role=HandshakeRole.INITIATOR,
        our_static=our_static,
        peer_static_public=peer_static_public,
        prologue=prologue,
    )

    # Write and send message 1
    msg1 = handshake.write_message()
    if send_message:
        send_message(msg1)

    # For IK, handshake completes after sending message 1
    # (responder doesn't send a message back in basic IK)
    if recv_message:
        # Optional: read any response
        try:
            response = recv_message()
            handshake.read_message(response)
        except Exception:
            pass  # Ignore response for basic IK

    return handshake.get_result()


def perform_ik_handshake_responder(
    our_static: X25519KeyPair,
    prologue: bytes = b"",
    send_message: callable = None,
    recv_message: callable = None,
) -> HandshakeResult:
    """
    Perform full IK handshake as responder.

    Args:
        our_static: Our static key pair
        prologue: Optional prologue
        send_message: Callback to send bytes (blocking)
        recv_message: Callback to receive bytes (blocking)
    """
    handshake = NoiseIK(
        role=HandshakeRole.RESPONDER,
        our_static=our_static,
        peer_static_public=None,  # Learned during handshake
        prologue=prologue,
    )

    # Read message 1
    if recv_message:
        msg1 = recv_message()
        handshake.read_message(msg1)

    # Write message 2 (empty for IK)
    msg2 = handshake.write_message()
    if send_message:
        send_message(msg2)

    return handshake.get_result()


# --- Transport Key Pair for Encrypted Messaging ---

@dataclass
class TransportKeys:
    """Symmetric keys for encrypted transport after handshake."""
    send_key: bytes   # Key for sending messages
    recv_key: bytes   # Key for receiving messages
    handshake_hash: bytes

    # Message counters for nonce derivation
    send_counter: int = 0
    recv_counter: int = 0

    def get_send_nonce(self) -> bytes:
        """Get next nonce for sending."""
        nonce = self.send_counter.to_bytes(8, 'little') + b"\x00" * 4
        self.send_counter += 1
        return nonce

    def get_recv_nonce(self) -> bytes:
        """Get next nonce for receiving."""
        nonce = self.recv_counter.to_bytes(8, 'little') + b"\x00" * 4
        self.recv_counter += 1
        return nonce

    @classmethod
    def from_handshake(cls, result: HandshakeResult) -> TransportKeys:
        """Create transport keys from handshake result."""
        if result.role == HandshakeRole.INITIATOR:
            return cls(
                send_key=result.initiator_to_responder_key,
                recv_key=result.responder_to_initiator_key,
                handshake_hash=result.handshake_hash,
            )
        else:
            return cls(
                send_key=result.responder_to_initiator_key,
                recv_key=result.initiator_to_responder_key,
                handshake_hash=result.handshake_hash,
            )


def encrypt_transport_message(
    keys: TransportKeys,
    plaintext: bytes,
    associated_data: bytes = b"",
) -> tuple[bytes, bytes]:
    """
    Encrypt a transport message.

    Returns (ciphertext, nonce).
    """
    from .crypto import ChaCha20Poly1305
    cipher = ChaCha20Poly1305(keys.send_key)
    nonce = keys.get_send_nonce()
    # Include handshake hash in AD for channel binding
    ad = keys.handshake_hash + associated_data
    ciphertext, _ = cipher.encrypt(plaintext, ad, nonce)
    return ciphertext, nonce


def decrypt_transport_message(
    keys: TransportKeys,
    ciphertext: bytes,
    nonce: bytes,
    associated_data: bytes = b"",
) -> bytes:
    """Decrypt a transport message."""
    from .crypto import ChaCha20Poly1305
    cipher = ChaCha20Poly1305(keys.recv_key)
    ad = keys.handshake_hash + associated_data
    return cipher.decrypt(ciphertext, nonce, ad)
