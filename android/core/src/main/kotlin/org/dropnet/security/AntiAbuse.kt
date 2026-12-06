// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.security

import android.util.Log
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.locks.ReentrantLock

/**
 * Anti-abuse mechanisms for DropNet Android.
 * Provides Proof-of-Work, Rate Limiting, and Reputation Scoring.
 */

enum class PoWAlgorithm {
    SHA256,
    BLAKE2B
}

data class PoWChallenge(
    val algorithm: PoWAlgorithm = PoWAlgorithm.SHA256,
    val difficulty: Int = 20,
    val resource: String = "",
    val timestamp: Long = System.currentTimeMillis() / 1000,
    val expiresAt: Long = (System.currentTimeMillis() / 1000) + 300,
    val noncePrefix: ByteArray = ByteArray(8).also { java.security.SecureRandom().nextBytes(it) },
    val context: ByteArray = ByteArray(0),
) {
    fun toBytes(): ByteArray {
        return ByteArray(0).apply {
            // Serialize challenge for hashing
            val buffer = ByteBuffer.allocate(1024).order(ByteOrder.BIG_ENDIAN)
            buffer.put(algorithm.name.toByteArray()).put(0.toByte())
            buffer.putShort(difficulty.toShort())
            buffer.put(resource.toByteArray()).put(0.toByte())
            buffer.putLong(timestamp)
            buffer.putLong(expiresAt)
            buffer.put(noncePrefix)
            buffer.put(context)
            this += buffer.array().copyOfRange(0, buffer.position())
        }
    }
}

data class PoWSolution(
    val challenge: PoWChallenge,
    val nonce: ByteArray,
    val timestamp: Long = System.currentTimeMillis() / 1000,
) {
    fun verify(): Boolean {
        if (System.currentTimeMillis() / 1000 > challenge.expiresAt) return false

        val data = challenge.toBytes() + nonce
        val hash = when (challenge.algorithm) {
            PoWAlgorithm.SHA256 -> MessageDigest.getInstance("SHA-256").digest(data)
            PoWAlgorithm.BLAKE2B -> {
                try {
                    MessageDigest.getInstance("BLAKE2B-256").digest(data)
                } catch (e: Exception) {
                    MessageDigest.getInstance("SHA-256").digest(data)
                }
            }
        }

        var zeroBits = 0
        for (byte in hash) {
            if (byte == 0) {
                zeroBits += 8
            } else {
                for (i in 7 downTo 0) {
                    if ((byte shr i) and 1 == 1) break
                    zeroBits++
                }
                break
            }
        }
        return zeroBits >= challenge.difficulty
    }
}

class PoWManager(
    private val defaultDifficulty: Int = 20,
    private val challengeTtl: Long = 300,
    private val maxDifficulty: Int = 32,
    private val minDifficulty: Int = 12,
) {
    private var currentDifficulty = defaultDifficulty
    private val recentSolutions = mutableListOf<Long>()
    private val lock = ReentrantLock()

    fun createChallenge(resource: String, context: ByteArray = ByteArray(0), difficulty: Int? = null): PoWChallenge {
        val diff = (difficulty ?: currentDifficulty).coerceIn(minDifficulty, maxDifficulty)
        val now = System.currentTimeMillis() / 1000
        return PoWChallenge(
            difficulty = diff,
            resource = resource,
            timestamp = now,
            expiresAt = now + challengeTtl,
            context = context,
        )
    }

    fun solveChallenge(challenge: PoWChallenge, maxIterations: Long = 10_000_000): PoWSolution? {
        if (System.currentTimeMillis() / 1000 > challenge.expiresAt) return null

        val challengeBytes = challenge.toBytes()
        val targetZeros = challenge.difficulty

        var nonceInt = 0L
        repeat(maxIterations.toInt()) {
            val nonce = ByteBuffer.allocate(8).order(ByteOrder.BIG_ENDIAN).putLong(nonceInt).array()
            val data = challengeBytes + nonce
            val hash = MessageDigest.getInstance("SHA-256").digest(data)

            var zeroBits = 0
            for (byte in hash) {
                if (byte == 0) zeroBits += 8
                else {
                    for (i in 7 downTo 0) {
                        if ((byte shr i) and 1 == 1) break
                        zeroBits++
                    }
                    break
                }
            }

            if (zeroBits >= targetZeros) {
                val solution = PoWSolution(challenge = challenge, nonce = nonce)
                recordSolution(solution)
                return solution
            }
            nonceInt++
        }
        return null
    }

    fun verifySolution(solution: PoWSolution): Boolean = solution.verify()

    private fun recordSolution(solution: PoWSolution) {
        lock.lock()
        try {
            val now = System.currentTimeMillis() / 1000
            recentSolutions.add(solution.timestamp)
            recentSolutions.removeAll { now - it > 60 }
            adjustDifficulty(now)
        } finally {
            lock.unlock()
        }
    }

    private fun adjustDifficulty(now: Long) {
        val rate = recentSolutions.count { now - it < 60 }
        if (rate > 12) currentDifficulty = (currentDifficulty + 1).coerceAtMost(maxDifficulty)
        else if (rate < 3) currentDifficulty = (currentDifficulty - 1).coerceAtLeast(minDifficulty)
    }

    fun getCurrentDifficulty(): Int = currentDifficulty

    fun estimateSolveTime(difficulty: Int? = null): Double {
        val diff = difficulty ?: currentDifficulty
        val hashesPerSecond = 1_000_000.0
        return (2.0.pow(diff)) / hashesPerSecond
    }
}

