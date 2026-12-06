# SPDX-License-Identifier: GPL-3.0-or-later
"""
Contact verification for DropNet security foundations.

Provides:
- Safety Number display (Signal-style)
- QR code generation and scanning for identity verification
- Trust-on-first-use (TOFU) with key pinning
- Verification flow management
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, asdict
from enum import Enum
from io import BytesIO
from typing import Optional, List, Dict, Any, Callable
from pathlib import Path

try:
    import qrcode
    from qrcode.image.svg import SvgImage
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

from .crypto import (
    Ed25519KeyPair,
    X25519KeyPair,
    sha256,
    format_safety_number,
    verify_safety_number,
    fingerprint_public_key,
    random_bytes,
    constant_time_compare,
)
from .identity import (
    IdentityKeyPair,
    ContactIdentity,
    TrustLevel,
    IdentityStore,
    IdentityManager,
)


class VerificationMethod(Enum):
    """Method used for verification."""
    QR_CODE = "qr_code"
    NFC = "nfc"
    SAS_DISPLAY = "sas_display"      # Safety number displayed on both devices
    SAS_VOICE = "sas_voice"          # Voice call to compare
    MANUAL_ENTRY = "manual_entry"    # Manual safety number entry


class VerificationStatus(Enum):
    """Status of a verification session."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFIED = "verified"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class VerificationData:
    """Data encoded in verification QR code / NFC tag."""
    # Protocol version
    version: int = 1

    # Our identity
    our_signing_public: bytes = b""
    our_agreement_public: bytes = b""
    our_key_id: str = ""

    # Contact info (for NFC tag we're writing)
    contact_signing_public: bytes = b""
    contact_agreement_public: bytes = b""
    contact_key_id: str = ""

    # Verification session
    session_id: str = ""
    timestamp: float = 0.0
    expires_at: float = 0.0

    # Safety number (for display)
    safety_number: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "version": self.version,
            "our_signing_public": base64.b64encode(self.our_signing_public).decode(),
            "our_agreement_public": base64.b64encode(self.our_agreement_public).decode(),
            "our_key_id": self.our_key_id,
            "contact_signing_public": base64.b64encode(self.contact_signing_public).decode(),
            "contact_agreement_public": base64.b64encode(self.contact_agreement_public).decode(),
            "contact_key_id": self.contact_key_id,
            "session_id": self.session_id,
            "timestamp": self.timestamp,
            "expires_at": self.expires_at,
            "safety_number": self.safety_number,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> VerificationData:
        """Create from dictionary."""
        return cls(
            version=data.get("version", 1),
            our_signing_public=base64.b64decode(data["our_signing_public"]),
            our_agreement_public=base64.b64decode(data["our_agreement_public"]),
            our_key_id=data["our_key_id"],
            contact_signing_public=base64.b64decode(data["contact_signing_public"]),
            contact_agreement_public=base64.b64decode(data["contact_agreement_public"]),
            contact_key_id=data["contact_key_id"],
            session_id=data["session_id"],
            timestamp=data["timestamp"],
            expires_at=data["expires_at"],
            safety_number=data["safety_number"],
        )

    def to_json(self) -> str:
        """Serialize to JSON."""
        return json.dumps(self.to_dict(), separators=(',', ':'))

    @classmethod
    def from_json(cls, json_str: str) -> VerificationData:
        """Deserialize from JSON."""
        return cls.from_dict(json.loads(json_str))

    def to_qr_data(self) -> str:
        """Encode as QR code data (compact binary format)."""
        # Use base64url for compact encoding
        return "DNv1:" + base64.urlsafe_b64encode(self.to_json().encode()).decode().rstrip('=')

    @classmethod
    def from_qr_data(cls, qr_data: str) -> VerificationData:
        """Decode from QR code data."""
        if not qr_data.startswith("DNv1:"):
            raise ValueError("Invalid QR code format")
        b64_data = qr_data[5:] + '=' * (-len(qr_data[5:]) % 4)
        json_str = base64.urlsafe_b64decode(b64_data).decode()
        return cls.from_json(json_str)


