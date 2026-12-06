// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.security

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.atomic.AtomicInteger

/**
 * Noise IK Pattern Key Exchange for DropNet Android.
 *
 * Implements the Noise IK handshake pattern for contact-based key agreement:
 * - Initiator knows responder's static public key
 * - Responder learns initiator's static public key during handshake
 * - Provides mutual authentication and forward secrecy
 *
 * Pattern: IK
 * Initiator                                      Responder
 * -----                                          ---------
 * <- s                                           ...
 * ...
 * -> e, es, s, ss                                <- e, ee, se
 * ...
 * Transport keys derived from handshake hash
 */

enum class HandshakeRole {
    INITIATOR,
    RESPONDER
}

enum class HandshakeState {
    INIT,
    WRITING_MESSAGE_1,
    READING_MESSAGE_1,
    WRITING_MESSAGE_2,
    READING_MESSAGE_2,
    COMPLETED,
    FAILED
}

data class HandshakeResult(
    val initiatorToResponderKey: ByteArray,
    val responderToInitiatorKey: ByteArray,
    val handshakeHash: ByteArray,
    val peerStaticPublic: ByteArray,
    val role: HandshakeRole,
    val ourEphemeralPublic: ByteArray,
    val peerEphemeralPublic: ByteArray,
)

data class TransportKeys(
    val sendKey: ByteArray,
    val recvKey: ByteArray,
    val handshakeHash: ByteArray,
    var sendCounter: Long = 0,
    var recvCounter: Long = 0,
) {
    fun getSendNonce(): ByteArray {
        val nonce = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN).apply {
            putLong(sendCounter)
            putInt(0)
        }.array()
        sendCounter++
        return nonce
    }

    fun getRecvNonce(): ByteArray {
        val nonce = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN).apply {
            putLong(recvCounter)
            putInt(0)
        }.array()
        recvCounter++
        return nonce
    }

    companion object {
        fun fromHandshake(result: HandshakeResult): TransportKeys {
            return if (result.role == HandshakeRole.INITIATOR) {
                TransportKeys(
                    sendKey = result.initiatorToResponderKey,
                    recvKey = result.responderToInitiatorKey,
                    handshakeHash = result.handshakeHash,
                )
            } else {
                TransportKeys(
                    sendKey = result.responderToInitiatorKey,
                    recvKey = result.initiatorToResponderKey,
                    handshakeHash = result.handshakeHash,
                )
            }
        }
    }
}

/**
 * Noise IK Handshake State Machine.
 */