enum class RateLimitStrategy {
    TOKEN_BUCKET,
    SLIDING_WINDOW,
}

data class RateLimitConfig(
    val strategy: RateLimitStrategy = RateLimitStrategy.TOKEN_BUCKET,
    val maxRequests: Int = 100,
    val windowSeconds: Double = 60.0,
    val burstAllowance: Double = 1.5,
    val perContact: Boolean = true,
)

class TokenBucket(
    private var capacity: Int,
    private val refillRate: Double,
    private var tokens: Double,
    private var lastRefill: Double = System.currentTimeMillis() / 1000.0,
) {
    private val lock = ReentrantLock()

    fun consume(tokensToConsume: Int = 1): Boolean {
        lock.lock()
        try {
            refill()
            if (tokens >= tokensToConsume) {
                tokens -= tokensToConsume
                return true
            }
            return false
        } finally {
            lock.unlock()
        }
    }

    private fun refill() {
        val now = System.currentTimeMillis() / 1000.0
        val elapsed = now - lastRefill
        tokens = (tokens + elapsed * refillRate).coerceAtMost(capacity.toDouble())
        lastRefill = now
    }

    fun getAvailable(): Double {
        lock.lock()
        try {
            refill()
            return tokens
        } finally {
            lock.unlock()
        }
    }

    fun getWaitTime(tokensNeeded: Int = 1): Double {
        lock.lock()
        try {
            refill()
            if (tokens >= tokensNeeded) return 0.0
            return (tokensNeeded - tokens) / refillRate
        } finally {
            lock.unlock()
        }
    }
}

class SlidingWindowRateLimiter(
    private val maxRequests: Int,
    private val windowSeconds: Double,
) {
    private val requests = mutableListOf<Double>()
    private val lock = ReentrantLock()

    fun consume(): Boolean {
        lock.lock()
        try {
            val now = System.currentTimeMillis() / 1000.0
            val cutoff = now - windowSeconds
            requests.removeAll { it < cutoff }

            if (requests.size < maxRequests) {
                requests.add(now)
                return true
            }
            return false
        } finally {
            lock.unlock()
        }
    }

    fun getRemaining(): Int {
        lock.lock()
        try {
            val now = System.currentTimeMillis() / 1000.0
            val cutoff = now - windowSeconds
            requests.removeAll { it < cutoff }
            return (maxRequests - requests.size).coerceAtLeast(0)
        } finally {
            lock.unlock()
        }
    }

    fun getResetTime(): Double {
        lock.lock()
        try {
            if (requests.isEmpty()) return 0.0
            return (requests.first() + windowSeconds - System.currentTimeMillis() / 1000.0).coerceAtLeast(0.0)
        } finally {
            lock.unlock()
        }
    }
}

class RateLimiter(private val config: RateLimitConfig) {
    private var globalLimiter: Any? = null
    private val contactLimiters = ConcurrentHashMap<String, Any>()
    private val lock = ReentrantLock()

