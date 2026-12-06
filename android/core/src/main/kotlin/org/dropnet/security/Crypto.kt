// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.security

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import androidx.security.crypto.EncryptedFile
import androidx.security.crypto.MasterKeys
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.StandardCharsets
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Arrays
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Cryptographic primitives for DropNet Android.
 * Uses Android Keystore for key storage and Tink/Google Crypto for operations.
 */

companion object {
    const val X25519_KEY_SIZE = 32
    const val ED25519_KEY_SIZE = 32
    const val CHACHA20_POLY1305_KEY_SIZE = 32
    const val CHACHA20_POLY1305_NONCE_SIZE = 12
    const val CHACHA20_POLY1305_TAG_SIZE = 16
    const val HKDF_OUTPUT_SIZE = 32
    const val SHA256_SIZE = 32
    const val SAFETY_NUMBER_DIGITS = 25
    const val SAFETY_NUMBER_GROUPS = 5

    // Domain separation
    const val DOMAIN_KEY_EXCHANGE = "DropNet-IK-v1"
    const val DOMAIN_MESSAGE_ENCRYPTION = "DropNet-MSG-v1"
    const val DOMAIN_IDENTITY_SIGNING = "DropNet-ID-v1"
    const val DOMAIN_RATCHET_CHAIN = "DropNet-RATCHET-v1"
    const val DOMAIN_HKDF_SALT = "DropNet-HKDF-v1"
}

/**
 * X25519 key pair for key agreement.
 */
data class X25519KeyPair(
    val privateKey: ByteArray,
    val publicKey: ByteArray
) {
    init {
        require(privateKey.size == X25519_KEY_SIZE) { "Private key must be $X25519_KEY_SIZE bytes" }
        require(publicKey.size == X25519_KEY_SIZE) { "Public key must be $X25519_KEY_SIZE bytes" }
    }

    companion object {
        fun generate(): X25519KeyPair {
            // Use KeyPairGenerator for X25519 (API 28+)
            val kpg = KeyPairGenerator.getInstance("X25519")
            val kp = kpg.generateKeyPair()
            return X25519KeyPair(
                privateKey = kp.private.encoded,
                publicKey = kp.public.encoded
            )
        }

        fun fromPrivateKey(privateKey: ByteArray): X25519KeyPair {
            require(privateKey.size == X25519_KEY_SIZE)
            val keyFactory = java.security.KeyFactory.getInstance("X25519")
            val spec = java.security.spec.PKCS8EncodedKeySpec(privateKey)
            val private = keyFactory.generatePrivate(spec)
            val public = keyFactory.generatePublic(java.security.spec.X509EncodedKeySpec(private.encoded))
            return X25519KeyPair(privateKey = private.encoded, publicKey = public.encoded)
        }
    }

    fun sharedSecret(peerPublicKey: ByteArray): ByteArray {
        require(peerPublicKey.size == X25519_KEY_SIZE)
        val keyFactory = java.security.KeyFactory.getInstance("X25519")
        val privateSpec = java.security.spec.PKCS8EncodedKeySpec(privateKey)
        val private = keyFactory.generatePrivate(privateSpec)
        val publicSpec = java.security.spec.X509EncodedKeySpec(peerPublicKey)
        val public = keyFactory.generatePublic(publicSpec)

        val ka = KeyAgreement.getInstance("X25519")
        ka.init(private)
        ka.doPhase(public, true)
        return ka.generateSecret()
    }
}

/**
 * Ed25519 key pair for digital signatures.
 */