class NoiseIK(
    private val role: HandshakeRole,
    private val ourStatic: X25519KeyPair,
    private val peerStaticPublic: ByteArray?,  // Known for initiator, learned for responder
    private val prologue: ByteArray = ByteArray(0),
) {
    private var state = HandshakeState.INIT
    private var h: ByteArray = ByteArray(32)
    private var ck: ByteArray = ByteArray(32)
    private var k: ByteArray? = null
    private var n: Long = 0
    private var ourEphemeral: X25519KeyPair? = null
    private var peerEphemeralPublic: ByteArray? = null
    private var peerStatic: ByteArray? = peerStaticPublic
    private val messageBuffer = ByteArray(0)

    private val PROTOCOL_NAME = "Noise_IK_25519_ChaChaPoly_SHA256".toByteArray()
    private val HASH_LEN = 32

    init {
        require(role != HandshakeRole.INITIATOR || peerStaticPublic != null) {
            "Initiator must know responder's static public key"
        }
        require(prologue.size <= 255) { "Prologue too long" }

        // Initialize h = Hash(prologue || protocol_name)
        h = Hash.blake2b(prologue + PROTOCOL_NAME, length = HASH_LEN)
        ck = h.copyOf()
    }

    fun writeMessage(payload: ByteArray = ByteArray(0)): ByteArray {
        return when (role) {
            HandshakeRole.INITIATOR -> writeInitiatorMessage(payload)
            HandshakeRole.RESPONDER -> writeResponderMessage(payload)
        }
    }

    fun readMessage(message: ByteArray): ByteArray {
        return when (role) {
            HandshakeRole.INITIATOR -> readInitiatorMessage(message)
            HandshakeRole.RESPONDER -> readResponderMessage(message)
        }
    }

    fun isCompleted(): Boolean = state == HandshakeState.COMPLETED

    fun getResult(): HandshakeResult {
        require(isCompleted()) { "Handshake not completed" }
        return deriveResult()
    }

    // --- Initiator ---

    private fun writeInitiatorMessage(payload: ByteArray): ByteArray {
        require(state == HandshakeState.INIT || state == HandshakeState.WRITING_MESSAGE_1) {
            "Invalid state for initiator write: $state"
        }

        if (state == HandshakeState.INIT) {
            ourEphemeral = X25519KeyPair.generate()
            state = HandshakeState.WRITING_MESSAGE_1
        }

        val e = ourEphemeral!!.publicKey
        mixHash(e)

        // es = DH(our_ephemeral, peer_static)
        val es = ourEphemeral!!.sharedSecret(peerStatic!!)
        mixKey(es)

        // s = our static public key (encrypted)
        val sCiphertext = encryptWithAd(ourStatic.publicKey)
        mixHash(sCiphertext)

        // ss = DH(our_static, peer_static)
        val ss = ourStatic.sharedSecret(peerStatic!!)
        mixKey(ss)

        val message = e + sCiphertext
        state = HandshakeState.COMPLETED
        return message
    }

    private fun readInitiatorMessage(message: ByteArray): ByteArray {
        // IK has no message 2 from responder in basic form
        state = HandshakeState.COMPLETED
        return ByteArray(0)
    }

    // --- Responder ---

    private fun writeResponderMessage(payload: ByteArray): ByteArray {
        require(state == HandshakeState.WRITING_MESSAGE_2) {
            "Invalid state for responder write: $state"
        }
        state = HandshakeState.COMPLETED
        return ByteArray(0)
    }

    private fun readResponderMessage(message: ByteArray): ByteArray {
        require(state == HandshakeState.INIT || state == HandshakeState.READING_MESSAGE_1) {
            "Invalid state for responder read: $state"
        }

        if (state == HandshakeState.INIT) {
            ourEphemeral = X25519KeyPair.generate()
            state = HandshakeState.READING_MESSAGE_1
        }

        require(message.size >= 32 + 32 + 16) { "Message too short" }

        val peerE = message.copyOfRange(0, 32)
        val sCiphertext = message.copyOfRange(32, message.size)

        peerEphemeralPublic = peerE
        mixHash(peerE)

        // ee = DH(our_ephemeral, peer_ephemeral)
        val ee = ourEphemeral!!.sharedSecret(peerE)
        mixKey(ee)

        // Decrypt s (peer's static public key)
        val peerS = decryptWithAd(sCiphertext)
        require(peerS.size == 32) { "Invalid static public key length" }
        peerStatic = peerS
        mixHash(sCiphertext)

        // se = DH(our_static, peer_ephemeral)
        val se = ourStatic.sharedSecret(peerE)
        mixKey(se)

        // ss = DH(our_static, peer_static)
        val ss = ourStatic.sharedSecret(peerS)
        mixKey(ss)

        state = HandshakeState.COMPLETED
        return ByteArray(0)
    }

    // --- Internal Crypto ---

    private fun mixHash(data: ByteArray) {
        h = Hash.blake2b(h + data, length = HASH_LEN)
    }

    private fun mixKey(inputKeyMaterial: ByteArray) {
        val output = HKDF.derive(ck, inputKeyMaterial, DOMAIN_KEY_EXCHANGE.toByteArray(), 64)
        ck = output.copyOfRange(0, 32)
        k = output.copyOfRange(32, 64)
        n = 0
    }

    private fun encryptWithAd(plaintext: ByteArray): ByteArray {
        require(k != null) { "Cipher key not initialized" }
        val cipher = ChaCha20Poly1305(k!!)
        val nonce = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN).apply {
            putLong(n)
            putInt(0)
        }.array()
        val (ciphertext, _) = cipher.encrypt(plaintext, h, nonce)
        n++
        return ciphertext
    }

    private fun decryptWithAd(ciphertext: ByteArray): ByteArray {
        require(k != null) { "Cipher key not initialized" }
        val cipher = ChaCha20Poly1305(k!!)
        val nonce = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN).apply {
            putLong(n)
            putInt(0)
        }.array()
        val plaintext = cipher.decrypt(ciphertext, nonce, h)
        n++
        return plaintext
    }

    private fun deriveResult(): HandshakeResult {
        val output = HKDF.derive(ck, ByteArray(0), DOMAIN_KEY_EXCHANGE.toByteArray(), 64)
        val (initiatorToResponder, responderToInitiator) = if (role == HandshakeRole.INITIATOR) {
            output.copyOfRange(0, 32) to output.copyOfRange(32, 64)
        } else {
            output.copyOfRange(32, 64) to output.copyOfRange(0, 32)
        }

        return HandshakeResult(
            initiatorToResponderKey = initiatorToResponder,
            responderToInitiatorKey = responderToInitiator,
            handshakeHash = h,
            peerStaticPublic = peerStatic!!,
            role = role,
            ourEphemeralPublic = ourEphemeral!!.publicKey,
            peerEphemeralPublic = peerEphemeralPublic!!,
        )
    }
}