@dataclass
class VerificationSession:
    """Active verification session."""
    session_id: str
    contact_id: str
    method: VerificationMethod
    status: VerificationStatus = VerificationStatus.PENDING
    created_at: float = 0.0
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    expires_at: float = 0.0

    # Verification data
    our_verification_data: Optional[VerificationData] = None
    their_verification_data: Optional[VerificationData] = None

    # Safety numbers
    our_safety_number: str = ""
    their_safety_number: str = ""
    matched_digits: int = 0

    # Callbacks
    on_status_change: Optional[Callable[[VerificationStatus], None]] = None
    on_progress: Optional[Callable[[int, int], None]] = None  # matched, total

    def __post_init__(self):
        if self.created_at == 0.0:
            self.created_at = time.time()
        if self.expires_at == 0.0:
            self.expires_at = self.created_at + 300  # 5 minutes default

    def update_status(self, status: VerificationStatus) -> None:
        """Update session status."""
        self.status = status
        if status == VerificationStatus.IN_PROGRESS and self.started_at is None:
            self.started_at = time.time()
        elif status in (VerificationStatus.VERIFIED, VerificationStatus.FAILED, VerificationStatus.CANCELLED):
            self.completed_at = time.time()
        if self.on_status_change:
            self.on_status_change(status)

    def is_expired(self) -> bool:
        return time.time() > self.expires_at

    def check_safety_number_match(self) -> bool:
        """Check if safety numbers match."""
        if not self.our_safety_number or not self.their_safety_number:
            return False

        # Normalize: remove spaces and dashes
        ours = self.our_safety_number.replace(" ", "").replace("-", "")
        theirs = self.their_safety_number.replace(" ", "").replace("-", "")

        if len(ours) != len(theirs):
            return False

        # Count matching digit groups (5-digit groups)
        our_groups = [ours[i:i+5] for i in range(0, len(ours), 5)]
        their_groups = [theirs[i:i+5] for i in range(0, len(theirs), 5)]

        matched = sum(1 for a, b in zip(our_groups, their_groups) if a == b)
        self.matched_digits = matched

        if self.on_progress:
            self.on_progress(matched, len(our_groups))

        return matched == len(our_groups)


class QRCodeGenerator:
    """Generates QR codes for contact verification."""

    def __init__(
        self,
        box_size: int = 10,
        border: int = 4,
        error_correction: str = 'M',  # L, M, Q, H
    ):
        if not QRCODE_AVAILABLE:
            raise RuntimeError("qrcode library not available. Install with: pip install qrcode[pil]")
        self.box_size = box_size
        self.border = border
        self.error_correction = getattr(qrcode.constants, f'ERROR_CORRECT_{error_correction}')

    def generate_qr_code(
        self,
        verification_data: VerificationData,
        format: str = 'PNG',
    ) -> bytes:
        """
        Generate QR code image.

        Args:
            verification_data: Data to encode
            format: 'PNG', 'SVG', or 'ASCII'

        Returns:
            Image bytes
        """
        qr_data = verification_data.to_qr_data()

        qr = qrcode.QRCode(
            version=None,  # Auto-detect
            error_correction=self.error_correction,
            box_size=self.box_size,
            border=self.border,
        )
        qr.add_data(qr_data)
        qr.make(fit=True)

        if format.upper() == 'SVG':
            img = qr.make_image(image_factory=SvgImage)
            buffer = BytesIO()
            img.save(buffer)
            return buffer.getvalue()
        elif format.upper() == 'ASCII':
            # Return ASCII representation
            buffer = BytesIO()
            qr.print_ascii(out=buffer)
            return buffer.getvalue()
        else:  # PNG
            img = qr.make_image(fill_color="black", back_color="white")
            buffer = BytesIO()
            img.save(buffer, format='PNG')
            return buffer.getvalue()

    def generate_qr_code_file(
        self,
        verification_data: VerificationData,
        path: str | Path,
        format: str = 'PNG',
    ) -> None:
        """Generate QR code and save to file."""
        data = self.generate_qr_code(verification_data, format)
        Path(path).write_bytes(data)


