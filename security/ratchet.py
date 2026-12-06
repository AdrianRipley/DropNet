# SPDX-License-Identifier: GPL-3.0-or-later
"""
Double Ratchet Implementation for DropNet.

Provides forward secrecy and post-compromise security for message encryption.
Based on the Signal Protocol's double ratchet algorithm.

Components:
- Root ratchet (DH ratchet): Updates root key on each DH exchange
- Chain ratchet (symmetric ratchet): Derives message keys from chain key
- Sending and receiving chains for each direction
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Dict, List, Tuple
import secrets

from .crypto import (
    CryptoError,
    X25519KeyPair,
    CHACHA20POLY1305_KEY_BYTES,
    CHACHA20POLY1305_NONCE_BYTES,
    hkdf,
    blake2b,
    random_bytes,
    ChaCha20Poly1305,
    DOMAIN_RATCHET_CHAIN,
)
from .key_exchange import HandshakeResult, TransportKeys


# Constants
RATCHET_KEY_BYTES = 32
CHAIN_KEY_BYTES = 32
MESSAGE_KEY_BYTES = 32
MAX_SKIPPED_MESSAGE_KEYS = 1000  # Maximum skipped keys to store
RATCHET_STEP_LIMIT = 1000  # Force DH ratchet after this many steps


@dataclass(frozen=True)
class MessageKeys:
    """Keys for a single message."""
    message_key: bytes      # For encrypting/decrypting message
    chain_key: bytes        # Next chain key
    nonce: bytes            # Nonce for this message


@dataclass
class ChainState:
    """State for a sending or receiving chain."""
    chain_key: Optional[bytes] = None
    message_number: int = 0  # N in the Signal spec
    # Skipped message keys: message_number -> (message_key, nonce)
    skipped_keys: Dict[int, Tuple[bytes, bytes]] = field(default_factory=dict)


@dataclass
class RatchetState:
    """Complete double ratchet state."""
    # Root key for DH ratchet
    root_key: bytes

    # Our current DH key pair
    our_dh: X25519KeyPair

    # Their DH public key (None until first message received)
    their_dh_public: Optional[bytes] = None

    # Sending chain (we encrypt with this)
    sending_chain: ChainState = field(default_factory=ChainState)

    # Receiving chain (we decrypt with this)
    receiving_chain: ChainState = field(default_factory=ChainState)

    # Previous receiving chain (for handling out-of-order messages after DH ratchet)
    previous_receiving_chain: Optional[ChainState] = None

    # Message counters
    sent_messages: int = 0
    received_messages: int = 0

    # Ratchet step counter (for forcing DH ratchet)
    ratchet_steps: int = 0


class DoubleRatchet:
    """
    Double Ratchet implementation for end-to-end encryption.

    Provides:
    - Forward secrecy: Compromise of current keys doesn't reveal past messages
    - Post-compromise security: Compromise is healed by next DH ratchet
    - Out-of-order message delivery: Skipped message keys stored temporarily
    """

    def __init__(
        self,
        handshake_result: HandshakeResult,
        our_role: str,  # "initiator" or "responder"
    ):
        """
        Initialize from Noise IK handshake result.

        The handshake provides:
        - root_key: derived from handshake CK
        - Our initial DH key pair (ephemeral from handshake)
        """
        # Derive initial root key from handshake
        # The handshake hash serves as initial root key
        self._state = RatchetState(
            root_key=handshake_result.handshake_hash,
            our_dh=X25519KeyPair(
                private_key=secrets.token_bytes(32),  # Will be replaced
                public_key=handshake_result.our_ephemeral_public,
            ),
        )

        # Initialize sending chain with our transport send key
        if our_role == "initiator":
            self._state.sending_chain.chain_key = handshake_result.initiator_to_responder_key
        else:
            self._state.sending_chain.chain_key = handshake_result.responder_to_initiator_key

        # Receiving chain key will be set when we receive first message with DH ratchet
        # For now, use the other key
        if our_role == "initiator":
            self._state.receiving_chain.chain_key = handshake_result.responder_to_initiator_key
        else:
            self._state.receiving_chain.chain_key = handshake_result.initiator_to_responder_key

        # Our DH key pair for future ratchets
        self._state.our_dh = X25519KeyPair.generate()

    # --- Public API ---

    def ratchet_encrypt(self, plaintext: bytes, associated_data: bytes = b"") -> RatchetMessage:
        """
        Encrypt a message using the current sending chain.

        Performs DH ratchet if needed (based on step limit or explicit request).
        Returns a RatchetMessage with header and ciphertext.
        """
        # Check if we should perform DH ratchet
        if self._should_ratchet():
            self._ratchet_sending()

        # Derive next message key
        message_keys = self._next_message_keys(self._state.sending_chain)

        # Encrypt with message key
        cipher = ChaCha20Poly1305(message_keys.message_key)
        nonce = message_keys.nonce
        # Include associated data and ratchet header info
        ad = associated_data + self._get_header_ad()
        ciphertext, _ = cipher.encrypt(plaintext, ad, nonce)

        # Build header
        header = RatchetHeader(
            dh_public=self._state.our_dh.public_key,
            previous_chain_length=self._state.sending_chain.message_number,
            message_number=message_keys.message_number - 1,  # 0-indexed
        )

        self._state.sent_messages += 1
        self._state.ratchet_steps += 1

        return RatchetMessage(header=header, ciphertext=ciphertext)

    def ratchet_decrypt(
        self,
        message: RatchetMessage,
        associated_data: bytes = b"",
    ) -> bytes:
        """
        Decrypt a message using the receiving chain.

        Handles:
        - Normal in-order decryption
        - Out-of-order via skipped message keys
        - DH ratchet when peer's DH key changes
        """
        header = message.header

        # Check if peer's DH key changed (DH ratchet)
        if (self._state.their_dh_public is not None and
            not self._keys_equal(header.dh_public, self._state.their_dh_public)):
            # DH ratchet triggered
            self._ratchet_receiving(header.dh_public)

        # Try to decrypt with current receiving chain
        try:
            return self._try_decrypt(
                self._state.receiving_chain,
                message,
                associated_data,
            )
        except CryptoError:
            pass

        # Try previous receiving chain (if we just ratcheted)
        if self._state.previous_receiving_chain:
            try:
                return self._try_decrypt(
                    self._state.previous_receiving_chain,
                    message,
                    associated_data,
                )
            except CryptoError:
                pass

        # Try skipped message keys in current chain
        if header.message_number in self._state.receiving_chain.skipped_keys:
            return self._decrypt_skipped(
                self._state.receiving_chain,
                message,
                associated_data,
            )

        # Try skipped message keys in previous chain
        if (self._state.previous_receiving_chain and
            header.message_number in self._state.previous_receiving_chain.skipped_keys):
            return self._decrypt_skipped(
                self._state.previous_receiving_chain,
                message,
                associated_data,
            )

        raise CryptoError("Unable to decrypt: no matching key found")

    def get_ratchet_state(self) -> RatchetState:
        """Get current ratchet state (for serialization)."""
        return self._state

    def serialize(self) -> bytes:
        """Serialize ratchet state for storage."""
        import json
        state = self._state
        data = {
            "root_key": state.root_key.hex(),
            "our_dh_private": state.our_dh.private_key.hex(),
            "our_dh_public": state.our_dh.public_key.hex(),
            "their_dh_public": state.their_dh_public.hex() if state.their_dh_public else None,
            "sending_chain": {
                "chain_key": state.sending_chain.chain_key.hex() if state.sending_chain.chain_key else None,
                "message_number": state.sending_chain.message_number,
                "skipped_keys": {
                    str(k): (v[0].hex(), v[1].hex())
                    for k, v in state.sending_chain.skipped_keys.items()
                },
            },
            "receiving_chain": {
                "chain_key": state.receiving_chain.chain_key.hex() if state.receiving_chain.chain_key else None,
                "message_number": state.receiving_chain.message_number,
                "skipped_keys": {
                    str(k): (v[0].hex(), v[1].hex())
                    for k, v in state.receiving_chain.skipped_keys.items()
                },
            },
            "previous_receiving_chain": {
                "chain_key": state.previous_receiving_chain.chain_key.hex() if state.previous_receiving_chain and state.previous_receiving_chain.chain_key else None,
                "message_number": state.previous_receiving_chain.message_number if state.previous_receiving_chain else None,
                "skipped_keys": {
                    str(k): (v[0].hex(), v[1].hex())
                    for k, v in state.previous_receiving_chain.skipped_keys.items()
                } if state.previous_receiving_chain else None,
            } if state.previous_receiving_chain else None,
            "sent_messages": state.sent_messages,
            "received_messages": state.received_messages,
            "ratchet_steps": state.ratchet_steps,
        }
        return json.dumps(data).encode()

    @classmethod
    def deserialize(cls, data: bytes) -> DoubleRatchet:
        """Deserialize ratchet state from storage."""
        import json
        obj = json.loads(data.decode())

        # Reconstruct state
        state = RatchetState(
            root_key=bytes.fromhex(obj["root_key"]),
            our_dh=X25519KeyPair.from_private_key(bytes.fromhex(obj["our_dh_private"])),
        )
        if obj["their_dh_public"]:
            state.their_dh_public = bytes.fromhex(obj["their_dh_public"])

        # Sending chain
        sc = obj["sending_chain"]
        state.sending_chain = ChainState(
            chain_key=bytes.fromhex(sc["chain_key"]) if sc["chain_key"] else None,
            message_number=sc["message_number"],
            skipped_keys={
                int(k): (bytes.fromhex(v[0]), bytes.fromhex(v[1]))
                for k, v in sc["skipped_keys"].items()
            },
        )

        # Receiving chain
        rc = obj["receiving_chain"]
        state.receiving_chain = ChainState(
            chain_key=bytes.fromhex(rc["chain_key"]) if rc["chain_key"] else None,
            message_number=rc["message_number"],
            skipped_keys={
                int(k): (bytes.fromhex(v[0]), bytes.fromhex(v[1]))
                for k, v in rc["skipped_keys"].items()
            },
        )

        # Previous receiving chain
        if obj["previous_receiving_chain"]:
            prc = obj["previous_receiving_chain"]
            state.previous_receiving_chain = ChainState(
                chain_key=bytes.fromhex(prc["chain_key"]) if prc["chain_key"] else None,
                message_number=prc["message_number"],
                skipped_keys={
                    int(k): (bytes.fromhex(v[0]), bytes.fromhex(v[1]))
                    for k, v in (prc["skipped_keys"] or {}).items()
                },
            )

        state.sent_messages = obj["sent_messages"]
        state.received_messages = obj["received_messages"]
        state.ratchet_steps = obj["ratchet_steps"]

        # Create instance without handshake
        ratchet = cls.__new__(cls)
        ratchet._state = state
        return ratchet

    # --- Internal Methods ---

    def _should_ratchet(self) -> bool:
        """Check if we should perform a DH ratchet."""
        return self._state.ratchet_steps >= RATCHET_STEP_LIMIT

    def _ratchet_sending(self) -> None:
        """Perform DH ratchet for sending chain."""
        # Generate new DH key pair
        self._state.our_dh = X25519KeyPair.generate()

        # DH ratchet will be completed when peer responds
        # For now, we just reset our ratchet step counter
        self._state.ratchet_steps = 0

    def _ratchet_receiving(self, their_new_dh_public: bytes) -> None:
        """Perform DH ratchet for receiving chain (peer initiated)."""
        # Save current receiving chain as previous
        self._state.previous_receiving_chain = self._state.receiving_chain

        # Compute shared secret
        shared_secret = self._state.our_dh.shared_secret(their_new_dh_public)

        # Root ratchet: root_key = HKDF(root_key, shared_secret)
        output = hkdf(self._state.root_key, shared_secret, DOMAIN_RATCHET_CHAIN, 64)
        self._state.root_key = output[:32]
        new_receiving_chain_key = output[32:]

        # Initialize new receiving chain
        self._state.receiving_chain = ChainState(
            chain_key=new_receiving_chain_key,
            message_number=0,
        )

        # Update their DH public key
        self._state.their_dh_public = their_new_dh_public

        # Also ratchet our sending chain (we'll use new root key next time we ratchet)
        # The sending chain ratchet happens when we send our next message with new DH
        sending_output = hkdf(self._state.root_key, shared_secret, DOMAIN_RATCHET_CHAIN + b"-send", 32)
        self._state.sending_chain.chain_key = sending_output

        self._state.ratchet_steps = 0

    def _next_message_keys(self, chain: ChainState) -> MessageKeys:
        """Derive next message key from chain key (symmetric ratchet)."""
        if chain.chain_key is None:
            raise CryptoError("Chain key not initialized")

        # Chain key -> (next_chain_key, message_key)
        # Using HKDF with chain key as input
        output = hkdf(b"\x00" * 32, chain.chain_key, DOMAIN_RATCHET_CHAIN + b"-msg", 64)
        next_chain_key = output[:32]
        message_key = output[32:]

        # Generate nonce from message number
        nonce = chain.message_number.to_bytes(8, 'little') + b"\x00" * 4

        # Update chain
        chain.chain_key = next_chain_key
        message_number = chain.message_number
        chain.message_number += 1

        return MessageKeys(
            message_key=message_key,
            chain_key=next_chain_key,
            nonce=nonce,
        )

    def _try_decrypt(
        self,
        chain: ChainState,
        message: RatchetMessage,
        associated_data: bytes,
    ) -> bytes:
        """Try to decrypt with a specific chain."""
        header = message.header

        # Skip ahead if message is from future
        while chain.message_number <= header.message_number:
            # Store skipped key
            if chain.message_number < header.message_number:
                skipped_keys = self._next_message_keys(chain)
                chain.skipped_keys[skipped_keys.message_number] = (skipped_keys.message_key, skipped_keys.nonce)

                # Limit skipped keys
                if len(chain.skipped_keys) > MAX_SKIPPED_MESSAGE_KEYS:
                    # Remove oldest
                    oldest = min(chain.skipped_keys.keys())
                    del chain.skipped_keys[oldest]
            else:
                # This is the message we want
                message_keys = self._next_message_keys(chain)
                break

        # Decrypt
        cipher = ChaCha20Poly1305(message_keys.message_key)
        ad = associated_data + self._get_header_ad()
        plaintext = cipher.decrypt(message.ciphertext, message_keys.nonce, ad)

        self._state.received_messages += 1
        return plaintext

    def _decrypt_skipped(
        self,
        chain: ChainState,
        message: RatchetMessage,
        associated_data: bytes,
    ) -> bytes:
        """Decrypt using a skipped message key."""
        header = message.header
        message_key, nonce = chain.skipped_keys.pop(header.message_number)

        cipher = ChaCha20Poly1305(message_key)
        ad = associated_data + self._get_header_ad()
        plaintext = cipher.decrypt(message.ciphertext, nonce, ad)

        self._state.received_messages += 1
        return plaintext

    def _get_header_ad(self) -> bytes:
        """Get additional data from ratchet header for encryption."""
        # Include our DH public key in AD for binding
        return b"DR" + self._state.our_dh.public_key

    def _keys_equal(self, key1: bytes, key2: bytes) -> bool:
        """Constant-time key comparison."""
        if len(key1) != len(key2):
            return False
        result = 0
        for a, b in zip(key1, key2):
            result |= a ^ b
        return result == 0


@dataclass
class RatchetHeader:
    """Double ratchet message header."""
    dh_public: bytes              # Our current DH public key
    previous_chain_length: int    # Length of previous sending chain (for skipped keys)
    message_number: int           # Message number in current chain (0-indexed)

    def serialize(self) -> bytes:
        """Serialize header to bytes."""
        return (
            self.dh_public +
            self.previous_chain_length.to_bytes(4, 'big') +
            self.message_number.to_bytes(4, 'big')
        )

    @classmethod
    def deserialize(cls, data: bytes) -> RatchetHeader:
        """Deserialize header from bytes."""
        if len(data) != 32 + 4 + 4:
            raise ValueError(f"Invalid header length: {len(data)}")
        return cls(
            dh_public=data[:32],
            previous_chain_length=int.from_bytes(data[32:36], 'big'),
            message_number=int.from_bytes(data[36:40], 'big'),
        )


@dataclass
class RatchetMessage:
    """Complete ratchet message with header and ciphertext."""
    header: RatchetHeader
    ciphertext: bytes

    def serialize(self) -> bytes:
        """Serialize full message."""
        header_bytes = self.header.serialize()
        return (
            len(header_bytes).to_bytes(2, 'big') +
            header_bytes +
            self.ciphertext
        )

    @classmethod
    def deserialize(cls, data: bytes) -> RatchetMessage:
        """Deserialize full message."""
        if len(data) < 2:
            raise ValueError("Message too short")
        header_len = int.from_bytes(data[:2], 'big')
        if len(data) < 2 + header_len:
            raise ValueError("Message truncated")
        header = RatchetHeader.deserialize(data[2:2+header_len])
        ciphertext = data[2+header_len:]
        return cls(header=header, ciphertext=ciphertext)


# --- Session Management ---

@dataclass
class RatchetSession:
    """
    Manages a double ratchet session with a contact.

    Handles multiple concurrent sessions (e.g., multiple devices).
    """
    contact_id: str
    ratchet: DoubleRatchet
    created_at: float
    last_used: float
    is_active: bool = True

    def encrypt(self, plaintext: bytes, associated_data: bytes = b"") -> RatchetMessage:
        self.last_used = __import__('time').time()
        return self.ratchet.ratchet_encrypt(plaintext, associated_data)

    def decrypt(self, message: RatchetMessage, associated_data: bytes = b"") -> bytes:
        self.last_used = __import__('time').time()
        return self.ratchet.ratchet_decrypt(message, associated_data)


class RatchetSessionManager:
    """
    Manages multiple ratchet sessions per contact.

    Provides session persistence, cleanup, and migration.
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._sessions: Dict[str, RatchetSession] = {}  # session_id -> session
        self._init_db()

    def _init_db(self) -> None:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS ratchet_sessions (
                    session_id TEXT PRIMARY KEY,
                    contact_id TEXT NOT NULL,
                    ratchet_state BLOB NOT NULL,
                    created_at REAL NOT NULL,
                    last_used REAL NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_ratchet_contact ON ratchet_sessions(contact_id);
            ''')
            conn.commit()

    def create_session(
        self,
        contact_id: str,
        handshake_result: HandshakeResult,
        our_role: str,
        session_id: Optional[str] = None,
    ) -> RatchetSession:
        """Create a new ratchet session from handshake."""
        ratchet = DoubleRatchet(handshake_result, our_role)
        session_id = session_id or f"{contact_id}_{__import__('time').time()}"
        session = RatchetSession(
            contact_id=contact_id,
            ratchet=ratchet,
            created_at=__import__('time').time(),
            last_used=__import__('time').time(),
        )
        self._sessions[session_id] = session
        self._persist_session(session_id, session)
        return session

    def get_session(self, session_id: str) -> Optional[RatchetSession]:
        """Get a session by ID."""
        if session_id in self._sessions:
            return self._sessions[session_id]
        # Try loading from DB
        return self._load_session(session_id)

    def get_active_session(self, contact_id: str) -> Optional[RatchetSession]:
        """Get the most recently used active session for a contact."""
        sessions = [
            s for s in self._sessions.values()
            if s.contact_id == contact_id and s.is_active
        ]
        if not sessions:
            # Load from DB
            sessions = self._load_contact_sessions(contact_id)
        if sessions:
            return max(sessions, key=lambda s: s.last_used)
        return None

    def _persist_session(self, session_id: str, session: RatchetSession) -> None:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                INSERT OR REPLACE INTO ratchet_sessions
                (session_id, contact_id, ratchet_state, created_at, last_used, is_active)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                session_id,
                session.contact_id,
                session.ratchet.serialize(),
                session.created_at,
                session.last_used,
                int(session.is_active),
            ))
            conn.commit()

    def _load_session(self, session_id: str) -> Optional[RatchetSession]:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute('''
                SELECT contact_id, ratchet_state, created_at, last_used, is_active
                FROM ratchet_sessions
                WHERE session_id = ?
            ''', (session_id,)).fetchone()

        if row:
            ratchet = DoubleRatchet.deserialize(row[1])
            session = RatchetSession(
                contact_id=row[0],
                ratchet=ratchet,
                created_at=row[2],
                last_used=row[3],
                is_active=bool(row[4]),
            )
            self._sessions[session_id] = session
            return session
        return None

    def _load_contact_sessions(self, contact_id: str) -> List[RatchetSession]:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute('''
                SELECT session_id, contact_id, ratchet_state, created_at, last_used, is_active
                FROM ratchet_sessions
                WHERE contact_id = ? AND is_active = 1
                ORDER BY last_used DESC
            ''', (contact_id,)).fetchall()

        sessions = []
        for row in rows:
            ratchet = DoubleRatchet.deserialize(row[2])
            session = RatchetSession(
                contact_id=row[1],
                ratchet=ratchet,
                created_at=row[3],
                last_used=row[4],
                is_active=bool(row[5]),
            )
            self._sessions[row[0]] = session
            sessions.append(session)
        return sessions

    def close_session(self, session_id: str) -> bool:
        """Close and remove a session."""
        if session_id in self._sessions:
            self._sessions[session_id].is_active = False
            self._persist_session(session_id, self._sessions[session_id])
            del self._sessions[session_id]
            return True
        return False

    def cleanup_old_sessions(self, contact_id: str, max_sessions: int = 5) -> int:
        """Keep only the most recent N sessions per contact."""
        sessions = [
            (sid, s) for sid, s in self._sessions.items()
            if s.contact_id == contact_id
        ]
        sessions.sort(key=lambda x: x[1].last_used, reverse=True)

        removed = 0
        for session_id, session in sessions[max_sessions:]:
            session.is_active = False
            self._persist_session(session_id, session)
            del self._sessions[session_id]
            removed += 1
        return removed
