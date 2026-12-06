# SPDX-License-Identifier: GPL-3.0-or-later
"""
Anti-abuse mechanisms for DropNet security foundations.

Provides:
- Proof-of-work for message admission (Hashcash-lite)
- Rate limiting per node/contact
- Reputation scoring (local, no central authority)
- Sybil resistance
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, List, Callable, Any
from collections import deque
import threading


class PoWAlgorithm(Enum):
    """Proof-of-work algorithm."""
    SHA256 = "sha256"          # Hashcash-style SHA256
    BLAKE2B = "blake2b"        # BLAKE2b-based
    RANDOMX = "randomx"        # RandomX (CPU-hard, future)


@dataclass(frozen=True)
class PoWChallenge:
    """Proof-of-work challenge."""
    algorithm: PoWAlgorithm
    difficulty: int              # Leading zero bits required
    resource: str                # Resource being protected (e.g., "message", "contact")
    timestamp: float             # Challenge creation time
    expires_at: float            # Challenge expiry
    nonce_prefix: bytes          # Fixed prefix for nonce
    context: bytes               # Additional context (message hash, etc.)

    def to_bytes(self) -> bytes:
        """Serialize challenge for hashing."""
        return (
            self.algorithm.value.encode() + b"\x00" +
            self.difficulty.to_bytes(2, 'big') +
            self.resource.encode() + b"\x00" +
            int(self.timestamp).to_bytes(8, 'big') +
            int(self.expires_at).to_bytes(8, 'big') +
            self.nonce_prefix +
            self.context
        )


@dataclass(frozen=True)
class PoWSolution:
    """Proof-of-work solution."""
    challenge: PoWChallenge
    nonce: bytes                 # Solution nonce
    timestamp: float             # Solution timestamp

    def verify(self) -> bool:
        """Verify the solution meets difficulty requirement."""
        if time.time() > self.challenge.expires_at:
            return False

        # Hash: algorithm(challenge || nonce)
        data = self.challenge.to_bytes() + self.nonce
        if self.challenge.algorithm == PoWAlgorithm.SHA256:
            hash_result = hashlib.sha256(data).digest()
        elif self.challenge.algorithm == PoWAlgorithm.BLAKE2B:
            import hashlib
            hash_result = hashlib.blake2b(data, digest_size=32).digest()
        else:
            return False

        # Check leading zero bits
        required_zeros = self.challenge.difficulty
        zero_bits = 0
        for byte in hash_result:
            if byte == 0:
                zero_bits += 8
            else:
                # Count leading zeros in this byte
                for i in range(7, -1, -1):
                    if (byte >> i) & 1:
                        break
                    zero_bits += 1
                break

        return zero_bits >= required_zeros


class PoWManager:
    """
    Manages proof-of-work challenges and verification.

    Uses Hashcash-style PoW: find nonce such that hash(challenge || nonce)
    has N leading zero bits.
    """

    def __init__(
        self,
        default_difficulty: int = 20,
        challenge_ttl: float = 300.0,  # 5 minutes
        max_difficulty: int = 32,
        min_difficulty: int = 12,
    ):
        self.default_difficulty = default_difficulty
        self.challenge_ttl = challenge_ttl
        self.max_difficulty = max_difficulty
        self.min_difficulty = min_difficulty

        # Adaptive difficulty state
        self._current_difficulty = default_difficulty
        self._recent_solutions: deque = deque(maxlen=100)
        self._recent_verifications: deque = deque(maxlen=1000)
        self._lock = threading.Lock()

    def create_challenge(
        self,
        resource: str,
        context: bytes = b"",
        difficulty: Optional[int] = None,
    ) -> PoWChallenge:
        """Create a new PoW challenge."""
        now = time.time()
        diff = difficulty or self._current_difficulty
        diff = max(self.min_difficulty, min(self.max_difficulty, diff))

        return PoWChallenge(
            algorithm=PoWAlgorithm.SHA256,
            difficulty=diff,
            resource=resource,
            timestamp=now,
            expires_at=now + self.challenge_ttl,
            nonce_prefix=secrets.token_bytes(8),
            context=context,
        )

    def solve_challenge(
        self,
        challenge: PoWChallenge,
        max_iterations: int = 10_000_000,
        progress_callback: Optional[Callable[[int], None]] = None,
    ) -> Optional[PoWSolution]:
        """
        Solve a PoW challenge by brute force.

        Returns solution or None if not found within max_iterations.
        """
        if time.time() > challenge.expires_at:
            return None

        challenge_bytes = challenge.to_bytes()
        target_zeros = challenge.difficulty

        # Optimized search
        nonce_int = 0
        for i in range(max_iterations):
            nonce = nonce_int.to_bytes(8, 'big')
            data = challenge_bytes + nonce
            hash_result = hashlib.sha256(data).digest()

            # Check leading zeros
            zero_bits = 0
            for byte in hash_result:
                if byte == 0:
                    zero_bits += 8
                else:
                    for b in range(7, -1, -1):
                        if (byte >> b) & 1:
                            break
                        zero_bits += 1
                    break

            if zero_bits >= target_zeros:
                solution = PoWSolution(
                    challenge=challenge,
                    nonce=nonce,
                    timestamp=time.time(),
                )
                self._record_solution(solution)
                return solution

            nonce_int += 1

            if progress_callback and i % 100000 == 0:
                progress_callback(i)

        return None

    def verify_solution(self, solution: PoWSolution) -> bool:
        """Verify a PoW solution."""
        valid = solution.verify()
        with self._lock:
            self._recent_verifications.append((time.time(), valid))
        return valid

    def _record_solution(self, solution: PoWSolution) -> None:
        """Record a solution for adaptive difficulty."""
        with self._lock:
            self._recent_solutions.append(solution.timestamp)
            self._adjust_difficulty()

    def _adjust_difficulty(self) -> None:
        """Adjust difficulty based on solution rate."""
        now = time.time()
        recent = [t for t in self._recent_solutions if now - t < 60]  # Last minute
        rate = len(recent)

        # Target: ~1 solution per 10 seconds = 6 per minute
        if rate > 12:  # Too fast, increase difficulty
            self._current_difficulty = min(self.max_difficulty, self._current_difficulty + 1)
        elif rate < 3:  # Too slow, decrease difficulty
            self._current_difficulty = max(self.min_difficulty, self._current_difficulty - 1)

    def get_current_difficulty(self) -> int:
        """Get current adaptive difficulty."""
        return self._current_difficulty

    def estimate_solve_time(self, difficulty: Optional[int] = None) -> float:
        """Estimate time to solve at given difficulty (seconds)."""
        diff = difficulty or self._current_difficulty
        # 2^diff hash attempts on average
        # Assume ~1M hashes/second on typical mobile CPU
        hashes_per_second = 1_000_000
        return (2 ** diff) / hashes_per_second


# --- Rate Limiting ---

class RateLimitStrategy(Enum):
    """Rate limiting strategy."""
    TOKEN_BUCKET = "token_bucket"      # Token bucket algorithm
    SLIDING_WINDOW = "sliding_window"  # Sliding window
    FIXED_WINDOW = "fixed_window"      # Fixed time windows
    LEAKY_BUCKET = "leaky_bucket"      # Leaky bucket


@dataclass
class RateLimitConfig:
    """Rate limit configuration."""
    strategy: RateLimitStrategy = RateLimitStrategy.TOKEN_BUCKET
    max_requests: int = 100            # Max requests per window
    window_seconds: float = 60.0       # Time window
    burst_allowance: float = 1.5       # Burst multiplier
    per_contact: bool = True           # Per-contact limits


class TokenBucket:
    """Token bucket rate limiter."""

    def __init__(
        self,
        capacity: int,
        refill_rate: float,  # tokens per second
        initial_tokens: Optional[int] = None,
    ):
        self.capacity = capacity
        self.refill_rate = refill_rate
        self.tokens = initial_tokens if initial_tokens is not None else capacity
        self.last_refill = time.time()
        self._lock = threading.Lock()

    def consume(self, tokens: int = 1) -> bool:
        """Try to consume tokens. Returns True if allowed."""
        with self._lock:
            self._refill()
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            return False

    def _refill(self) -> None:
        now = time.time()
        elapsed = now - self.last_refill
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
        self.last_refill = now

    def get_available(self) -> float:
        """Get currently available tokens."""
        with self._lock:
            self._refill()
            return self.tokens

    def get_wait_time(self, tokens: int = 1) -> float:
        """Get estimated wait time for tokens."""
        with self._lock:
            self._refill()
            if self.tokens >= tokens:
                return 0.0
            return (tokens - self.tokens) / self.refill_rate


class SlidingWindowRateLimiter:
    """Sliding window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: float):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.requests: deque = deque()
        self._lock = threading.Lock()

    def consume(self) -> bool:
        """Try to consume a request slot."""
        with self._lock:
            now = time.time()
            # Remove expired requests
            cutoff = now - self.window_seconds
            while self.requests and self.requests[0] < cutoff:
                self.requests.popleft()

            if len(self.requests) < self.max_requests:
                self.requests.append(now)
                return True
            return False

    def get_remaining(self) -> int:
        """Get remaining requests in window."""
        with self._lock:
            now = time.time()
            cutoff = now - self.window_seconds
            while self.requests and self.requests[0] < cutoff:
                self.requests.popleft()
            return max(0, self.max_requests - len(self.requests))

    def get_reset_time(self) -> float:
        """Get time until oldest request expires."""
        with self._lock:
            if not self.requests:
                return 0.0
            return max(0.0, self.requests[0] + self.window_seconds - time.time())