class QRCodeScanner:
    """Scans QR codes for contact verification."""

    def __init__(self):
        if not PIL_AVAILABLE:
            raise RuntimeError("PIL/Pillow not available. Install with: pip install pillow")

    def scan_image(self, image_path: str | Path) -> Optional[VerificationData]:
        """
        Scan QR code from image file.

        Returns VerificationData or None if no valid QR code found.
        """
        try:
            from pyzbar import pyzbar
            img = Image.open(image_path)
            decoded = pyzbar.decode(img)
            for d in decoded:
                data = d.data.decode('utf-8')
                if data.startswith("DNv1:"):
                    return VerificationData.from_qr_data(data)
        except ImportError:
            # pyzbar not available
            pass
        except Exception:
            pass
        return None

    def scan_image_bytes(self, image_bytes: bytes) -> Optional[VerificationData]:
        """Scan QR code from image bytes."""
        try:
            from pyzbar import pyzbar
            img = Image.open(BytesIO(image_bytes))
            decoded = pyzbar.decode(img)
            for d in decoded:
                data = d.data.decode('utf-8')
                if data.startswith("DNv1:"):
                    return VerificationData.from_qr_data(data)
        except ImportError:
            pass
        except Exception:
            pass
        return None


class NFCVerification:
    """
    NFC-based verification (stub for Android integration).

    On Android, this would use the NFC APIs to read/write verification data.
    """

    @staticmethod
    def is_available() -> bool:
        """Check if NFC is available on this platform."""
        # On Android, check NfcAdapter
        # On desktop, return False
        return False

    @staticmethod
    def write_verification_tag(
        verification_data: VerificationData,
        callback: Optional[Callable[[bool], None]] = None,
    ) -> bool:
        """
        Write verification data to NFC tag.

        In a real implementation, this would:
        1. Enable NFC foreground dispatch
        2. Wait for tag to be tapped
        3. Write NDEF record with verification data
        """
        # Stub implementation
        if callback:
            callback(False)
        return False

    @staticmethod
    def read_verification_tag(
        callback: Optional[Callable[[Optional[VerificationData]], None]] = None,
    ) -> Optional[VerificationData]:
        """
        Read verification data from NFC tag.

        In a real implementation, this would:
        1. Enable NFC foreground dispatch
        2. Wait for tag to be tapped
        3. Read NDEF record and parse verification data
        """
        # Stub implementation
        if callback:
            callback(None)
        return None


class SafetyNumberDisplay:
    """Displays safety numbers for manual verification."""

    GROUP_SIZE = 5
    NUM_GROUPS = 5  # 25 digits total

    @classmethod
    def format(cls, safety_number: str) -> str:
        """Format safety number for display (groups of 5)."""
        # Remove existing formatting
        clean = safety_number.replace(" ", "").replace("-", "")
        # Ensure 25 digits
        clean = clean[-25:].zfill(25)
        # Group by 5
        return " ".join(clean[i:i+5] for i in range(0, 25, 5))

    @classmethod
    def format_vertical(cls, safety_number: str) -> str:
        """Format safety number vertically (one group per line)."""
        formatted = cls.format(safety_number)
        return "\n".join(formatted.split(" "))

    @classmethod
    def format_with_checkmarks(
        cls,
        our_number: str,
        their_number: str,
    ) -> List[Dict[str, Any]]:
        """
        Format both numbers with checkmarks for matching groups.

        Returns list of dicts: {group, ours, theirs, match}
        """
        ours = cls.format(our_number).split(" ")
        theirs = cls.format(their_number).split(" ")

        result = []
        for i, (o, t) in enumerate(zip(ours, theirs)):
            result.append({
                "group": i + 1,
                "ours": o,
                "theirs": t,
                "match": o == t,
            })
        return result

    @classmethod
    def compare_groups(
        cls,
        our_number: str,
        their_number: str,
        min_matching_groups: int = 3,
    ) -> Dict[str, Any]:
        """
        Compare safety numbers and return detailed result.

        Args:
            our_number: Our safety number
            their_number: Their safety number
            min_matching_groups: Minimum groups that must match

        Returns:
            Dict with match info
        """
        ours = cls.format(our_number).split(" ")
        theirs = cls.format(their_number).split(" ")

        matches = [o == t for o, t in zip(ours, theirs)]
        matched_count = sum(matches)

        return {
            "full_match": matched_count == len(ours),
            "matched_groups": matched_count,
            "total_groups": len(ours),
            "group_details": [
                {"group": i+1, "ours": o, "theirs": t, "match": m}
                for i, (o, t, m) in enumerate(zip(ours, theirs, matches))
            ],
            "verified": matched_count >= min_matching_groups,
            "min_required": min_matching_groups,
        }


