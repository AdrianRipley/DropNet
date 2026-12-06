# SPDX-License-Identifier: GPL-3.0-or-later
"""
Identity management for DropNet security foundations.

Provides:
- Long-term identity keys (Ed25519 for signing, X25519 for key agreement)
- Key rotation and lifecycle management
- Identity verification and trust-on-first-use (TOFU)
- Contact identity storage and pinning
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Optional, List, Dict, Any

from .crypto import (
    CryptoError,
    Ed25519KeyPair,
    X25519KeyPair,
    sha256,
    blake2b,
    format_safety_number,
    verify_safety_number,
    random_bytes,
    constant_time_compare,
    DOMAIN_IDENTITY_SIGNING,
)
from .key_exchange import HandshakeRole, NoiseIK, perform_ik_handshake_initiator, perform_ik_handshake_responder


class IdentityType(Enum):
    """Type of identity key."""
    LONG_TERM = "long_term"      # Persistent identity (Ed25519)
    EPHEMERAL = "ephemeral"      # Per-session (X25519)
    PRE_KEY = "pre_key"          # For async key exchange (X25519)
    ROTATED = "rotated"          # Previous long-term key (archived)


class TrustLevel(Enum):
    """Trust level for a contact identity."""
    UNVERIFIED = "unverified"    # TOFU - first contact, not verified
    VERIFIED = "verified"        # Safety number verified
    PINNED = "pinned"            # Key pinned (key rotation detected)
    REVOKED = "revoked"          # Key explicitly revoked
    EXPIRED = "expired"          # Key past rotation interval


@dataclass(frozen=True)
class IdentityKeyPair:
    """Combined identity key pair (signing + key agreement)."""
    # Ed25519 for signing/verification
    signing_key: Ed25519KeyPair
    # X25519 for key agreement (derived from signing key or independent)
    agreement_key: X25519KeyPair

    # Metadata
    key_id: str                    # SHA-256 fingerprint of signing public key (first 16 hex chars)
    created_at: float              # Unix timestamp
    expires_at: Optional[float] = None  # Unix timestamp, None = no expiry
    key_type: IdentityType = IdentityType.LONG_TERM
    previous_key_id: Optional[str] = None  # For key rotation chain

    def __post_init__(self):
        # Verify key_id matches signing public key
        expected_id = sha256(self.signing_key.public_key)[:8].hex()
        if self.key_id != expected_id:
            raise ValueError(f"Key ID mismatch: expected {expected_id}, got {self.key_id}")

    @property
    def is_expired(self) -> bool:
        if self.expires_at is None:
            return False
        return time.time() > self.expires_at

    @property
    def safety_number(self) -> str:
        """Get safety number for this identity (uses signing key)."""
        return format_safety_number(self.signing_key.public_key, self.agreement_key.public_key)

    def verify_safety_number(self, safety_number: str) -> bool:
        """Verify a safety number matches this identity."""
        return verify_safety_number(self.signing_key.public_key, self.agreement_key.public_key, safety_number)

    def sign(self, message: bytes) -> bytes:
        """Sign a message with identity signing key."""
        # Domain-separate the message
        domain_message = DOMAIN_IDENTITY_SIGNING + message
        return self.signing_key.sign(domain_message)

    def verify_signature(self, message: bytes, signature: bytes) -> bool:
        """Verify a signature with identity signing key."""
        domain_message = DOMAIN_IDENTITY_SIGNING + message
        return self.signing_key.verify(domain_message, signature)


@dataclass
class ContactIdentity:
    """Stored identity for a contact."""
    contact_id: str                    # Our local identifier for this contact
    their_signing_public: bytes        # Their Ed25519 public key
    their_agreement_public: bytes      # Their X25519 public key
    key_id: str                        # Their key fingerprint
    trust_level: TrustLevel = TrustLevel.UNVERIFIED
    first_seen: float = 0.0
    last_seen: float = 0.0
    verified_at: Optional[float] = None
    pinned_at: Optional[float] = None
    safety_number_verified: bool = False
    notes: str = ""

    def __post_init__(self):
        if self.first_seen == 0.0:
            self.first_seen = time.time()
        if self.last_seen == 0.0:
            self.last_seen = time.time()

    @property
    def safety_number(self) -> str:
        return format_safety_number(self.their_signing_public, self.their_agreement_public)

    def update_seen(self) -> None:
        self.last_seen = time.time()

    def verify(self, safety_number: str) -> bool:
        """Verify contact's safety number."""
        if verify_safety_number(self.their_signing_public, self.their_agreement_public, safety_number):
            self.trust_level = TrustLevel.VERIFIED
            self.verified_at = time.time()
            self.safety_number_verified = True
            return True
        return False

    def pin_key(self) -> None:
        """Pin current key (after rotation detected)."""
        self.trust_level = TrustLevel.PINNED
        self.pinned_at = time.time()

    def revoke(self) -> None:
        """Revoke trust in this identity."""
        self.trust_level = TrustLevel.REVOKED