class RateLimiter:
    """
    Multi-tenant rate limiter with per-contact and global limits.
    """

    def __init__(self, config: RateLimitConfig):
        self.config = config
        self._global_limiter: Optional[TokenBucket | SlidingWindowRateLimiter] = None
        self._contact_limiters: Dict[str, TokenBucket | SlidingWindowRateLimiter] = {}
        self._lock = threading.Lock()
        self._init_global_limiter()

    def _init_global_limiter(self) -> None:
        """Initialize global rate limiter."""
        if self.config.strategy == RateLimitStrategy.TOKEN_BUCKET:
            self._global_limiter = TokenBucket(
                capacity=int(self.config.max_requests * self.config.burst_allowance),
                refill_rate=self.config.max_requests / self.config.window_seconds,
            )
        elif self.config.strategy == RateLimitStrategy.SLIDING_WINDOW:
            self._global_limiter = SlidingWindowRateLimiter(
                max_requests=int(self.config.max_requests * self.config.burst_allowance),
                window_seconds=self.config.window_seconds,
            )

    def _get_contact_limiter(self, contact_id: str) -> TokenBucket | SlidingWindowRateLimiter:
        """Get or create rate limiter for a contact."""
        if contact_id not in self._contact_limiters:
            with self._lock:
                if contact_id not in self._contact_limiters:
                    if self.config.strategy == RateLimitStrategy.TOKEN_BUCKET:
                        self._contact_limiters[contact_id] = TokenBucket(
                            capacity=int(self.config.max_requests * self.config.burst_allowance),
                            refill_rate=self.config.max_requests / self.config.window_seconds,
                        )
                    elif self.config.strategy == RateLimitStrategy.SLIDING_WINDOW:
                        self._contact_limiters[contact_id] = SlidingWindowRateLimiter(
                            max_requests=int(self.config.max_requests * self.config.burst_allowance),
                            window_seconds=self.config.window_seconds,
                        )
        return self._contact_limiters[contact_id]

    def check_limit(
        self,
        contact_id: Optional[str] = None,
        tokens: int = 1,
    ) -> bool:
        """
        Check if request is within rate limits.

        Returns True if allowed, False if rate limited.
        """
        # Check global limit
        if self._global_limiter and not self._global_limiter.consume(tokens):
            return False

        # Check per-contact limit
        if self.config.per_contact and contact_id:
            limiter = self._get_contact_limiter(contact_id)
            if not limiter.consume(tokens):
                return False

        return True

    def get_global_remaining(self) -> int:
        """Get remaining global requests."""
        if isinstance(self._global_limiter, TokenBucket):
            return int(self._global_limiter.get_available())
        elif isinstance(self._global_limiter, SlidingWindowRateLimiter):
            return self._global_limiter.get_remaining()
        return 0

    def get_contact_remaining(self, contact_id: str) -> int:
        """Get remaining requests for a contact."""
        if not self.config.per_contact:
            return self.get_global_remaining()
        limiter = self._get_contact_limiter(contact_id)
        if isinstance(limiter, TokenBucket):
            return int(limiter.get_available())
        elif isinstance(limiter, SlidingWindowRateLimiter):
            return limiter.get_remaining()
        return 0

    def get_contact_wait_time(self, contact_id: str) -> float:
        """Get estimated wait time for a contact."""
        limiter = self._get_contact_limiter(contact_id)
        if isinstance(limiter, TokenBucket):
            return limiter.get_wait_time()
        elif isinstance(limiter, SlidingWindowRateLimiter):
            return limiter.get_reset_time()
        return 0.0

    def reset_contact(self, contact_id: str) -> None:
        """Reset rate limit for a contact."""
        with self._lock:
            self._contact_limiters.pop(contact_id, None)

    def reset_all(self) -> None:
        """Reset all rate limits."""
        with self._lock:
            self._contact_limiters.clear()
            self._init_global_limiter()


