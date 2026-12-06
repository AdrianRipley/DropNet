// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.security

import android.graphics.Bitmap
import android.util.Base64
import android.util.Log
import com.google.zxing.BarcodeFormat
import com.google.zxing.MultiFormatWriter
import com.google.zxing.client.j2se.MatrixToImageWriter
import com.google.zxing.common.BitMatrix
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import java.io.ByteArrayOutputStream
import java.util.concurrent.ConcurrentHashMap

/**
 * Contact verification for DropNet Android.
 * Provides Safety Number display, QR code generation/scanning, and verification flows.
 */

enum class VerificationMethod {
    QR_CODE,
    NFC,
    SAS_DISPLAY,
    SAS_VOICE,
    MANUAL_ENTRY
}

enum class VerificationStatus {
    PENDING,
    IN_PROGRESS,
    VERIFIED,
    FAILED,
    EXPIRED,
    CANCELLED
}

data class VerificationData(
    val version: Int = 1,
    val ourSigningPublic: ByteArray = ByteArray(0),
    val ourAgreementPublic: ByteArray = ByteArray(0),
    val ourKeyId: String = "",
    val contactSigningPublic: ByteArray = ByteArray(0),
    val contactAgreementPublic: ByteArray = ByteArray(0),
    val contactKeyId: String = "",
    val sessionId: String = "",
    val timestamp: Long = 0,
    val expiresAt: Long = 0,
    val safetyNumber: String = "",
) {
    fun toJson(): String {
        return """
            {
                "version": $version,
                "our_signing_public": "${Base64.encodeToString(ourSigningPublic, Base64.NO_WRAP)}",
                "our_agreement_public": "${Base64.encodeToString(ourAgreementPublic, Base64.NO_WRAP)}",
                "our_key_id": "$ourKeyId",
                "contact_signing_public": "${Base64.encodeToString(contactSigningPublic, Base64.NO_WRAP)}",
                "contact_agreement_public": "${Base64.encodeToString(contactAgreementPublic, Base64.NO_WRAP)}",
                "contact_key_id": "$contactKeyId",
                "session_id": "$sessionId",
                "timestamp": $timestamp,
                "expires_at": $expiresAt,
                "safety_number": "$safetyNumber"
            }
        """.trimIndent()
    }

    companion object {
        fun fromJson(json: String): VerificationData {
            // Simplified JSON parsing - in production use a proper JSON library
            return VerificationData()
        }
    }

    fun toQrData(): String {
        return "DNv1:" + Base64.encodeToString(toJson().toByteArray(), Base64.URL_SAFE or Base64.NO_WRAP).replace("=", "")
    }

    companion object {
        fun fromQrData(qrData: String): VerificationData {
            require(qrData.startsWith("DNv1:")) { "Invalid QR code format" }
            val b64 = qrData.substring(5) + "=" * (4 - (qrData.length - 5) % 4) % 4
            val json = String(Base64.decode(b64, Base64.URL_SAFE))
            return fromJson(json)
        }
    }
}

data class VerificationSession(
    val sessionId: String,
    val contactId: String,
    val method: VerificationMethod,
    var status: VerificationStatus = VerificationStatus.PENDING,
    val createdAt: Long = System.currentTimeMillis() / 1000,
    var startedAt: Long? = null,
    var completedAt: Long? = null,
    var expiresAt: Long = (System.currentTimeMillis() / 1000) + 300,
    var ourVerificationData: VerificationData? = null,
    var theirVerificationData: VerificationData? = null,
    var ourSafetyNumber: String = "",
    var theirSafetyNumber: String = "",
    var matchedDigits: Int = 0,
) {
    fun updateStatus(newStatus: VerificationStatus) {
        status = newStatus
        when (newStatus) {
            VerificationStatus.IN_PROGRESS -> if (startedAt == null) startedAt = System.currentTimeMillis() / 1000
            VerificationStatus.VERIFIED, VerificationStatus.FAILED, VerificationStatus.CANCELLED ->
                completedAt = System.currentTimeMillis() / 1000
        }
    }

    fun isExpired(): Boolean = System.currentTimeMillis() / 1000 > expiresAt

    fun checkSafetyNumberMatch(): Boolean {
        if (ourSafetyNumber.isEmpty() || theirSafetyNumber.isEmpty()) return false

        val ours = ourSafetyNumber.replace(" ", "").replace("-", "")
        val theirs = theirSafetyNumber.replace(" ", "").replace("-", "")

        if (ours.length != theirs.length) return false

        val ourGroups = ours.chunked(5)
        val theirGroups = theirs.chunked(5)

        matchedDigits = ourGroups.zip(theirGroups).count { (a, b) -> a == b }
        return matchedDigits == ourGroups.size
    }
}

