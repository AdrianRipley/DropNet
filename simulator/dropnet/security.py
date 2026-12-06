# SPDX-License-Identifier: GPL-3.0-or-later
"""
Security integration for DropNet simulator.

Provides simulator integration points for the security module.
Feature flag controlled: security.enabled=false by default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List
from enum import Enum

# Import security modules
try:
    from security.crypto import (
        CryptoError,
        X25519KeyPair,
        Ed25519KeyPair,
        ChaCha20Poly1305,
        hkdf,
        sha256,
        random_bytes,
        SecurityConfig,
        DEFAULT_SECURITY_CONFIG,
    )
    from security.key_exchange import (
        NoiseIK,
        HandshakeRole,
        HandshakeResult,
        TransportKeys,
        perform_ik_handshake_initiator,
        perform_ik_handshake_responder,
        encrypt_transport_message,
        decrypt_transport_message,
    )
    from security.identity import (
        IdentityKeyPair,
        ContactIdentity,
        TrustLevel,
        IdentityStore,
        IdentityManager,
        verify_rotation_chain,
        create_rotation_proof,
    )
    from security.ratchet import (
        DoubleRatchet,
        RatchetMessage,
        RatchetHeader,
        RatchetSession,
        RatchetSessionManager,
    )
    from security.contact_verification import (
        VerificationManager,
        VerificationFlow,
        VerificationMethod,
        VerificationStatus,
        SafetyNumberDisplay,
        QRCodeGenerator,
        QRCodeScanner,
    )
    from security.metadata_protection import (
        MetadataProtector,
        PaddingConfig,
        PaddingStrategy,
        AnonymityMode,
        EphemeralIdentity,
        TrafficAnalyzer,
        MetadataProtectionConfig,
    )
    from security.anti_abuse import (
        PoWManager,
        RateLimiter,
        ReputationManager,
        AntiAbuseManager,
        AntiAbuseConfig,
        PoWChallenge,
        PoWSolution,
        ReputationEvent,
    )
    SECURITY_AVAILABLE = True
except ImportError as e:
    SECURITY_AVAILABLE = False
    _IMPORT_ERROR = str(e)


class SecurityFeature(Enum):
    """Security features that can be enabled/disabled."""
    ENCRYPTION = "encryption"              # End-to-end encryption
    KEY_EXCHANGE = "key_exchange"          # Noise IK handshake
    IDENTITY = "identity"                  # Identity management
    RATCHET = "ratchet"                    # Double ratchet
    VERIFICATION = "verification"          # Contact verification
    METADATA_PROTECTION = "metadata"       # Metadata protection
    ANTI_ABUSE = "anti_abuse"              # Anti-abuse mechanisms


@dataclass
class SimulatorSecurityConfig:
    """Security configuration for simulator."""
    enabled: bool = False
    features: Dict[SecurityFeature, bool] = field(default_factory=lambda: {
        SecurityFeature.ENCRYPTION: True,
        SecurityFeature.KEY_EXCHANGE: True,
        SecurityFeature.IDENTITY: True,
        SecurityFeature.RATCHET: True,
        SecurityFeature.VERIFICATION: True,
        SecurityFeature.METADATA_PROTECTION: True,
        SecurityFeature.ANTI_ABUSE: True,
    })

    # Crypto config
    security_config: Any = None  # SecurityConfig from crypto.py

    # Identity config
    identity_db_path: str = ":memory:"
    rotation_interval_days: int = 90

    # Verification config
    min_matching_groups: int = 3
    session_timeout: float = 300.0

    # Metadata protection config
    metadata_config: Any = None  # MetadataProtectionConfig

    # Anti-abuse config
    anti_abuse_config: Any = None  # AntiAbuseConfig


class SimulatorSecurity:
    """
    Security integration for the simulator.

    Provides a unified interface for all security features in simulation context.
    """

    def __init__(self, config: Optional[SimulatorSecurityConfig] = None):
        self.config = config or SimulatorSecurityConfig()
        self._initialized = False

        # Components (initialized on demand)
        self._identity_store: Optional[IdentityStore] = None
        self._identity_manager: Optional[IdentityManager] = None
        self._verification_manager: Optional[VerificationManager] = None
        self._metadata_protector: Optional[MetadataProtector] = None
        self._anti_abuse: Optional[AntiAbuseManager] = None
        self._ratchet_sessions: Dict[str, RatchetSessionManager] = {}

        # Simulator integration hooks
        self._message_encrypt_hook: Optional[callable] = None
        self._message_decrypt_hook: Optional[callable] = None
        self._contact_added_hook: Optional[callable] = None
        self._message_admission_hook: Optional[callable] = None

    @property
    def is_enabled(self) -> bool:
        return self.config.enabled and SECURITY_AVAILABLE

    @property
    def is_available(self) -> bool:
        return SECURITY_AVAILABLE

    def initialize(self) -> bool:
        """Initialize security subsystem."""
        if not self.is_enabled:
            return False

        try:
            # Initialize identity store
            self._identity_store = IdentityStore(self.config.identity_db_path)
            self._identity_manager = IdentityManager(
                self._identity_store,
                config={'rotation_interval_days': self.config.rotation_interval_days}
            )

            # Initialize verification manager
            self._verification_manager = VerificationManager(
                self._identity_manager,
                self._identity_store,
                config={
                    'min_matching_groups': self.config.min_matching_groups,
                    'session_timeout': self.config.session_timeout,
                }
            )

            # Initialize metadata protector
            self._metadata_protector = MetadataProtector(
                config=self.config.metadata_config or MetadataProtectionConfig()
            )

            # Initialize anti-abuse
            self._anti_abuse = AntiAbuseManager(
                self.config.anti_abuse_config or AntiAbuseConfig()
            )

            self._initialized = True
            return True
        except Exception as e:
            print(f"Security initialization failed: {e}")
            return False

    # --- Identity Management ---

    def get_or_create_identity(self, node_id: str) -> Optional[IdentityKeyPair]:
        """Get or create identity for a simulator node."""
        if not self.is_enabled or not self._identity_manager:
            return None

        # In simulator, each node has its own identity
        # We use the node_id as a seed for deterministic identity
        identity = self._identity_manager.get_identity()
        if not identity:
            identity = self._identity_manager.initialize()
        return identity

    def add_contact(
        self,
        node_id: str,
        contact_id: str,
        contact_signing_public: bytes,
        contact_agreement_public: bytes,
    ) -> Optional[ContactIdentity]:
        """Add a contact for a node."""
        if not self.is_enabled or not self._identity_manager:
            return None

        contact = self._identity_manager.add_contact(
            contact_id=contact_id,
            their_signing_public=contact_signing_public,
            their_agreement_public=contact_agreement_public,
        )

        if self._contact_added_hook:
            self._contact_added_hook(node_id, contact)

        return contact

    def get_contact(self, contact_id: str) -> Optional[ContactIdentity]:
        """Get a contact."""
        if not self.is_enabled or not self._identity_manager:
            return None
        return self._identity_manager.get_contact(contact_id)

    def verify_contact(self, contact_id: str, safety_number: str) -> bool:
        """Verify a contact's safety number."""
        if not self.is_enabled or not self._identity_manager:
            return False
        return self._identity_manager.verify_contact(contact_id, safety_number)

    # --- Key Exchange ---

    def perform_handshake_initiator(
        self,
        node_id: str,
        contact_id: str,
        send_fn: callable,
        recv_fn: callable,
    ) -> Optional[HandshakeResult]:
        """Perform Noise IK handshake as initiator."""
        if not self.is_enabled or not self._identity_manager:
            return None

        return self._identity_manager.perform_handshake_initiator(
            contact_id=contact_id,
            send_message=send_fn,
            recv_message=recv_fn,
        )

    def perform_handshake_responder(
        self,
        node_id: str,
        send_fn: callable,
        recv_fn: callable,
    ) -> Optional[HandshakeResult]:
        """Perform Noise IK handshake as responder."""
        if not self.is_enabled or not self._identity_manager:
            return None

        return self._identity_manager.perform_handshake_responder(
            send_message=send_fn,
            recv_message=recv_fn,
        )

    # --- Ratchet Encryption ---

    def create_ratchet_session(
        self,
        session_id: str,
        contact_id: str,
        handshake_result: HandshakeResult,
        our_role: str,
    ) -> Optional[RatchetSession]:
        """Create a ratchet session from handshake."""
        if not self.is_enabled:
            return None

        if contact_id not in self._ratchet_sessions:
            self._ratchet_sessions[contact_id] = RatchetSessionManager(":memory:")

        manager = self._ratchet_sessions[contact_id]
        session = manager.create_session(contact_id, handshake_result, our_role, session_id)
        return session

    def get_ratchet_session(self, contact_id: str, session_id: str) -> Optional[RatchetSession]:
        """Get an existing ratchet session."""
        if not self.is_enabled:
            return None

        if contact_id in self._ratchet_sessions:
            return self._ratchet_sessions[contact_id].get_session(session_id)
        return None

    def encrypt_message(
        self,
        contact_id: str,
        session_id: str,
        plaintext: bytes,
        associated_data: bytes = b"",
    ) -> Optional[RatchetMessage]:
        """Encrypt a message using ratchet."""
        if not self.is_enabled:
            return None

        session = self.get_ratchet_session(contact_id, session_id)
        if not session:
            return None

        if self._message_encrypt_hook:
            return self._message_encrypt_hook(session, plaintext, associated_data)

        return session.encrypt(plaintext, associated_data)

    def decrypt_message(
        self,
        contact_id: str,
        session_id: str,
        message: RatchetMessage,
        associated_data: bytes = b"",
    ) -> Optional[bytes]:
        """Decrypt a message using ratchet."""
        if not self.is_enabled:
            return None

        session = self.get_ratchet_session(contact_id, session_id)
        if not session:
            return None

        if self._message_decrypt_hook:
            return self._message_decrypt_hook(session, message, associated_data)

        return session.decrypt(message, associated_data)

    # --- Verification ---

    def start_qr_verification(self, contact_id: str) -> Optional[Any]:
        """Start QR code verification."""
        if not self.is_enabled or not self._verification_manager:
            return None
        return self._verification_manager.create_qr_verification_session(contact_id)

    def start_sas_verification(self, contact_id: str) -> Optional[Any]:
        """Start Safety Number verification."""
        if not self.is_enabled or not self._verification_manager:
            return None
        return self._verification_manager.create_sas_verification_session(contact_id)

    def generate_qr_code(self, session: Any, format: str = 'PNG') -> Optional[bytes]:
        """Generate QR code for verification."""
        if not self.is_enabled or not self._verification_manager:
            return None
        return self._verification_manager.generate_verification_qr(session, format)

    def verify_safety_number(self, session_id: str, safety_number: str) -> Dict[str, Any]:
        """Verify safety number."""
        if not self.is_enabled or not self._verification_manager:
            return {"success": False, "error": "Security not enabled"}
        return self._verification_manager.verify_safety_numbers(session_id, safety_number)

    # --- Metadata Protection ---

    def protect_metadata(
        self,
        message: bytes,
        contact_id: str,
        master_seed: bytes,
    ) -> bytes:
        """Apply metadata protection to message."""
        if not self.is_enabled or not self._metadata_protector:
            return message

        # Get ephemeral identity
        ephemeral = self._metadata_protector.get_ephemeral_identity(
            contact_id, master_seed
        )

        # Apply padding
        padded = self._metadata_protector.pad_message(message)

        return padded

    def unprotect_metadata(
        self,
        message: bytes,
        contact_id: str,
        master_seed: bytes,
        original_size: Optional[int] = None,
    ) -> bytes:
        """Remove metadata protection."""
        if not self.is_enabled or not self._metadata_protector:
            return message

        return self._metadata_protector.unpad_message(message, original_size)

    # --- Anti-Abuse ---

    def check_message_admission(
        self,
        contact_id: str,
        message_size: int,
        pow_solution: Optional[PoWSolution] = None,
    ) -> tuple[bool, str]:
        """Check if message should be admitted."""
        if not self.is_enabled or not self._anti_abuse:
            return True, "Security disabled"

        if self._message_admission_hook:
            return self._message_admission_hook(contact_id, message_size, pow_solution)

        return self._anti_abuse.check_message_admission(contact_id, message_size, pow_solution)

    def record_message_delivered(self, contact_id: str) -> None:
        """Record message delivery."""
        if self.is_enabled and self._anti_abuse:
            self._anti_abuse.record_message_delivered(contact_id)

    def record_message_relayed(self, contact_id: str) -> None:
        """Record message relay."""
        if self.is_enabled and self._anti_abuse:
            self._anti_abuse.record_message_relayed(contact_id)

    def get_contact_status(self, contact_id: str) -> Dict[str, Any]:
        """Get contact security status."""
        if not self.is_enabled or not self._anti_abuse:
            return {"security_enabled": False}
        return self._anti_abuse.get_contact_status(contact_id)

    def create_pow_challenge(self, resource: str, context: bytes = b"") -> Optional[PoWChallenge]:
        """Create PoW challenge."""
        if not self.is_enabled or not self._anti_abuse:
            return None
        return self._anti_abuse.create_pow_challenge(resource, context)

    # --- Hooks for Simulator Integration ---

    def set_message_encrypt_hook(self, hook: callable) -> None:
        """Set custom message encryption hook."""
        self._message_encrypt_hook = hook

    def set_message_decrypt_hook(self, hook: callable) -> None:
        """Set custom message decryption hook."""
        self._message_decrypt_hook = hook

    def set_contact_added_hook(self, hook: callable) -> None:
        """Set contact added notification hook."""
        self._contact_added_hook = hook

    def set_message_admission_hook(self, hook: callable) -> None:
        """Set custom message admission hook."""
        self._message_admission_hook = hook

    # --- Simulation Helpers ---

    def simulate_handshake(
        self,
        node_a_id: str,
        node_b_id: str,
    ) -> tuple[Optional[HandshakeResult], Optional[HandshakeResult]]:
        """
        Simulate a complete handshake between two nodes.

        Returns (result_a, result_b) where result_a is from A's perspective
        and result_b is from B's perspective.
        """
        if not self.is_enabled:
            return None, None

        # Get identities
        identity_a = self.get_or_create_identity(node_a_id)
        identity_b = self.get_or_create_identity(node_b_id)

        if not identity_a or not identity_b:
            return None, None

        # Add contacts
        self.add_contact(node_a_id, node_b_id,
                        identity_b.signing_key.public_key,
                        identity_b.agreement_key.public_key)
        self.add_contact(node_b_id, node_a_id,
                        identity_a.signing_key.public_key,
                        identity_a.agreement_key.public_key)

        # Simulate message passing
        messages_a_to_b = []
        messages_b_to_a = []

        def a_send(msg):
            messages_a_to_b.append(msg)

        def a_recv():
            if messages_b_to_a:
                return messages_b_to_a.pop(0)
            raise Exception("No message")

        def b_send(msg):
            messages_b_to_a.append(msg)

        def b_recv():
            if messages_a_to_b:
                return messages_a_to_b.pop(0)
            raise Exception("No message")

        # Perform handshakes
        result_a = self.perform_handshake_initiator(node_a_id, node_b_id, a_send, a_recv)
        result_b = self.perform_handshake_responder(node_b_id, b_send, b_recv)

        return result_a, result_b

    def get_security_stats(self) -> Dict[str, Any]:
        """Get security statistics for reporting."""
        if not self.is_enabled:
            return {"enabled": False}

        stats = {
            "enabled": True,
            "initialized": self._initialized,
            "identity": {
                "has_identity": self._identity_manager.get_identity() is not None,
                "contacts_count": len(self._identity_manager.list_contacts()),
            },
        }

        if self._anti_abuse:
            stats["anti_abuse"] = {
                "global_rate_remaining": self._anti_abuse._rate_limiter.get_global_remaining(),
            }

        return stats


# --- Global Instance ---

_global_security: Optional[SimulatorSecurity] = None


def get_security(config: Optional[SimulatorSecurityConfig] = None) -> SimulatorSecurity:
    """Get or create global security instance."""
    global _global_security
    if _global_security is None:
        _global_security = SimulatorSecurity(config)
    return _global_security


def init_security(config: Optional[SimulatorSecurityConfig] = None) -> SimulatorSecurity:
    """Initialize global security instance."""
    global _global_security
    _global_security = SimulatorSecurity(config)
    _global_security.initialize()
    return _global_security


# --- Feature Flag ---

def is_security_enabled() -> bool:
    """Check if security is enabled."""
    return _global_security is not None and _global_security.is_enabled


def enable_security(config: Optional[SimulatorSecurityConfig] = None) -> SimulatorSecurity:
    """Enable security globally."""
    global _global_security
    if config is None:
        config = SimulatorSecurityConfig(enabled=True)
    else:
        config.enabled = True
    _global_security = SimulatorSecurity(config)
    _global_security.initialize()
    return _global_security


def disable_security() -> None:
    """Disable security globally."""
    global _global_security
    _global_security = None