# --- Reputation Scoring ---

class ReputationEvent(Enum):
    """Events that affect reputation."""
    MESSAGE_DELIVERED = "message_delivered"       # +rep
    MESSAGE_RELAYED = "message_relayed"           # +rep
    VALID_POW = "valid_pow"                       # +rep
    INVALID_POW = "invalid_pow"                   # -rep
    INVALID_MESSAGE = "invalid_message"           # -rep
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"   # -rep
    PROTOCOL_VIOLATION = "protocol_violation"     # -rep
    CONTACT_VERIFIED = "contact_verified"         # +rep
    KEY_ROTATION_DETECTED = "key_rotation_detected"  # neutral


@dataclass
class ReputationConfig:
    """Reputation system configuration."""
    initial_score: float = 50.0            # Starting reputation (0-100)
    max_score: float = 100.0
    min_score: float = 0.0
    decay_rate: float = 0.99               # Daily decay factor
    decay_interval: float = 86400.0        # Decay interval (seconds)

    # Event weights
    weights: Dict[ReputationEvent, float] = field(default_factory=lambda: {
        ReputationEvent.MESSAGE_DELIVERED: 1.0,
        ReputationEvent.MESSAGE_RELAYED: 0.5,
        ReputationEvent.VALID_POW: 2.0,
        ReputationEvent.INVALID_POW: -5.0,
        ReputationEvent.INVALID_MESSAGE: -3.0,
        ReputationEvent.RATE_LIMIT_EXCEEDED: -2.0,
        ReputationEvent.PROTOCOL_VIOLATION: -10.0,
        ReputationEvent.CONTACT_VERIFIED: 10.0,
        ReputationEvent.KEY_ROTATION_DETECTED: 0.0,
    })

    # Thresholds
    trust_threshold: float = 70.0          # Trusted contact
    suspicious_threshold: float = 30.0     # Suspicious contact
    ban_threshold: float = 10.0            # Auto-ban threshold