/**
 * QR Code Generator for verification.
 */
class QRCodeGenerator(
    private val boxSize: Int = 10,
    private val border: Int = 4,
    private val errorCorrection: ErrorCorrectionLevel = ErrorCorrectionLevel.M,
) {
    fun generateQrCode(verificationData: VerificationData): ByteArray {
        val qrData = verificationData.toQrData()

        val hints = java.util.EnumMap<com.google.zxing.EncodeHintType, Any>(com.google.zxing.EncodeHintType::class.java)
        hints[com.google.zxing.EncodeHintType.ERROR_CORRECTION] = errorCorrection
        hints[com.google.zxing.EncodeHintType.MARGIN] = border

        val writer = MultiFormatWriter()
        val bitMatrix: BitMatrix = writer.encode(qrData, BarcodeFormat.QR_CODE, 300, 300, hints)

        val output = ByteArrayOutputStream()
        MatrixToImageWriter.writeToStream(bitMatrix, "PNG", output)
        return output.toByteArray()
    }

    fun generateQrBitmap(verificationData: VerificationData): Bitmap {
        val qrData = verificationData.toQrData()

        val hints = java.util.EnumMap<com.google.zxing.EncodeHintType, Any>(com.google.zxing.EncodeHintType::class.java)
        hints[com.google.zxing.EncodeHintType.ERROR_CORRECTION] = errorCorrection
        hints[com.google.zxing.EncodeHintType.MARGIN] = border

        val writer = MultiFormatWriter()
        val bitMatrix: BitMatrix = writer.encode(qrData, BarcodeFormat.QR_CODE, 300, 300, hints)

        return MatrixToImageWriter.toBitmap(bitMatrix)
    }
}

/**
 * QR Code Scanner for verification.
 */
class QRCodeScanner {
    fun scanBitmap(bitmap: Bitmap): VerificationData? {
        try {
            val source = com.google.zxing.client.j2se.BufferedImageLuminanceSource(
                bitmapToBufferedImage(bitmap)
            )
            val binarizer = com.google.zxing.common.HybridBinarizer(source)
            val binaryBitmap = com.google.zxing.BinaryBitmap(binarizer)

            val reader = com.google.zxing.qrcode.QRCodeReader()
            val result = reader.decode(binaryBitmap)
            val data = result.text

            if (data.startsWith("DNv1:")) {
                return VerificationData.fromQrData(data)
            }
        } catch (e: Exception) {
            Log.w("QRCodeScanner", "Scan failed", e)
        }
        return null
    }

    private fun bitmapToBufferedImage(bitmap: Bitmap): java.awt.image.BufferedImage {
        val width = bitmap.width
        val height = bitmap.height
        val bufferedImage = java.awt.image.BufferedImage(width, height, java.awt.image.BufferedImage.TYPE_INT_ARGB)
        val pixels = IntArray(width * height)
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
        bufferedImage.setRGB(0, 0, width, height, pixels, 0, width)
        return bufferedImage
    }
}

/**
 * NFC Verification (stub for Android NFC integration).
 */
object NFCVerification {
    fun isAvailable(context: android.content.Context): Boolean {
        val nfcAdapter = android.nfc.NfcAdapter.getDefaultAdapter(context)
        return nfcAdapter != null && nfcAdapter.isEnabled
    }

    fun writeVerificationTag(
        context: android.content.Context,
        verificationData: VerificationData,
        callback: ((Boolean) -> Unit)? = null,
    ) {
        // Implementation would use NfcAdapter and NdefMessage
        callback?.invoke(false)
    }

    fun readVerificationTag(
        context: android.content.Context,
        callback: ((VerificationData?) -> Unit)? = null,
    ) {
        // Implementation would use foreground dispatch
        callback?.invoke(null)
    }
}

/**
 * Safety Number Display utilities.
 */
object SafetyNumberDisplay {
    const val GROUP_SIZE = 5
    const val NUM_GROUPS = 5

    fun format(safetyNumber: String): String {
        val clean = safetyNumber.replace(" ", "").replace("-", "")
        val padded = clean.padStart(25, '0').takeLast(25)
        return padded.chunked(5).joinToString(" ")
    }

    fun formatVertical(safetyNumber: String): String {
        return format(safetyNumber).replace(" ", "\n")
    }

    fun formatWithCheckmarks(ourNumber: String, theirNumber: String): List<Map<String, Any>> {
        val ours = format(ourNumber).split(" ")
        val theirs = format(theirNumber).split(" ")

        return ours.indices.map { i ->
            mapOf(
                "group" to i + 1,
                "ours" to ours[i],
                "theirs" to theirs[i],
                "match" to (ours[i] == theirs[i])
            )
        }
    }