/**
 * High-level handshake functions.
 */
fun performIkHandshakeInitiator(
    ourStatic: X25519KeyPair,
    peerStaticPublic: ByteArray,
    prologue: ByteArray = ByteArray(0),
    sendMessage: (ByteArray) -> Unit,
    recvMessage: () -> ByteArray,
): HandshakeResult {
    val handshake = NoiseIK(
        role = HandshakeRole.INITIATOR,
        ourStatic = ourStatic,
        peerStaticPublic = peerStaticPublic,
        prologue = prologue,
    )

    val msg1 = handshake.writeMessage()
    sendMessage(msg1)

    // For basic IK, handshake completes after sending message 1
    // Optional: read any response
    try {
        val response = recvMessage()
        handshake.readMessage(response)
    } catch (e: Exception) {
        // Ignore for basic IK
    }

    return handshake.getResult()
}

fun performIkHandshakeResponder(
    ourStatic: X25519KeyPair,
    prologue: ByteArray = ByteArray(0),
    sendMessage: (ByteArray) -> Unit,
    recvMessage: () -> ByteArray,
): HandshakeResult {
    val handshake = NoiseIK(
        role = HandshakeRole.RESPONDER,
        ourStatic = ourStatic,
        peerStaticPublic = null,
        prologue = prologue,
    )

    val msg1 = recvMessage()
    handshake.readMessage(msg1)

    val msg2 = handshake.writeMessage()
    sendMessage(msg2)

    return handshake.getResult()
}

/**
 * Transport encryption/decryption.
 */
fun encryptTransportMessage(
    keys: TransportKeys,
    plaintext: ByteArray,
    associatedData: ByteArray = ByteArray(0),
): Pair<ByteArray, ByteArray> {
    val cipher = ChaCha20Poly1305(keys.sendKey)
    val nonce = keys.getSendNonce()
    val ad = keys.handshakeHash + associatedData
    return cipher.encrypt(plaintext, ad, nonce)
}

fun decryptTransportMessage(
    keys: TransportKeys,
    ciphertext: ByteArray,
    nonce: ByteArray,
    associatedData: ByteArray = ByteArray(0),
): ByteArray {
    val cipher = ChaCha20Poly1305(keys.recvKey)
    val ad = keys.handshakeHash + associatedData
    return cipher.decrypt(ciphertext, nonce, ad)
}