class VerificationManager:
    """
    Manages contact verification flows.

    Handles:
    - QR code generation/display
    - QR code scanning
    - Safety number comparison
    - Verification session state
    - Trust level updates
    """

    def __init__(
        self,
        identity_manager: IdentityManager,
        store: IdentityStore,
        config: Optional[Dict[str, Any]] = None,
    ):
        self.identity_manager = identity_manager
        self.store = store
        self.config = config or {}
        self.min_matching_groups = self.config.get('min_matching_groups', 3)
        self.session_timeout = self.config.get('session_timeout', 300)  # 5 minutes

        self._active_sessions: Dict[str, VerificationSession] = {}
        self._qr_generator: Optional[QRCodeGenerator] = None
        self._qr_scanner: Optional[QRCodeScanner] = None

    def _get_qr_generator(self) -> QRCodeGenerator:
        if self._qr_generator is None:
            self._qr_generator = QRCodeGenerator()
        return self._qr_generator

    def _get_qr_scanner(self) -> QRCodeScanner:
        if self._qr_scanner is None:
            self._qr_scanner = QRCodeScanner()
        return self._qr_scanner

    # --- QR Code Verification ---

    def create_qr_verification_session(
        self,
        contact_id: str,
    ) -> VerificationSession:
        """Create a verification session using QR codes."""
        my_identity = self.identity_manager.get_identity()
        contact = self.identity_manager.get_contact(contact_id)

        if not my_identity or not contact:
            raise ValueError("Identity or contact not found")

        # Create verification data
        session_id = f"ver_{contact_id}_{int(time.time())}"
        now = time.time()

        our_safety_number = my_identity.safety_number
        their_safety_number = contact.safety_number

        verification_data = VerificationData(
            our_signing_public=my_identity.signing_key.public_key,
            our_agreement_public=my_identity.agreement_key.public_key,
            our_key_id=my_identity.key_id,
            contact_signing_public=contact.their_signing_public,
            contact_agreement_public=contact.their_agreement_public,
            contact_key_id=contact.key_id,
            session_id=session_id,
            timestamp=now,
            expires_at=now + self.session_timeout,
            safety_number=our_safety_number,
        )

        session = VerificationSession(
            session_id=session_id,
            contact_id=contact_id,
            method=VerificationMethod.QR_CODE,
            status=VerificationStatus.PENDING,
            created_at=now,
            expires_at=now + self.session_timeout,
            our_verification_data=verification_data,
            our_safety_number=our_safety_number,
            their_safety_number=their_safety_number,
        )

        self._active_sessions[session_id] = session
        return session

    def generate_verification_qr(
        self,
        session: VerificationSession,
        format: str = 'PNG',
    ) -> bytes:
        """Generate QR code for verification session."""
        if not session.our_verification_data:
            raise ValueError("Session has no verification data")
        return self._get_qr_generator().generate_qr_code(session.our_verification_data, format)

    def scan_verification_qr(
        self,
        image_path: str | Path,
    ) -> Optional[VerificationData]:
        """Scan verification QR code from image."""
        return self._get_qr_scanner().scan_image(image_path)

    def process_scanned_qr(
        self,
        session_id: str,
        scanned_data: VerificationData,
    ) -> bool:
        """Process a scanned QR code and update session."""
        session = self._active_sessions.get(session_id)
        if not session:
            return False

        if scanned_data.session_id != session_id:
            # Different session - could be peer's QR code
            session.their_verification_data = scanned_data
            session.their_safety_number = scanned_data.safety_number
            session.update_status(VerificationStatus.IN_PROGRESS)
            return True

        return False

    # --- Safety Number Verification ---

    def create_sas_verification_session(
        self,
        contact_id: str,
    ) -> VerificationSession:
        """Create a verification session using Safety Number display."""
        my_identity = self.identity_manager.get_identity()
        contact = self.identity_manager.get_contact(contact_id)

        if not my_identity or not contact:
            raise ValueError("Identity or contact not found")

        session_id = f"sas_{contact_id}_{int(time.time())}"
        now = time.time()

        session = VerificationSession(
            session_id=session_id,
            contact_id=contact_id,
            method=VerificationMethod.SAS_DISPLAY,
            status=VerificationStatus.IN_PROGRESS,
            created_at=now,
            started_at=now,
            expires_at=now + self.session_timeout,
            our_safety_number=my_identity.safety_number,
            their_safety_number=contact.safety_number,
            on_progress=self._on_sas_progress,
        )

        self._active_sessions[session_id] = session
        return session

    def _on_sas_progress(self, matched: int, total: int) -> None:
        """Callback for SAS comparison progress."""
        # Could update UI with progress
        pass

    def verify_safety_numbers(
        self,
        session_id: str,
        their_safety_number: str,
    ) -> Dict[str, Any]:
        """
        Verify safety numbers match.

        Args:
            session_id: Verification session ID
            their_safety_number: Safety number from peer (read aloud or typed)

        Returns:
            Dict with verification result
        """
        session = self._active_sessions.get(session_id)
        if not session:
            return {"success": False, "error": "Session not found"}

        session.their_safety_number = their_safety_number
        session.update_status(VerificationStatus.IN_PROGRESS)

        # Compare
        result = SafetyNumberDisplay.compare_groups(
            session.our_safety_number,
            session.their_safety_number,
            self.min_matching_groups,
        )

        if result["verified"]:
            session.update_status(VerificationStatus.VERIFIED)
            # Update contact trust level
            self._complete_verification(session)
        else:
            session.update_status(VerificationStatus.FAILED)

        return {
            "success": result["verified"],
            "matched_groups": result["matched_groups"],
            "total_groups": result["total_groups"],
            "group_details": result["group_details"],
            "session_status": session.status.value,
        }

    def _complete_verification(self, session: VerificationSession) -> None:
        """Complete verification and update contact trust."""
        contact = self.identity_manager.get_contact(session.contact_id)
        if contact:
            contact.trust_level = TrustLevel.VERIFIED
            contact.verified_at = time.time()
            contact.safety_number_verified = True
            self.store.update_contact(contact)

    # --- Manual Entry Verification ---

    def create_manual_verification_session(
        self,
        contact_id: str,
    ) -> VerificationSession:
        """Create a verification session for manual safety number entry."""
        return self.create_sas_verification_session(contact_id)

    def enter_safety_number(
        self,
        session_id: str,
        safety_number: str,
    ) -> Dict[str, Any]:
        """Enter safety number manually."""
        return self.verify_safety_numbers(session_id, safety_number)

    # --- Session Management ---

    def get_session(self, session_id: str) -> Optional[VerificationSession]:
        """Get active verification session."""
        session = self._active_sessions.get(session_id)
        if session and session.is_expired():
            session.update_status(VerificationStatus.EXPIRED)
            del self._active_sessions[session_id]
            return None
        return session

    def cancel_session(self, session_id: str) -> bool:
        """Cancel a verification session."""
        session = self._active_sessions.get(session_id)
        if session:
            session.update_status(VerificationStatus.CANCELLED)
            del self._active_sessions[session_id]
            return True
        return False

    def list_active_sessions(self) -> List[VerificationSession]:
        """List all active verification sessions."""
        # Clean expired
        expired = [
            sid for sid, s in self._active_sessions.items()
            if s.is_expired()
        ]
        for sid in expired:
            s = self._active_sessions[sid]
            s.update_status(VerificationStatus.EXPIRED)
            del self._active_sessions[sid]

        return list(self._active_sessions.values())

    # --- Contact Verification Status ---

    def get_contact_verification_status(self, contact_id: str) -> Dict[str, Any]:
        """Get verification status for a contact."""
        contact = self.identity_manager.get_contact(contact_id)
        if not contact:
            return {"verified": False, "trust_level": "unknown"}

        return {
            "contact_id": contact_id,
            "trust_level": contact.trust_level.value,
            "verified": contact.trust_level == TrustLevel.VERIFIED,
            "safety_number_verified": contact.safety_number_verified,
            "first_seen": contact.first_seen,
            "last_seen": contact.last_seen,
            "verified_at": contact.verified_at,
            "pinned_at": contact.pinned_at,
            "safety_number": contact.safety_number,
            "key_id": contact.key_id,
        }

    def is_contact_verified(self, contact_id: str) -> bool:
        """Check if a contact is verified."""
        contact = self.identity_manager.get_contact(contact_id)
        return contact is not None and contact.trust_level == TrustLevel.VERIFIED