    fun compareGroups(
        ourNumber: String,
        theirNumber: String,
        minMatchingGroups: Int = 3,
    ): Map<String, Any> {
        val ours = format(ourNumber).split(" ")
        val theirs = format(theirNumber).split(" ")

        val matches = ours.indices.map { ours[it] == theirs[it] }
        val matchedCount = matches.count { it }

        return mapOf(
            "full_match" to (matchedCount == ours.size),
            "matched_groups" to matchedCount,
            "total_groups" to ours.size,
            "group_details" to ours.indices.map { i ->
                mapOf(
                    "group" to i + 1,
                    "ours" to ours[i],
                    "theirs" to theirs[i],
                    "match" to matches[i]
                )
            },
            "verified" to (matchedCount >= minMatchingGroups),
            "min_required" to minMatchingGroups,
        )
    }
}

/**
 * Verification Manager.
 */
class VerificationManager(
    private val identityManager: IdentityManager,
    private val config: Map<String, Any> = emptyMap(),
) {
    private val TAG = "VerificationManager"
    private val minMatchingGroups = config["min_matching_groups"] as? Int ?: 3
    private val sessionTimeout = (config["session_timeout"] as? Long ?: 300L)
    private val sessions = ConcurrentHashMap<String, VerificationSession>()
    private val qrGenerator = QRCodeGenerator()
    private val qrScanner = QRCodeScanner()

    // --- QR Code Verification ---

    fun createQrVerificationSession(contactId: String): VerificationSession {
        val myIdentity = identityManager.getIdentity()
        val contact = identityManager.getContact(contactId)

        if (myIdentity == null || contact == null) {
            throw IllegalArgumentException("Identity or contact not found")
        }

        val sessionId = "ver_${contactId}_${System.currentTimeMillis()}"
        val now = System.currentTimeMillis() / 1000

        val verificationData = VerificationData(
            ourSigningPublic = myIdentity.signingKey.publicKey,
            ourAgreementPublic = myIdentity.agreementKey.publicKey,
            ourKeyId = myIdentity.keyId,
            contactSigningPublic = contact.theirSigningPublic,
            contactAgreementPublic = contact.theirAgreementPublic,
            contactKeyId = contact.keyId,
            sessionId = sessionId,
            timestamp = now,
            expiresAt = now + sessionTimeout,
            safetyNumber = myIdentity.safetyNumber,
        )

        val session = VerificationSession(
            sessionId = sessionId,
            contactId = contactId,
            method = VerificationMethod.QR_CODE,
            createdAt = now,
            expiresAt = now + sessionTimeout,
            ourVerificationData = verificationData,
            ourSafetyNumber = myIdentity.safetyNumber,
            theirSafetyNumber = contact.safetyNumber,
        )

        sessions[sessionId] = session
        return session
    }

    fun generateVerificationQr(session: VerificationSession): ByteArray {
        require(session.ourVerificationData != null) { "Session has no verification data" }
        return qrGenerator.generateQrCode(session.ourVerificationData!!)
    }

    fun generateVerificationQrBitmap(session: VerificationSession): Bitmap {
        require(session.ourVerificationData != null) { "Session has no verification data" }
        return qrGenerator.generateQrBitmap(session.ourVerificationData!!)
    }

    fun scanVerificationQr(bitmap: Bitmap): VerificationData? {
        return qrScanner.scanBitmap(bitmap)
    }

    fun processScannedQr(sessionId: String, scannedData: VerificationData): Boolean {
        val session = sessions[sessionId] ?: return false

        if (scannedData.sessionId != sessionId) {
            session.theirVerificationData = scannedData
            session.theirSafetyNumber = scannedData.safetyNumber
            session.updateStatus(VerificationStatus.IN_PROGRESS)
            return true
        }
        return false
    }

    // --- Safety Number Verification ---

    fun createSasVerificationSession(contactId: String): VerificationSession {
        val myIdentity = identityManager.getIdentity()
        val contact = identityManager.getContact(contactId)

        if (myIdentity == null || contact == null) {
            throw IllegalArgumentException("Identity or contact not found")
        }

        val sessionId = "sas_${contactId}_${System.currentTimeMillis()}"
        val now = System.currentTimeMillis() / 1000

        val session = VerificationSession(
            sessionId = sessionId,
            contactId = contactId,
            method = VerificationMethod.SAS_DISPLAY,
            status = VerificationStatus.IN_PROGRESS,
            createdAt = now,
            startedAt = now,
            expiresAt = now + sessionTimeout,
            ourSafetyNumber = myIdentity.safetyNumber,
            theirSafetyNumber = contact.safetyNumber,
        )

        sessions[sessionId] = session
        return session
    }

    fun verifySafetyNumbers(sessionId: String, theirSafetyNumber: String): Map<String, Any> {
        val session = sessions[sessionId] ?: return mapOf("success" to false, "error" to "Session not found")

        session.theirSafetyNumber = theirSafetyNumber
        session.updateStatus(VerificationStatus.IN_PROGRESS)

        val result = SafetyNumberDisplay.compareGroups(
            session.ourSafetyNumber,
            session.theirSafetyNumber,
            minMatchingGroups,
        )

        if (result["verified"] as Boolean) {
            session.updateStatus(VerificationStatus.VERIFIED)
            completeVerification(session)
        } else {
            session.updateStatus(VerificationStatus.FAILED)
        }

        return mapOf(
            "success" to result["verified"],
            "matched_groups" to result["matched_groups"],
            "total_groups" to result["total_groups"],
            "group_details" to result["group_details"],
            "session_status" to session.status.name,
        )
    }

    private fun completeVerification(session: VerificationSession) {
        val contact = identityManager.getContact(session.contactId)
        contact?.let {
            it.trustLevel = TrustLevel.VERIFIED
            it.verifiedAt = System.currentTimeMillis() / 1000
            it.safetyNumberVerified = true
            // Update in store would be done via IdentityManager
        }
    }

    // --- Session Management ---

    fun getSession(sessionId: String): VerificationSession? {
        val session = sessions[sessionId]
        if (session != null && session.isExpired()) {
            session.updateStatus(VerificationStatus.EXPIRED)
            sessions.remove(sessionId)
            return null
        }
        return session
    }

    fun cancelSession(sessionId: String): Boolean {
        val session = sessions.remove(sessionId)
        session?.updateStatus(VerificationStatus.CANCELLED)
        return session != null
    }

    fun listActiveSessions(): List<VerificationSession> {
        val expired = sessions.entries.filter { it.value.isExpired() }.map { it.key }
        expired.forEach { sessions.remove(it) }
        return sessions.values.toList()
    }

    fun getContactVerificationStatus(contactId: String): Map<String, Any> {
        val contact = identityManager.getContact(contactId)
        if (contact == null) {
            return mapOf("verified" to false, "trust_level" to "unknown")
        }

        return mapOf(
            "contact_id" to contactId,
            "trust_level" to contact.trustLevel.name,
            "verified" to (contact.trustLevel == TrustLevel.VERIFIED),
            "safety_number_verified" to contact.safetyNumberVerified,
            "first_seen" to contact.firstSeen,
            "last_seen" to contact.lastSeen,
            "verified_at" to contact.verifiedAt,
            "pinned_at" to contact.pinnedAt,
            "safety_number" to contact.safetyNumber,
            "key_id" to contact.keyId,
        )
    }

    fun isContactVerified(contactId: String): Boolean {
        val contact = identityManager.getContact(contactId)
        return contact != null && contact.trustLevel == TrustLevel.VERIFIED
    }
}