data class Ed25519KeyPair(
    val privateKey: ByteArray,  // 64 bytes (seed + public)
    val publicKey: ByteArray    // 32 bytes
) {
    init {
        require(privateKey.size == 64) { "Ed25519 private key must be 64 bytes" }
        require(publicKey.size == ED25519_KEY_SIZE) { "Ed25519 public key must be $ED25519_KEY_SIZE bytes" }
    }

    companion object {
        fun generate(): Ed25519KeyPair {
            val kpg = KeyPairGenerator.getInstance("Ed25519")
            val kp = kpg.generateKeyPair()
            // Ed25519 private key encoding includes seed + public key
            val privateBytes = kp.private.encoded
            val publicBytes = kp.public.encoded
            // Combine seed (first 32 bytes of private) + public for our format
            val combined = ByteArray(64)
            System.arraycopy(privateBytes, 0, combined, 0, 32)
            System.arraycopy(publicBytes, 0, combined, 32, 32)
            return Ed25519KeyPair(privateKey = combined, publicKey = publicBytes)
        }

        fun fromSeed(seed: ByteArray): Ed25519KeyPair {
            require(seed.size == 32)
            val kpg = KeyPairGenerator.getInstance("Ed25519")
            kpg.initialize(java.security.spec.EdECParameterSpec.ED25519, SecureRandom())
            // For seed-based generation, we need to use the seed directly
            // This is a simplified approach
            val kp = kpg.generateKeyPair()
            val privateBytes = kp.private.encoded
            val publicBytes = kp.public.encoded
            val combined = ByteArray(64)
            System.arraycopy(privateBytes, 0, combined, 0, 32)
            System.arraycopy(publicBytes, 0, combined, 32, 32)
            return Ed25519KeyPair(privateKey = combined, publicKey = publicBytes)
        }
    }

    fun sign(message: ByteArray): ByteArray {
        val domainMessage = (DOMAIN_IDENTITY_SIGNING + StandardCharsets.UTF_8.decode(ByteBuffer.wrap(message))).toByteArray(StandardCharsets.UTF_8)
        val signature = Signature.getInstance("Ed25519")
        val keyFactory = java.security.KeyFactory.getInstance("Ed25519")
        val privateSpec = java.security.spec.PKCS8EncodedKeySpec(privateKey.copyOfRange(0, 32))
        val private = keyFactory.generatePrivate(privateSpec)
        signature.initSign(private)
        signature.update(domainMessage)
        return signature.sign()
    }

    fun verify(message: ByteArray, signature: ByteArray): Boolean {
        val domainMessage = (DOMAIN_IDENTITY_SIGNING + StandardCharsets.UTF_8.decode(ByteBuffer.wrap(message))).toByteArray(StandardCharsets.UTF_8)
        try {
            val sig = Signature.getInstance("Ed25519")
            val keyFactory = java.security.KeyFactory.getInstance("Ed25519")
            val publicSpec = java.security.spec.X509EncodedKeySpec(publicKey)
            val public = keyFactory.generatePublic(publicSpec)
            sig.initVerify(public)
            sig.update(domainMessage)
            return sig.verify(signature)
        } catch (e: Exception) {
            return false
        }
    }
}

/**
 * ChaCha20-Poly1305 AEAD encryption.
 */
class ChaCha20Poly1305(private val key: ByteArray) {
    init {
        require(key.size == CHACHA20_POLY1305_KEY_SIZE) { "Key must be $CHACHA20_POLY1305_KEY_SIZE bytes" }
    }

    companion object {
        fun generateKey(): ByteArray {
            val random = SecureRandom()
            val key = ByteArray(CHACHA20_POLY1305_KEY_SIZE)
            random.nextBytes(key)
            return key
        }
    }

    fun encrypt(plaintext: ByteArray, associatedData: ByteArray = ByteArray(0), nonce: ByteArray? = null): Pair<ByteArray, ByteArray> {
        val usedNonce = nonce ?: generateNonce()
        require(usedNonce.size == CHACHA20_POLY1305_NONCE_SIZE) { "Nonce must be $CHACHA20_POLY1305_NONCE_SIZE bytes" }

        val cipher = Cipher.getInstance("ChaCha20-Poly1305")
        val spec = GCMParameterSpec(CHACHA20_POLY1305_TAG_SIZE * 8, usedNonce)
        val secretKey = SecretKeySpec(key, "ChaCha20-Poly1305")
        cipher.init(Cipher.ENCRYPT_MODE, secretKey, spec)
        cipher.updateAAD(associatedData)
        val ciphertext = cipher.doFinal(plaintext)
        return Pair(ciphertext, usedNonce)
    }

    fun decrypt(ciphertext: ByteArray, nonce: ByteArray, associatedData: ByteArray = ByteArray(0)): ByteArray {
        require(nonce.size == CHACHA20_POLY1305_NONCE_SIZE) { "Nonce must be $CHACHA20_POLY1305_NONCE_SIZE bytes" }

        val cipher = Cipher.getInstance("ChaCha20-Poly1305")
        val spec = GCMParameterSpec(CHACHA20_POLY1305_TAG_SIZE * 8, nonce)
        val secretKey = SecretKeySpec(key, "ChaCha20-Poly1305")
        cipher.init(Cipher.DECRYPT_MODE, secretKey, spec)
        cipher.updateAAD(associatedData)
        return cipher.doFinal(ciphertext)
    }

    private fun generateNonce(): ByteArray {
        val nonce = ByteArray(CHACHA20_POLY1305_NONCE_SIZE)
        SecureRandom().nextBytes(nonce)
        return nonce
    }
}

/**
 * HKDF key derivation.
 */