    init {
        initGlobalLimiter()
    }

    private fun initGlobalLimiter() {
        globalLimiter = when (config.strategy) {
            RateLimitStrategy.TOKEN_BUCKET -> TokenBucket(
                capacity = (config.maxRequests * config.burstAllowance).toInt(),
                refillRate = config.maxRequests / config.windowSeconds,
                tokens = (config.maxRequests * config.burstAllowance).toDouble(),
            )
            RateLimitStrategy.SLIDING_WINDOW -> SlidingWindowRateLimiter(
                maxRequests = (config.maxRequests * config.burstAllowance).toInt(),
                windowSeconds = config.windowSeconds,
            )
        }
    }

    private fun getContactLimiter(contactId: String): Any {
        return contactLimiters.computeIfAbsent(contactId) {
            when (config.strategy) {
                RateLimitStrategy.TOKEN_BUCKET -> TokenBucket(
                    capacity = (config.maxRequests * config.burstAllowance).toInt(),
                    refillRate = config.maxRequests / config.windowSeconds,
                    tokens = (config.maxRequests * config.burstAllowance).toDouble(),
                )
                RateLimitStrategy.SLIDING_WINDOW -> SlidingWindowRateLimiter(
                    maxRequests = (config.maxRequests * config.burstAllowance).toInt(),
                    windowSeconds = config.windowSeconds,
                )
            }
        }
    }

    fun checkLimit(contactId: String?, tokens: Int = 1): Boolean {
        val global = globalLimiter as? TokenBucket?.consume(tokens)
            ?: (globalLimiter as? SlidingWindowRateLimiter)?.consume()
            ?: true

        if (!global) return false

        if (config.perContact && contactId != null) {
            val limiter = getContactLimiter(contactId)
            return (limiter as? TokenBucket)?.consume(tokens)
                ?: (limiter as? SlidingWindowRateLimiter)?.consume()
                ?: true
        }
        return true
    }

    fun getGlobalRemaining(): Int {
        return (globalLimiter as? TokenBucket)?.getAvailable()?.toInt()
            ?: (globalLimiter as? SlidingWindowRateLimiter)?.getRemaining()
            ?: 0
    }

    fun getContactRemaining(contactId: String): Int {
        if (!config.perContact) return getGlobalRemaining()
        val limiter = getContactLimiter(contactId)
        return (limiter as? TokenBucket)?.getAvailable()?.toInt()
            ?: (limiter as? SlidingWindowRateLimiter)?.getRemaining()
            ?: 0
    }

    fun getContactWaitTime(contactId: String): Double {
        val limiter = getContactLimiter(contactId)
        return (limiter as? TokenBucket)?.getWaitTime()
            ?: (limiter as? SlidingWindowRateLimiter)?.getResetTime()
            ?: 0.0
    }

    fun resetContact(contactId: String) {
        contactLimiters.remove(contactId)
    }

    fun resetAll() {
        contactLimiters.clear()
        initGlobalLimiter()
    }
}

enum class ReputationEvent(
    val weight: Double,
) {
    MESSAGE_DELIVERED(1.0),
    MESSAGE_RELAYED(0.5),
    VALID_POW(2.0),
    INVALID_POW(-5.0),
    INVALID_MESSAGE(-3.0),
    RATE_LIMIT_EXCEEDED(-2.0),
    PROTOCOL_VIOLATION(-10.0),
    CONTACT_VERIFIED(10.0),
    KEY_ROTATION_DETECTED(0.0),
}

data class ReputationConfig(
    val initialScore: Double = 50.0,
    val maxScore: Double = 100.0,
    val minScore: Double = 0.0,
    val decayRate: Double = 0.99,
    val decayInterval: Long = 86400,
    val trustThreshold: Double = 70.0,
    val suspiciousThreshold: Double = 30.0,
    val banThreshold: Double = 10.0,
)

data class ContactReputation(
    val contactId: String,
    var score: Double,
    val events: MutableList<Triple<Long, ReputationEvent, Double>> = mutableListOf(),
    var lastDecay: Long = System.currentTimeMillis() / 1000,
    var lastUpdated: Long = System.currentTimeMillis() / 1000,
)