@dataclass
class ContactReputation:
    """Reputation score for a contact."""
    contact_id: str
    score: float
    events: List[tuple[float, ReputationEvent, float]] = field(default_factory=list)  # (time, event, delta)
    last_decay: float = 0.0
    last_updated: float = 0.0

    def __post_init__(self):
        if self.last_decay == 0.0:
            self.last_decay = time.time()
        if self.last_updated == 0.0:
            self.last_updated = time.time()


class ReputationManager:
    """
    Local reputation scoring for contacts.

    No central authority - each node maintains its own reputation scores
    based on observed behavior.
    """

    def __init__(
        self,
        config: Optional[ReputationConfig] = None,
        db_path: Optional[str] = None,
    ):
        self.config = config or ReputationConfig()
        self.db_path = db_path
        self._reputations: Dict[str, ContactReputation] = {}
        self._lock = threading.Lock()

        if db_path:
            self._init_db()
            self._load_from_db()

    def _init_db(self) -> None:
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS reputation (
                    contact_id TEXT PRIMARY KEY,
                    score REAL NOT NULL,
                    last_decay REAL NOT NULL,
                    last_updated REAL NOT NULL,
                    events TEXT NOT NULL  -- JSON
                );
            ''')
            conn.commit()

    def _load_from_db(self) -> None:
        import sqlite3, json
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute('SELECT contact_id, score, last_decay, last_updated, events FROM reputation').fetchall()
            for row in rows:
                events = json.loads(row[4])
                self._reputations[row[0]] = ContactReputation(
                    contact_id=row[0],
                    score=row[1],
                    events=[(e[0], ReputationEvent(e[1]), e[2]) for e in events],
                    last_decay=row[2],
                    last_updated=row[3],
                )

    def _save_to_db(self, contact_id: str) -> None:
        if not self.db_path:
            return
        import sqlite3, json
        rep = self._reputations[contact_id]
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                INSERT OR REPLACE INTO reputation
                (contact_id, score, last_decay, last_updated, events)
                VALUES (?, ?, ?, ?, ?)
            ''', (
                contact_id,
                rep.score,
                rep.last_decay,
                rep.last_updated,
                json.dumps([(t, e.value, d) for t, e, d in rep.events]),
            ))
            conn.commit()

    def get_reputation(self, contact_id: str) -> ContactReputation:
        """Get or create reputation for a contact."""
        with self._lock:
            if contact_id not in self._reputations:
                self._reputations[contact_id] = ContactReputation(
                    contact_id=contact_id,
                    score=self.config.initial_score,
                )
            rep = self._reputations[contact_id]
            self._apply_decay(rep)
            return rep

    def _apply_decay(self, rep: ContactReputation) -> None:
        """Apply time-based decay to reputation."""
        now = time.time()
        days_passed = (now - rep.last_decay) / 86400.0
        if days_passed >= 1.0:
            # Apply decay per day
            rep.score = max(
                self.config.min_score,
                rep.score * (self.config.decay_rate ** days_passed)
            )
            rep.last_decay = now

    def record_event(
        self,
        contact_id: str,
        event: ReputationEvent,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> float:
        """
        Record a reputation event and update score.

        Returns new score.
        """
        with self._lock:
            rep = self.get_reputation(contact_id)
            weight = self.config.weights.get(event, 0.0)
            old_score = rep.score
            rep.score = max(
                self.config.min_score,
                min(self.config.max_score, rep.score + weight)
            )
            rep.events.append((time.time(), event, rep.score - old_score))
            rep.last_updated = time.time()

            # Trim old events (keep last 1000)
            if len(rep.events) > 1000:
                rep.events = rep.events[-1000:]

            self._save_to_db(contact_id)
            return rep.score

    def get_score(self, contact_id: str) -> float:
        """Get current reputation score."""
        return self.get_reputation(contact_id).score

    def is_trusted(self, contact_id: str) -> bool:
        """Check if contact is trusted."""
        return self.get_score(contact_id) >= self.config.trust_threshold

    def is_suspicious(self, contact_id: str) -> bool:
        """Check if contact is suspicious."""
        return self.get_score(contact_id) <= self.config.suspicious_threshold

    def is_banned(self, contact_id: str) -> bool:
        """Check if contact should be banned."""
        return self.get_score(contact_id) <= self.config.ban_threshold

    def get_status(self, contact_id: str) -> str:
        """Get reputation status label."""
        score = self.get_score(contact_id)
        if score >= self.config.trust_threshold:
            return "trusted"
        elif score >= self.config.suspicious_threshold:
            return "neutral"
        elif score >= self.config.ban_threshold:
            return "suspicious"
        return "banned"

    def adjust_score(self, contact_id: str, delta: float) -> float:
        """Manually adjust reputation score."""
        with self._lock:
            rep = self.get_reputation(contact_id)
            rep.score = max(
                self.config.min_score,
                min(self.config.max_score, rep.score + delta)
            )
            rep.last_updated = time.time()
            self._save_to_db(contact_id)
            return rep.score

    def reset_reputation(self, contact_id: str) -> None:
        """Reset reputation to initial score."""
        with self._lock:
            if contact_id in self._reputations:
                rep = self._reputations[contact_id]
                rep.score = self.config.initial_score
                rep.events.clear()
                rep.last_decay = time.time()
                rep.last_updated = time.time()
                self._save_to_db(contact_id)

    def get_all_reputations(self) -> Dict[str, float]:
        """Get all reputation scores."""
        with self._lock:
            return {cid: self.get_score(cid) for cid in self._reputations}


# --- Sybil Resistance ---

class SybilResistance:
    """
    Sybil resistance mechanisms.

    Combines:
    - Proof-of-work for identity creation
    - Social graph analysis
    - Resource testing (bandwidth, storage)
    """

    def __init__(
        self,
        pow_manager: PoWManager,
        reputation_manager: ReputationManager,
    ):
        self.pow_manager = pow_manager
        self.reputation_manager = reputation_manager

    def verify_new_identity(
        self,
        contact_id: str,
        pow_solution: PoWSolution,
        min_reputation: float = 30.0,
    ) -> bool:
        """
        Verify a new identity meets Sybil resistance requirements.

        Returns True if identity is accepted.
        """
        # Verify PoW
        if not self.pow_manager.verify_solution(pow_solution):
            return False

        # Check if we have reputation for this contact
        rep_score = self.reputation_manager.get_score(contact_id)
        if rep_score < min_reputation:
            return False

        return True

    def calculate_sybil_cost(
        self,
        num_identities: int,
        difficulty: int,
    ) -> float:
        """
        Calculate estimated cost to create N identities.

        Returns cost in CPU-seconds.
        """
        time_per_identity = self.pow_manager.estimate_solve_time(difficulty)
        return num_identities * time_per_identity


# --- Anti-Abuse Integration ---

@dataclass
class AntiAbuseConfig:
    """Complete anti-abuse configuration."""
    pow: PoWManager = field(default_factory=lambda: PoWManager())
    rate_limiter: RateLimiter = field(default_factory=lambda:
        RateLimiter(RateLimitConfig())
    )
    reputation: ReputationManager = field(default_factory=ReputationManager)
    sybil: Optional[SybilResistance] = None

    # Message admission requirements
    require_pow_for_messages: bool = True
    require_pow_for_contacts: bool = True
    min_pow_difficulty: int = 16

    # Rate limits
    max_messages_per_minute: int = 60
    max_contacts_per_hour: int = 10
    max_relay_per_minute: int = 30

    # Reputation thresholds for actions
    min_reputation_to_relay: float = 20.0
    min_reputation_to_receive: float = 10.0
    ban_on_reputation_below: float = 10.0

    def __post_init__(self):
        if self.sybil is None:
            self.sybil = SybilResistance(self.pow, self.reputation)


class AntiAbuseManager:
    """
    Integrated anti-abuse manager.

    Coordinates PoW, rate limiting, and reputation for message admission.
    """

    def __init__(self, config: Optional[AntiAbuseConfig] = None):
        self.config = config or AntiAbuseConfig()
        self._pow_manager = self.config.pow
        self._rate_limiter = self.config.rate_limiter
        self._reputation = self.config.reputation
        self._sybil = self.config.sybil

    def check_message_admission(
        self,
        contact_id: str,
        message_size: int,
        pow_solution: Optional[PoWSolution] = None,
    ) -> tuple[bool, str]:
        """
        Check if a message should be admitted.

        Returns (allowed, reason).
        """
        # Check reputation
        rep_score = self._reputation.get_score(contact_id)
        if rep_score < self.config.min_reputation_to_receive:
            return False, f"Reputation too low: {rep_score:.1f}"

        # Check rate limit
        if not self._rate_limiter.check_limit(contact_id):
            self._reputation.record_event(contact_id, ReputationEvent.RATE_LIMIT_EXCEEDED)
            return False, "Rate limit exceeded"

        # Check PoW
        if self.config.require_pow_for_messages:
            if pow_solution is None:
                return False, "PoW required"
            if not self._pow_manager.verify_solution(pow_solution):
                self._reputation.record_event(contact_id, ReputationEvent.INVALID_POW)
                return False, "Invalid PoW"
            if pow_solution.challenge.difficulty < self.config.min_pow_difficulty:
                return False, "PoW difficulty too low"
            self._reputation.record_event(contact_id, ReputationEvent.VALID_POW)

        return True, "OK"

    def check_relay_admission(
        self,
        contact_id: str,
        message_count: int = 1,
    ) -> tuple[bool, str]:
        """Check if relay request should be admitted."""
        rep_score = self._reputation.get_score(contact_id)
        if rep_score < self.config.min_reputation_to_relay:
            return False, f"Reputation too low for relay: {rep_score:.1f}"

        if not self._rate_limiter.check_limit(contact_id, message_count):
            return False, "Relay rate limit exceeded"

        return True, "OK"

    def check_contact_admission(
        self,
        contact_id: str,
        pow_solution: Optional[PoWSolution] = None,
    ) -> tuple[bool, str]:
        """Check if new contact should be admitted."""
        if self.config.require_pow_for_contacts:
            if pow_solution is None:
                return False, "PoW required for contact"
            if not self._pow_manager.verify_solution(pow_solution):
                return False, "Invalid contact PoW"

        return True, "OK"

    def record_message_delivered(self, contact_id: str) -> None:
        """Record successful message delivery."""
        self._reputation.record_event(contact_id, ReputationEvent.MESSAGE_DELIVERED)

    def record_message_relayed(self, contact_id: str) -> None:
        """Record successful message relay."""
        self._reputation.record_event(contact_id, ReputationEvent.MESSAGE_RELAYED)

    def record_invalid_message(self, contact_id: str) -> None:
        """Record invalid message received."""
        self._reputation.record_event(contact_id, ReputationEvent.INVALID_MESSAGE)

    def record_protocol_violation(self, contact_id: str) -> None:
        """Record protocol violation."""
        self._reputation.record_event(contact_id, ReputationEvent.PROTOCOL_VIOLATION)

    def record_contact_verified(self, contact_id: str) -> None:
        """Record contact verification completed."""
        self._reputation.record_event(contact_id, ReputationEvent.CONTACT_VERIFIED)

    def is_contact_banned(self, contact_id: str) -> bool:
        """Check if contact is banned."""
        return self._reputation.is_banned(contact_id)

    def get_contact_status(self, contact_id: str) -> Dict[str, Any]:
        """Get comprehensive contact status."""
        rep = self._reputation.get_reputation(contact_id)
        return {
            "contact_id": contact_id,
            "reputation_score": rep.score,
            "reputation_status": self._reputation.get_status(contact_id),
            "rate_limit_remaining": self._rate_limiter.get_contact_remaining(contact_id),
            "rate_limit_wait_time": self._rate_limiter.get_contact_wait_time(contact_id),
            "banned": self.is_contact_banned(contact_id),
            "can_receive": rep.score >= self.config.min_reputation_to_receive,
            "can_relay": rep.score >= self.config.min_reputation_to_relay,
        }

    def create_pow_challenge(
        self,
        resource: str,
        context: bytes = b"",
    ) -> PoWChallenge:
        """Create a PoW challenge for a resource."""
        return self._pow_manager.create_challenge(resource, context)

    def verify_pow_solution(self, solution: PoWSolution) -> bool:
        """Verify a PoW solution."""
        return self._pow_manager.verify_solution(solution)


# --- Default Configuration ---

DEFAULT_ANTI_ABUSE_CONFIG = AntiAbuseConfig()