class IdentityStore:
    """
    Persistent storage for local identity and contact identities.

    Uses SQLite for durability and concurrent access safety.
    """

    SCHEMA_VERSION = 1

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        """Initialize database schema."""
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(f'''
                CREATE TABLE IF NOT EXISTS schema_version (
                    version INTEGER PRIMARY KEY
                );
                INSERT OR IGNORE INTO schema_version VALUES ({self.SCHEMA_VERSION});

                CREATE TABLE IF NOT EXISTS local_identity (
                    key_id TEXT PRIMARY KEY,
                    signing_private_key BLOB NOT NULL,
                    signing_public_key BLOB NOT NULL,
                    agreement_private_key BLOB NOT NULL,
                    agreement_public_key BLOB NOT NULL,
                    key_type TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    previous_key_id TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS contact_identities (
                    contact_id TEXT PRIMARY KEY,
                    their_signing_public BLOB NOT NULL,
                    their_agreement_public BLOB NOT NULL,
                    key_id TEXT NOT NULL,
                    trust_level TEXT NOT NULL,
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    verified_at REAL,
                    pinned_at REAL,
                    safety_number_verified INTEGER NOT NULL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    FOREIGN KEY (key_id) REFERENCES local_identity(key_id)
                );

                CREATE INDEX IF NOT EXISTS idx_contact_key_id ON contact_identities(key_id);
                CREATE INDEX IF NOT EXISTS idx_contact_trust ON contact_identities(trust_level);
            ''')
            conn.commit()

    # --- Local Identity Management ---

    def generate_identity(
        self,
        key_type: IdentityType = IdentityType.LONG_TERM,
        expires_in_days: Optional[int] = None,
        previous_key_id: Optional[str] = None,
    ) -> IdentityKeyPair:
        """Generate a new local identity key pair."""
        signing_key = Ed25519KeyPair.generate()
        agreement_key = X25519KeyPair.generate()

        key_id = sha256(signing_key.public_key)[:8].hex()
        created_at = time.time()
        expires_at = created_at + (expires_in_days * 86400) if expires_in_days else None

        identity = IdentityKeyPair(
            signing_key=signing_key,
            agreement_key=agreement_key,
            key_id=key_id,
            created_at=created_at,
            expires_at=expires_at,
            key_type=key_type,
            previous_key_id=previous_key_id,
        )

        self._store_local_identity(identity)
        return identity

    def _store_local_identity(self, identity: IdentityKeyPair) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                INSERT INTO local_identity
                (key_id, signing_private_key, signing_public_key, agreement_private_key,
                 agreement_public_key, key_type, created_at, expires_at, previous_key_id, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            ''', (
                identity.key_id,
                identity.signing_key.private_key,
                identity.signing_key.public_key,
                identity.agreement_key.private_key,
                identity.agreement_key.public_key,
                identity.key_type.value,
                identity.created_at,
                identity.expires_at,
                identity.previous_key_id,
            ))
            conn.commit()

    def get_active_identity(self) -> Optional[IdentityKeyPair]:
        """Get the currently active long-term identity."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute('''
                SELECT key_id, signing_private_key, signing_public_key, agreement_private_key,
                       agreement_public_key, key_type, created_at, expires_at, previous_key_id
                FROM local_identity
                WHERE is_active = 1 AND key_type = ?
                ORDER BY created_at DESC LIMIT 1
            ''', (IdentityType.LONG_TERM.value,)).fetchone()

        if row:
            return self._row_to_identity(row)
        return None

    def get_identity(self, key_id: str) -> Optional[IdentityKeyPair]:
        """Get a specific identity by key ID."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute('''
                SELECT key_id, signing_private_key, signing_public_key, agreement_private_key,
                       agreement_public_key, key_type, created_at, expires_at, previous_key_id
                FROM local_identity
                WHERE key_id = ?
            ''', (key_id,)).fetchone()

        if row:
            return self._row_to_identity(row)
        return None

    def get_all_identities(self) -> List[IdentityKeyPair]:
        """Get all stored identities (including rotated)."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute('''
                SELECT key_id, signing_private_key, signing_public_key, agreement_private_key,
                       agreement_public_key, key_type, created_at, expires_at, previous_key_id
                FROM local_identity
                ORDER BY created_at DESC
            ''').fetchall()

        return [self._row_to_identity(row) for row in rows]

    def _row_to_identity(self, row) -> IdentityKeyPair:
        return IdentityKeyPair(
            signing_key=Ed25519KeyPair(
                private_key=row[1],
                public_key=row[2],
            ),
            agreement_key=X25519KeyPair(
                private_key=row[3],
                public_key=row[4],
            ),
            key_id=row[0],
            key_type=IdentityType(row[5]),
            created_at=row[6],
            expires_at=row[7],
            previous_key_id=row[8],
        )

    def rotate_identity(self, expires_in_days: int = 90) -> IdentityKeyPair:
        """
        Rotate to a new long-term identity.

        The old identity is kept for verification of past messages
        and to allow contacts to verify the rotation chain.
        """
        old_identity = self.get_active_identity()
        if not old_identity:
            raise CryptoError("No active identity to rotate from")

        # Mark old identity as inactive (but keep it)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('UPDATE local_identity SET is_active = 0 WHERE key_id = ?', (old_identity.key_id,))
            conn.commit()

        # Generate new identity linked to old
        new_identity = self.generate_identity(
            key_type=IdentityType.LONG_TERM,
            expires_in_days=expires_in_days,
            previous_key_id=old_identity.key_id,
        )

        return new_identity

    def deactivate_identity(self, key_id: str) -> bool:
        """Deactivate an identity (mark as not active)."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute('UPDATE local_identity SET is_active = 0 WHERE key_id = ?', (key_id,))
            conn.commit()
            return cursor.rowcount > 0

    # --- Contact Identity Management ---

    def add_contact(
        self,
        contact_id: str,
        their_signing_public: bytes,
        their_agreement_public: bytes,
        trust_level: TrustLevel = TrustLevel.UNVERIFIED,
        notes: str = "",
    ) -> ContactIdentity:
        """Add or update a contact identity (TOFU on first add)."""
        key_id = sha256(their_signing_public)[:8].hex()
        now = time.time()

        with sqlite3.connect(self.db_path) as conn:
            # Check if contact exists
            existing = conn.execute(
                'SELECT contact_id FROM contact_identities WHERE contact_id = ?', (contact_id,)
            ).fetchone()

            if existing:
                # Update existing
                conn.execute('''
                    UPDATE contact_identities SET
                        their_signing_public = ?, their_agreement_public = ?,
                        key_id = ?, trust_level = ?, last_seen = ?, notes = ?
                    WHERE contact_id = ?
                ''', (
                    their_signing_public, their_agreement_public, key_id,
                    trust_level.value, now, notes, contact_id,
                ))
            else:
                # Insert new (TOFU)
                conn.execute('''
                    INSERT INTO contact_identities
                    (contact_id, their_signing_public, their_agreement_public, key_id,
                     trust_level, first_seen, last_seen, verified_at, pinned_at,
                     safety_number_verified, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0, ?)
                ''', (
                    contact_id, their_signing_public, their_agreement_public, key_id,
                    trust_level.value, now, now, notes,
                ))
            conn.commit()

        return self.get_contact(contact_id)

    def get_contact(self, contact_id: str) -> Optional[ContactIdentity]:
        """Get a contact identity."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute('''
                SELECT contact_id, their_signing_public, their_agreement_public, key_id,
                       trust_level, first_seen, last_seen, verified_at, pinned_at,
                       safety_number_verified, notes
                FROM contact_identities
                WHERE contact_id = ?
            ''', (contact_id,)).fetchone()

        if row:
            return ContactIdentity(
                contact_id=row[0],
                their_signing_public=row[1],
                their_agreement_public=row[2],
                key_id=row[3],
                trust_level=TrustLevel(row[4]),
                first_seen=row[5],
                last_seen=row[6],
                verified_at=row[7],
                pinned_at=row[8],
                safety_number_verified=bool(row[9]),
                notes=row[10],
            )
        return None

    def update_contact(self, contact: ContactIdentity) -> None:
        """Update a contact identity."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                UPDATE contact_identities SET
                    their_signing_public = ?, their_agreement_public = ?,
                    key_id = ?, trust_level = ?, last_seen = ?,
                    verified_at = ?, pinned_at = ?,
                    safety_number_verified = ?, notes = ?
                WHERE contact_id = ?
            ''', (
                contact.their_signing_public, contact.their_agreement_public,
                contact.key_id, contact.trust_level.value, contact.last_seen,
                contact.verified_at, contact.pinned_at,
                int(contact.safety_number_verified), contact.notes,
                contact.contact_id,
            ))
            conn.commit()

    def list_contacts(
        self,
        trust_level: Optional[TrustLevel] = None,
    ) -> List[ContactIdentity]:
        """List all contacts, optionally filtered by trust level."""
        with sqlite3.connect(self.db_path) as conn:
            if trust_level:
                rows = conn.execute('''
                    SELECT contact_id, their_signing_public, their_agreement_public, key_id,
                           trust_level, first_seen, last_seen, verified_at, pinned_at,
                           safety_number_verified, notes
                    FROM contact_identities
                    WHERE trust_level = ?
                    ORDER BY last_seen DESC
                ''', (trust_level.value,)).fetchall()
            else:
                rows = conn.execute('''
                    SELECT contact_id, their_signing_public, their_agreement_public, key_id,
                           trust_level, first_seen, last_seen, verified_at, pinned_at,
                           safety_number_verified, notes
                    FROM contact_identities
                    ORDER BY last_seen DESC
                ''').fetchall()

        return [
            ContactIdentity(
                contact_id=row[0],
                their_signing_public=row[1],
                their_agreement_public=row[2],
                key_id=row[3],
                trust_level=TrustLevel(row[4]),
                first_seen=row[5],
                last_seen=row[6],
                verified_at=row[7],
                pinned_at=row[8],
                safety_number_verified=bool(row[9]),
                notes=row[10],
            )
            for row in rows
        ]

    def remove_contact(self, contact_id: str) -> bool:
        """Remove a contact identity."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute('DELETE FROM contact_identities WHERE contact_id = ?', (contact_id,))
            conn.commit()
            return cursor.rowcount > 0

    def verify_contact_safety_number(self, contact_id: str, safety_number: str) -> bool:
        """Verify a contact's safety number and update trust level."""
        contact = self.get_contact(contact_id)
        if not contact:
            return False

        if contact.verify(safety_number):
            self.update_contact(contact)
            return True
        return False

    def detect_key_rotation(self, contact_id: str, new_signing_public: bytes, new_agreement_public: bytes) -> bool:
        """
        Detect if a contact has rotated their key.

        Returns True if key changed (potential rotation or MITM).
        """
        contact = self.get_contact(contact_id)
        if not contact:
            return False

        # Check if keys changed
        if (not constant_time_compare(contact.their_signing_public, new_signing_public) or
            not constant_time_compare(contact.their_agreement_public, new_agreement_public)):
            # Key changed - could be rotation or MITM
            # For now, mark as unverified and require re-verification
            contact.trust_level = TrustLevel.UNVERIFIED
            contact.safety_number_verified = False
            contact.their_signing_public = new_signing_public
            contact.their_agreement_public = new_agreement_public
            contact.key_id = sha256(new_signing_public)[:8].hex()
            contact.update_seen()
            self.update_contact(contact)
            return True

        return False