class ReputationManager(
    private val config: ReputationConfig = ReputationConfig(),
    private val dbPath: String? = null,
) {
    private val reputations = ConcurrentHashMap<String, ContactReputation>()
    private val lock = ReentrantLock()

    init {
        if (dbPath != null) {
            loadFromDb()
        }
    }

    fun getReputation(contactId: String): ContactReputation {
        return reputations.computeIfAbsent(contactId) {
            ContactReputation(contactId = contactId, score = config.initialScore)
        }.also { applyDecay(it) }
    }

    private fun applyDecay(rep: ContactReputation) {
        val now = System.currentTimeMillis() / 1000
        val daysPassed = (now - rep.lastDecay) / 86400.0
        if (daysPassed >= 1.0) {
            rep.score = (rep.score * config.decayRate.pow(daysPassed)).coerceAtLeast(config.minScore)
            rep.lastDecay = now
        }
    }

    fun recordEvent(contactId: String, event: ReputationEvent): Double {
        lock.lock()
        try {
            val rep = getReputation(contactId)
            val oldScore = rep.score
            rep.score = (rep.score + event.weight).coerceIn(config.minScore, config.maxScore)
            rep.events.add(Triple(System.currentTimeMillis() / 1000, event, rep.score - oldScore))
            rep.lastUpdated = System.currentTimeMillis() / 1000

            if (rep.events.size > 1000) {
                rep.events = rep.events.subList(rep.events.size - 1000, rep.events.size).toMutableList()
            }

            if (dbPath != null) saveToDb(contactId)
            return rep.score
        } finally {
            lock.unlock()
        }
    }

    fun getScore(contactId: String): Double = getReputation(contactId).score

    fun isTrusted(contactId: String): Boolean = getScore(contactId) >= config.trustThreshold

    fun isSuspicious(contactId: String): Boolean = getScore(contactId) <= config.suspiciousThreshold

    fun isBanned(contactId: String): Boolean = getScore(contactId) <= config.banThreshold

    fun getStatus(contactId: String): String {
        val score = getScore(contactId)
        return when {
            score >= config.trustThreshold -> "trusted"
            score >= config.suspiciousThreshold -> "neutral"
            score >= config.banThreshold -> "suspicious"
            else -> "banned"
        }
    }

    fun adjustScore(contactId: String, delta: Double): Double {
        lock.lock()
        try {
            val rep = getReputation(contactId)
            rep.score = (rep.score + delta).coerceIn(config.minScore, config.maxScore)
            rep.lastUpdated = System.currentTimeMillis() / 1000
            if (dbPath != null) saveToDb(contactId)
            return rep.score
        } finally {
            lock.unlock()
        }
    }

    fun resetReputation(contactId: String) {
        lock.lock()
        try {
            reputations[contactId]?.let { rep ->
                rep.score = config.initialScore
                rep.events.clear()
                rep.lastDecay = System.currentTimeMillis() / 1000
                rep.lastUpdated = System.currentTimeMillis() / 1000
                if (dbPath != null) saveToDb(contactId)
            }
        } finally {
            lock.unlock()
        }
    }

    private fun saveToDb(contactId: String) {
        // Implementation would use SQLite
    }

    private fun loadFromDb() {
        // Implementation would use SQLite
    }
}

class SybilResistance(
    private val powManager: PoWManager,
    private val reputationManager: ReputationManager,
) {
    fun verifyNewIdentity(contactId: String, powSolution: PoWSolution, minReputation: Double = 30.0): Boolean {
        if (!powManager.verifySolution(powSolution)) return false
        return reputationManager.getScore(contactId) >= minReputation
    }

    fun calculateSybilCost(numIdentities: Int, difficulty: Int): Double {
        return numIdentities * powManager.estimateSolveTime(difficulty)
    }
}

data class AntiAbuseConfig(
    val pow: PoWManager = PoWManager(),
    val rateLimiter: RateLimiter = RateLimiter(RateLimitConfig()),
    val reputation: ReputationManager = ReputationManager(),
    val sybil: SybilResistance = SybilResistance(PoWManager(), ReputationManager()),

    var requirePowForMessages: Boolean = true,
    var requirePowForContacts: Boolean = true,
    var minPowDifficulty: Int = 16,

    var maxMessagesPerMinute: Int = 60,
    var maxContactsPerHour: Int = 10,
    var maxRelayPerMinute: Int = 30,

    var minReputationToRelay: Double = 20.0,
    var minReputationToReceive: Double = 10.0,
    var banOnReputationBelow: Double = 10.0,
) {
    init {
        sybil = SybilResistance(pow, reputation)
    }
}