# --- Verification Flow Helpers ---

class VerificationFlow:
    """
    High-level verification flow controller.

    Coordinates the complete verification process:
    1. Initiate verification (choose method)
    2. Display/scan QR code or compare safety numbers
    3. Confirm match
    4. Update trust level
    """

    def __init__(self, verification_manager: VerificationManager):
        self.manager = verification_manager
        self._current_session: Optional[VerificationSession] = None

    def start_qr_verification(self, contact_id: str) -> VerificationSession:
        """Start QR code verification flow."""
        self._current_session = self.manager.create_qr_verification_session(contact_id)
        return self._current_session

    def start_sas_verification(self, contact_id: str) -> VerificationSession:
        """Start Safety Number verification flow."""
        self._current_session = self.manager.create_sas_verification_session(contact_id)
        return self._current_session

    def get_qr_code(self, format: str = 'PNG') -> Optional[bytes]:
        """Get QR code for current session."""
        if self._current_session and self._current_session.method == VerificationMethod.QR_CODE:
            return self.manager.generate_verification_qr(self._current_session, format)
        return None

    def scan_peer_qr(self, image_path: str | Path) -> bool:
        """Scan peer's QR code."""
        if not self._current_session:
            return False

        scanned = self.manager.scan_verification_qr(image_path)
        if scanned:
            return self.manager.process_scanned_qr(self._current_session.session_id, scanned)
        return False

    def compare_safety_numbers(self, their_number: str) -> Dict[str, Any]:
        """Compare safety numbers."""
        if not self._current_session:
            return {"success": False, "error": "No active session"}

        return self.manager.verify_safety_numbers(self._current_session.session_id, their_number)

    def complete_verification(self) -> bool:
        """Complete the verification flow."""
        if not self._current_session:
            return False

        success = self._current_session.status == VerificationStatus.VERIFIED
        self._current_session = None
        return success

    def cancel(self) -> bool:
        """Cancel the current verification flow."""
        if self._current_session:
            self.manager.cancel_session(self._current_session.session_id)
            self._current_session = None
            return True
        return False