# --- High-level Identity Manager ---

class IdentityManager:
    """
    High-level identity management for DropNet.

    Handles:
    - Local identity generation and rotation
    - Contact identity storage and verification
    - Noise IK handshake integration
    - Safety number display and verification
    """

    def __init__(self, store: IdentityStore, config: Optional[Dict[str, Any]] = None):
        self.store = store
        self.config = config or {}
        self.rotation_interval_days = self.config.get('rotation_interval_days', 90)
        self.require_verification = self.config.get('require_verification', True)

    def initialize(self) -> IdentityKeyPair:
        """Initialize or get existing local identity."""
        identity = self.store.get_active_identity()
        if not identity:
            identity = self.store.generate_identity(
                key_type=IdentityType.LONG_TERM,
                expires_in_days=self.rotation_interval_days,
            )
        elif identity.is_expired:
            # Auto-rotate expired identity
            identity = self.rotate_identity()
        return identity

    def get_identity(self) -> Optional[IdentityKeyPair]:
        """Get current active identity."""
        return self.store.get_active_identity()

    def rotate_identity(self) -> IdentityKeyPair:
        """Rotate to a new identity."""
        return self.store.rotate_identity(expires_in_days=self.rotation_interval_days)

    def get_my_safety_number(self) -> Optional[str]:
        """Get our safety number for display."""
        identity = self.get_identity()
        if identity:
            return identity.safety_number
        return None

    def add_contact(
        self,
        contact_id: str,
        their_signing_public: bytes,
        their_agreement_public: bytes,
        notes: str = "",
    ) -> ContactIdentity:
        """Add a contact (TOFU)."""
        return self.store.add_contact(
            contact_id=contact_id,
            their_signing_public=their_signing_public,
            their_agreement_public=their_agreement_public,
            trust_level=TrustLevel.UNVERIFIED,
            notes=notes,
        )

    def get_contact(self, contact_id: str) -> Optional[ContactIdentity]:
        """Get a contact."""
        return self.store.get_contact(contact_id)

    def verify_contact(self, contact_id: str, safety_number: str) -> bool:
        """Verify a contact's safety number."""
        return self.store.verify_contact_safety_number(contact_id, safety_number)

    def list_contacts(self, trust_level: Optional[TrustLevel] = None) -> List[ContactIdentity]:
        """List contacts."""
        return self.store.list_contacts(trust_level)

    def remove_contact(self, contact_id: str) -> bool:
        """Remove a contact."""
        return self.store.remove_contact(contact_id)

    def perform_handshake_initiator(
        self,
        contact_id: str,
        send_message: callable,
        recv_message: callable,
        prologue: bytes = b"",
    ):
        """Perform Noise IK handshake as initiator with a contact."""
        my_identity = self.get_identity()
        if not my_identity:
            raise CryptoError("No local identity")

        contact = self.get_contact(contact_id)
        if not contact:
            raise CryptoError(f"Contact {contact_id} not found")

        # Use contact's agreement key as their static public key for IK
        peer_static = contact.their_agreement_public

        result = perform_ik_handshake_initiator(
            our_static=my_identity.agreement_key,
            peer_static_public=peer_static,
            prologue=prologue,
            send_message=send_message,
            recv_message=recv_message,
        )

        # Verify the peer's static key matches what we have stored
        if not constant_time_compare(result.peer_static_public, peer_static):
            raise CryptoError("Peer static key mismatch - possible MITM")

        return result

    def perform_handshake_responder(
        self,
        send_message: callable,
        recv_message: callable,
        prologue: bytes = b"",
    ):
        """Perform Noise IK handshake as responder."""
        my_identity = self.get_identity()
        if not my_identity:
            raise CryptoError("No local identity")

        result = perform_ik_handshake_responder(
            our_static=my_identity.agreement_key,
            prologue=prologue,
            send_message=send_message,
            recv_message=recv_message,
        )

        # Store the peer's static key as a new contact (TOFU)
        # The contact_id would need to be determined from context
        # This is a simplified version - real implementation needs contact resolution

        return result


# --- Key Rotation Verification ---

def verify_rotation_chain(
    store: IdentityStore,
    old_key_id: str,
    new_signing_public: bytes,
    new_agreement_public: bytes,
    signature: bytes,
) -> bool:
    """
    Verify a key rotation by checking the signature from the old key.

    The new identity should be signed by the old identity's signing key.
    """
    old_identity = store.get_identity(old_key_id)
    if not old_identity:
        return False

    # The message being signed is the new public keys
    message = new_signing_public + new_agreement_public
    return old_identity.verify_signature(message, signature)


def create_rotation_proof(
    old_identity: IdentityKeyPair,
    new_signing_public: bytes,
    new_agreement_public: bytes,
) -> bytes:
    """Create a rotation proof (signature from old key over new keys)."""
    message = new_signing_public + new_agreement_public
    return old_identity.sign(message)