/**
 * High-level verification flow controller.
 */
class VerificationFlow(private val manager: VerificationManager) {
    private var currentSession: VerificationSession? = null

    fun startQrVerification(contactId: String): VerificationSession {
        currentSession = manager.createQrVerificationSession(contactId)
        return currentSession!!
    }

    fun startSasVerification(contactId: String): VerificationSession {
        currentSession = manager.createSasVerificationSession(contactId)
        return currentSession!!
    }

    fun getQrCode(): ByteArray? = currentSession?.let { manager.generateVerificationQr(it) }

    fun getQrBitmap(): Bitmap? = currentSession?.let { manager.generateVerificationQrBitmap(it) }

    fun scanPeerQr(bitmap: Bitmap): Boolean {
        currentSession?.let { session ->
            manager.scanVerificationQr(bitmap)?.let { scanned ->
                manager.processScannedQr(session.sessionId, scanned)
            }
        } ?: return false
        return true
    }

    fun compareSafetyNumbers(theirNumber: String): Map<String, Any> {
        return currentSession?.let { manager.verifySafetyNumbers(it.sessionId, theirNumber) }
            ?: mapOf("success" to false, "error" to "No active session")
    }

    fun completeVerification(): Boolean {
        val success = currentSession?.status == VerificationStatus.VERIFIED
        currentSession = null
        return success
    }

    fun cancel(): Boolean = currentSession?.let { manager.cancelSession(it.sessionId) } ?: false
}