class AntiAbuseManager(private val config: AntiAbuseConfig = AntiAbuseConfig()) {
    private val powManager = config.pow
    private val rateLimiter = config.rateLimiter
    private val reputation = config.reputation
    private val sybil = config.sybil

    fun checkMessageAdmission(
        contactId: String,
        messageSize: Int,
        powSolution: PoWSolution? = null,
    ): Pair<Boolean, String> {
        val repScore = reputation.getScore(contactId)
        if (repScore < config.minReputationToReceive) {
            return false to "Reputation too low: ${repScore}"
        }

        if (!rateLimiter.checkLimit(contactId)) {
            reputation.recordEvent(contactId, ReputationEvent.RATE_LIMIT_EXCEEDED)
            return false to "Rate limit exceeded"
        }

        if (config.requirePowForMessages) {
            if (powSolution == null) return false to "PoW required"
            if (!powManager.verifySolution(powSolution)) {
                reputation.recordEvent(contactId, ReputationEvent.INVALID_POW)
                return false to "Invalid PoW"
            }
            if (powSolution.challenge.difficulty < config.minPowDifficulty) {
                return false to "PoW difficulty too low"
            }
            reputation.recordEvent(contactId, ReputationEvent.VALID_POW)
        }

        return true to "OK"
    }

    fun checkRelayAdmission(contactId: String, messageCount: Int = 1): Pair<Boolean, String> {
        val repScore = reputation.getScore(contactId)
        if (repScore < config.minReputationToRelay) {
            return false to "Reputation too low for relay: ${repScore}"
        }
        if (!rateLimiter.checkLimit(contactId, messageCount)) {
            return false to "Relay rate limit exceeded"
        }
        return true to "OK"
    }

    fun checkContactAdmission(contactId: String, powSolution: PoWSolution? = null): Pair<Boolean, String> {
        if (config.requirePowForContacts) {
            if (powSolution == null) return false to "PoW required for contact"
            if (!powManager.verifySolution(powSolution)) return false to "Invalid contact PoW"
        }
        return true to "OK"
    }

    fun recordMessageDelivered(contactId: String) {
        reputation.recordEvent(contactId, ReputationEvent.MESSAGE_DELIVERED)
    }

    fun recordMessageRelayed(contactId: String) {
        reputation.recordEvent(contactId, ReputationEvent.MESSAGE_RELAYED)
    }

    fun recordInvalidMessage(contactId: String) {
        reputation.recordEvent(contactId, ReputationEvent.INVALID_MESSAGE)
    }

    fun recordProtocolViolation(contactId: String) {
        reputation.recordEvent(contactId, ReputationEvent.PROTOCOL_VIOLATION)
    }

    fun recordContactVerified(contactId: String) {
        reputation.recordEvent(contactId, ReputationEvent.CONTACT_VERIFIED)
    }

    fun isContactBanned(contactId: String): Boolean = reputation.isBanned(contactId)

    fun getContactStatus(contactId: String): Map<String, Any> {
        val rep = reputation.getReputation(contactId)
        return mapOf(
            "contact_id" to contactId,
            "reputation_score" to rep.score,
            "reputation_status" to reputation.getStatus(contactId),
            "rate_limit_remaining" to rateLimiter.getContactRemaining(contactId),
            "rate_limit_wait_time" to rateLimiter.getContactWaitTime(contactId),
            "banned" to isContactBanned(contactId),
            "can_receive" to (rep.score >= config.minReputationToReceive),
            "can_relay" to (rep.score >= config.minReputationToRelay),
        )
    }

    fun createPowChallenge(resource: String, context: ByteArray = ByteArray(0)): PoWChallenge {
        return powManager.createChallenge(resource, context)
    }

    fun verifyPowSolution(solution: PoWSolution): Boolean = powManager.verifySolution(solution)
}