# --- Export/Import for Backup ---

def export_verification_data(
    store: IdentityStore,
    contact_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Export verification data for backup."""
    contacts = store.list_contacts() if contact_ids is None else [
        store.get_contact(cid) for cid in contact_ids if store.get_contact(cid)
    ]

    return {
        "version": 1,
        "exported_at": time.time(),
        "contacts": [
            {
                "contact_id": c.contact_id,
                "their_signing_public": base64.b64encode(c.their_signing_public).decode(),
                "their_agreement_public": base64.b64encode(c.their_agreement_public).decode(),
                "key_id": c.key_id,
                "trust_level": c.trust_level.value,
                "first_seen": c.first_seen,
                "last_seen": c.last_seen,
                "verified_at": c.verified_at,
                "pinned_at": c.pinned_at,
                "safety_number_verified": c.safety_number_verified,
                "notes": c.notes,
            }
            for c in contacts
        ],
    }


def import_verification_data(
    store: IdentityStore,
    data: Dict[str, Any],
    overwrite: bool = False,
) -> int:
    """Import verification data from backup."""
    imported = 0
    for c_data in data.get("contacts", []):
        contact_id = c_data["contact_id"]
        existing = store.get_contact(contact_id)
        if existing and not overwrite:
            continue

        contact = ContactIdentity(
            contact_id=contact_id,
            their_signing_public=base64.b64decode(c_data["their_signing_public"]),
            their_agreement_public=base64.b64decode(c_data["their_agreement_public"]),
            key_id=c_data["key_id"],
            trust_level=TrustLevel(c_data["trust_level"]),
            first_seen=c_data["first_seen"],
            last_seen=c_data["last_seen"],
            verified_at=c_data.get("verified_at"),
            pinned_at=c_data.get("pinned_at"),
            safety_number_verified=c_data.get("safety_number_verified", False),
            notes=c_data.get("notes", ""),
        )
        store.add_contact(
            contact_id=contact.contact_id,
            their_signing_public=contact.their_signing_public,
            their_agreement_public=contact.their_agreement_public,
            trust_level=contact.trust_level,
            notes=contact.notes,
        )
        # Update with full data
        store.update_contact(contact)
        imported += 1

    return imported