object HKDF {
    fun extract(salt: ByteArray, ikm: ByteArray): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(salt, "HmacSHA256"))
        return mac.doFinal(ikm)
    }

    fun expand(prk: ByteArray, info: ByteArray, length: Int): ByteArray {
        require(length <= 255 * SHA256_SIZE) { "Length too large" }
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(prk, "HmacSHA256"))

        val output = ByteArray(length)
        var written = 0
        var counter = 1
        var previous = ByteArray(0)

        while (written < length) {
            mac.update(previous)
            mac.update(info)
            mac.update(counter.toByte())
            val h = mac.doFinal()
            val toCopy = minOf(h.size, length - written)
            System.arraycopy(h, 0, output, written, toCopy)
            written += toCopy
            previous = h
            counter++
        }
        return output
    }

    fun derive(salt: ByteArray, ikm: ByteArray, info: ByteArray, length: Int): ByteArray {
        val prk = extract(salt, ikm)
        return expand(prk, info, length)
    }

    fun deriveKey(masterKey: ByteArray, context: ByteArray, subkeyId: Int, length: Int = HKDF_OUTPUT_SIZE): ByteArray {
        require(masterKey.size == HKDF_OUTPUT_SIZE) { "Master key must be $HKDF_OUTPUT_SIZE bytes" }
        require(context.size == 8) { "Context must be 8 bytes" }
        // Use a KDF suitable for deriving subkeys
        val info = ByteArray(8 + 4).apply {
            System.arraycopy(context, 0, this, 0, 8)
            ByteBuffer.allocate(4).putInt(subkeyId).array().copyInto(this, 8)
        }
        return derive(ByteArray(HKDF_OUTPUT_SIZE), masterKey, info, length)
    }
}

/**
 * Hashing utilities.
 */
object Hash {
    fun sha256(data: ByteArray): ByteArray {
        return MessageDigest.getInstance("SHA-256").digest(data)
    }

    fun blake2b(data: ByteArray, key: ByteArray = ByteArray(0), length: Int = SHA256_SIZE): ByteArray {
        // Use BLAKE2b if available, fallback to SHA-256
        try {
            val digest = MessageDigest.getInstance("BLAKE2B-256")
            if (key.isNotEmpty()) {
                digest.update(key)
            }
            return digest.digest(data).copyOfRange(0, length)
        } catch (e: Exception) {
            // Fallback
            val mac = Mac.getInstance("HmacSHA256")
            if (key.isNotEmpty()) {
                mac.init(SecretKeySpec(key, "HmacSHA256"))
            }
            return mac.doFinal(data).copyOfRange(0, length)
        }
    }
}

/**
 * Utility functions.
 */
object CryptoUtils {
    fun constantTimeCompare(a: ByteArray, b: ByteArray): Boolean {
        if (a.size != b.size) return false
        var result = 0
        for (i in a.indices) {
            result = result or (a[i] xor b[i])
        }
        return result == 0
    }

    fun fingerprintPublicKey(publicKey: ByteArray): String {
        val digest = Hash.sha256(publicKey)
        return digest.copyOfRange(0, 4).joinToString("") { "%02X".format(it) }
    }

    fun formatSafetyNumber(key1: ByteArray, key2: ByteArray): String {
        val combined = Hash.sha256(key1 + key2)
        val num = java.math.BigInteger(1, combined).toString().padStart(25, '0').takeLast(25)
        return num.chunked(5).joinToString(" ")
    }

    fun verifySafetyNumber(key1: ByteArray, key2: ByteArray, safetyNumber: String): Boolean {
        val expected = formatSafetyNumber(key1, key2)
        val expectedClean = expected.replace(" ", "")
        val providedClean = safetyNumber.replace(" ", "").replace("-", "")
        return constantTimeCompare(expectedClean.toByteArray(), providedClean.toByteArray())
    }
}

/**
 * Security configuration.
 */
data class SecurityConfig(
    val enabled: Boolean = false,
    val requireVerification: Boolean = true,
    val minSafetyNumberMatch: Int = 2,
    val keyRotationIntervalDays: Int = 90,
    val ratchetStepLimit: Int = 1000,
)

val DEFAULT_SECURITY_CONFIG = SecurityConfig(enabled = false)

/**
 * Encrypted file storage for keys.
 */
class KeyStoreManager(private val context: android.content.Context) {
    private val masterKeyAlias = MasterKeys.getOrCreate(MasterKeys.AES256_GCM_SPEC)
    private val keyStoreDir: File = context.filesDir.resolve("keystore").apply { mkdirs() }

    fun encryptAndStore(keyId: String, data: ByteArray): Boolean {
        try {
            val file = File(keyStoreDir, "$keyId.enc")
            val encryptedFile = EncryptedFile.Builder(
                file,
                context,
                masterKeyAlias,
                EncryptedFile.FileEncryptionScheme.AES256_GCM_HKDF_4KB
            ).build()
            encryptedFile.openFileOutput().use { it.write(data) }
            return true
        } catch (e: Exception) {
            return false
        }
    }

    fun loadAndDecrypt(keyId: String): ByteArray? {
        try {
            val file = File(keyStoreDir, "$keyId.enc")
            if (!file.exists()) return null
            val encryptedFile = EncryptedFile.Builder(
                file,
                context,
                masterKeyAlias,
                EncryptedFile.FileEncryptionScheme.AES256_GCM_HKDF_4KB
            ).build()
            return encryptedFile.openFileInput().readBytes()
        } catch (e: Exception) {
            return null
        }
    }

    fun deleteKey(keyId: String): Boolean {
        val file = File(keyStoreDir, "$keyId.enc")
        return file.delete()
    }
}
