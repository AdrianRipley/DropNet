// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.security

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.ConcurrentHashMap

/**
 * Identity management for DropNet Android.
 * Provides long-term identity keys, key rotation, and contact identity storage.
 */

enum class IdentityType {
    LONG_TERM,
    EPHEMERAL,
    PRE_KEY,
    ROTATED
}

enum class TrustLevel {
    UNVERIFIED,
    VERIFIED,
    PINNED,
    REVOKED,
    EXPIRED
}

data class IdentityKeyPair(
    val signingKey: Ed25519KeyPair,
    val agreementKey: X25519KeyPair,
    val keyId: String,
    val createdAt: Long,
    val expiresAt: Long? = null,
    val keyType: IdentityType = IdentityType.LONG_TERM,
    val previousKeyId: String? = null,
) {
    val isExpired: Boolean
        get() = expiresAt != null && System.currentTimeMillis() / 1000 > expiresAt!!

    val safetyNumber: String
        get() = CryptoUtils.formatSafetyNumber(signingKey.publicKey, agreementKey.publicKey)

    fun verifySafetyNumber(safetyNumber: String): Boolean {
        return CryptoUtils.verifySafetyNumber(signingKey.publicKey, agreementKey.publicKey, safetyNumber)
    }

    fun sign(message: ByteArray): ByteArray {
        return signingKey.sign(message)
    }

    fun verifySignature(message: ByteArray, signature: ByteArray): Boolean {
        return signingKey.verify(message, signature)
    }

    companion object {
        fun fromCursor(cursor: android.database.Cursor): IdentityKeyPair {
            val signingPrivate = cursor.getBlob(cursor.getColumnIndexOrThrow("signing_private_key"))
            val signingPublic = cursor.getBlob(cursor.getColumnIndexOrThrow("signing_public_key"))
            val agreementPrivate = cursor.getBlob(cursor.getColumnIndexOrThrow("agreement_private_key"))
            val agreementPublic = cursor.getBlob(cursor.getColumnIndexOrThrow("agreement_public_key"))
            val keyId = cursor.getString(cursor.getColumnIndexOrThrow("key_id"))
            val keyType = IdentityType.valueOf(cursor.getString(cursor.getColumnIndexOrThrow("key_type")))
            val createdAt = cursor.getLong(cursor.getColumnIndexOrThrow("created_at"))
            val expiresAt = cursor.getLong(cursor.getColumnIndexOrThrow("expires_at"))
            val previousKeyId = cursor.getString(cursor.getColumnIndexOrThrow("previous_key_id"))

            return IdentityKeyPair(
                signingKey = Ed25519KeyPair(signingPrivate, signingPublic),
                agreementKey = X25519KeyPair(agreementPrivate, agreementPublic),
                keyId = keyId,
                createdAt = createdAt,
                expiresAt = if (expiresAt > 0) expiresAt else null,
                keyType = keyType,
                previousKeyId = previousKeyId,
            )
        }
    }
}

data class ContactIdentity(
    val contactId: String,
    val theirSigningPublic: ByteArray,
    val theirAgreementPublic: ByteArray,
    val keyId: String,
    var trustLevel: TrustLevel = TrustLevel.UNVERIFIED,
    val firstSeen: Long = System.currentTimeMillis() / 1000,
    var lastSeen: Long = System.currentTimeMillis() / 1000,
    var verifiedAt: Long? = null,
    var pinnedAt: Long? = null,
    var safetyNumberVerified: Boolean = false,
    var notes: String = "",
) {
    val safetyNumber: String
        get() = CryptoUtils.formatSafetyNumber(theirSigningPublic, theirAgreementPublic)

    fun updateSeen() {
        lastSeen = System.currentTimeMillis() / 1000
    }

    fun verify(safetyNumber: String): Boolean {
        if (CryptoUtils.verifySafetyNumber(theirSigningPublic, theirAgreementPublic, safetyNumber)) {
            trustLevel = TrustLevel.VERIFIED
            verifiedAt = System.currentTimeMillis() / 1000
            safetyNumberVerified = true
            return true
        }
        return false
    }

    fun pinKey() {
        trustLevel = TrustLevel.PINNED
        pinnedAt = System.currentTimeMillis() / 1000
    }

    fun revoke() {
        trustLevel = TrustLevel.REVOKED
    }

    companion object {
        fun fromCursor(cursor: android.database.Cursor): ContactIdentity {
            val contactId = cursor.getString(cursor.getColumnIndexOrThrow("contact_id"))
            val theirSigningPublic = cursor.getBlob(cursor.getColumnIndexOrThrow("their_signing_public"))
            val theirAgreementPublic = cursor.getBlob(cursor.getColumnIndexOrThrow("their_agreement_public"))
            val keyId = cursor.getString(cursor.getColumnIndexOrThrow("key_id"))
            val trustLevel = TrustLevel.valueOf(cursor.getString(cursor.getColumnIndexOrThrow("trust_level")))
            val firstSeen = cursor.getLong(cursor.getColumnIndexOrThrow("first_seen"))
            val lastSeen = cursor.getLong(cursor.getColumnIndexOrThrow("last_seen"))
            val verifiedAt = cursor.getLong(cursor.getColumnIndexOrThrow("verified_at"))
            val pinnedAt = cursor.getLong(cursor.getColumnIndexOrThrow("pinned_at"))
            val safetyNumberVerified = cursor.getInt(cursor.getColumnIndexOrThrow("safety_number_verified")) == 1
            val notes = cursor.getString(cursor.getColumnIndexOrThrow("notes"))

            return ContactIdentity(
                contactId = contactId,
                theirSigningPublic = theirSigningPublic,
                theirAgreementPublic = theirAgreementPublic,
                keyId = keyId,
                trustLevel = trustLevel,
                firstSeen = firstSeen,
                lastSeen = lastSeen,
                verifiedAt = if (verifiedAt > 0) verifiedAt else null,
                pinnedAt = if (pinnedAt > 0) pinnedAt else null,
                safetyNumberVerified = safetyNumberVerified,
                notes = notes,
            )
        }
    }
}

/**
 * SQLite database helper for identity storage.
 */
class IdentityDatabaseHelper(context: Context) : SQLiteOpenHelper(
    context, "dropnet_identity.db", null, 1
) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("""
            CREATE TABLE local_identity (
                key_id TEXT PRIMARY KEY,
                signing_private_key BLOB NOT NULL,
                signing_public_key BLOB NOT NULL,
                agreement_private_key BLOB NOT NULL,
                agreement_public_key BLOB NOT NULL,
                key_type TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER,
                previous_key_id TEXT,
                is_active INTEGER NOT NULL DEFAULT 1
            )
        """)

        db.execSQL("""
            CREATE TABLE contact_identities (
                contact_id TEXT PRIMARY KEY,
                their_signing_public BLOB NOT NULL,
                their_agreement_public BLOB NOT NULL,
                key_id TEXT NOT NULL,
                trust_level TEXT NOT NULL,
                first_seen INTEGER NOT NULL,
                last_seen INTEGER NOT NULL,
                verified_at INTEGER,
                pinned_at INTEGER,
                safety_number_verified INTEGER NOT NULL DEFAULT 0,
                notes TEXT DEFAULT '',
                FOREIGN KEY (key_id) REFERENCES local_identity(key_id)
            )
        """)

        db.execSQL("CREATE INDEX idx_contact_key_id ON contact_identities(key_id)")
        db.execSQL("CREATE INDEX idx_contact_trust ON contact_identities(trust_level)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        // Handle migrations
    }
}

/**
 * Persistent storage for local identity and contact identities.
 */
class IdentityStore(private val dbHelper: IdentityDatabaseHelper) {
    private val TAG = "IdentityStore"

    fun generateIdentity(
        keyType: IdentityType = IdentityType.LONG_TERM,
        expiresInDays: Int? = null,
        previousKeyId: String? = null,
    ): IdentityKeyPair {
        val signingKey = Ed25519KeyPair.generate()
        val agreementKey = X25519KeyPair.generate()

        val keyId = Hash.sha256(signingKey.publicKey).copyOfRange(0, 8).joinToString("") { "%02X".format(it) }
        val createdAt = System.currentTimeMillis() / 1000
        val expiresAt = expiresInDays?.let { createdAt + it * 86400L }

        val identity = IdentityKeyPair(
            signingKey = signingKey,
            agreementKey = agreementKey,
            keyId = keyId,
            createdAt = createdAt,
            expiresAt = expiresAt,
            keyType = keyType,
            previousKeyId = previousKeyId,
        )

        storeLocalIdentity(identity)
        return identity
    }

    private fun storeLocalIdentity(identity: IdentityKeyPair) {
        val db = dbHelper.writableDatabase
        db.execSQL("""
            INSERT INTO local_identity
            (key_id, signing_private_key, signing_public_key, agreement_private_key,
             agreement_public_key, key_type, created_at, expires_at, previous_key_id, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, arrayOf(
            identity.keyId,
            identity.signingKey.privateKey,
            identity.signingKey.publicKey,
            identity.agreementKey.privateKey,
            identity.agreementKey.publicKey,
            identity.keyType.name,
            identity.createdAt,
            identity.expiresAt ?: 0,
            identity.previousKeyId ?: "",
        ))
    }

    fun getActiveIdentity(): IdentityKeyPair? {
        val db = dbHelper.readableDatabase
        val cursor = db.rawQuery("""
            SELECT * FROM local_identity
            WHERE is_active = 1 AND key_type = ?
            ORDER BY created_at DESC LIMIT 1
        """, arrayOf(IdentityType.LONG_TERM.name))

        return try {
            if (cursor.moveToFirst()) {
                IdentityKeyPair.fromCursor(cursor)
            } else null
        } finally {
            cursor.close()
        }
    }

    fun getIdentity(keyId: String): IdentityKeyPair? {
        val db = dbHelper.readableDatabase
        val cursor = db.rawQuery("SELECT * FROM local_identity WHERE key_id = ?", arrayOf(keyId))
        return try {
            if (cursor.moveToFirst()) IdentityKeyPair.fromCursor(cursor) else null
        } finally {
            cursor.close()
        }
    }

    fun getAllIdentities(): List<IdentityKeyPair> {
        val db = dbHelper.readableDatabase
        val cursor = db.rawQuery("SELECT * FROM local_identity ORDER BY created_at DESC", null)
        return try {
            val list = mutableListOf<IdentityKeyPair>()
            while (cursor.moveToNext()) {
                list.add(IdentityKeyPair.fromCursor(cursor))
            }
            list
        } finally {
            cursor.close()
        }
    }

    fun rotateIdentity(expiresInDays: Int = 90): IdentityKeyPair {
        val oldIdentity = getActiveIdentity() ?: throw IllegalStateException("No active identity to rotate from")

        val db = dbHelper.writableDatabase
        db.execSQL("UPDATE local_identity SET is_active = 0 WHERE key_id = ?", arrayOf(oldIdentity.keyId))

        return generateIdentity(
            keyType = IdentityType.LONG_TERM,
            expiresInDays = expiresInDays,
            previousKeyId = oldIdentity.keyId,
        )
    }

    fun deactivateIdentity(keyId: String): Boolean {
        val db = dbHelper.writableDatabase
        val count = db.execSQL("UPDATE local_identity SET is_active = 0 WHERE key_id = ?", arrayOf(keyId))
        return count > 0
    }

    // --- Contact Identity Management ---

    fun addContact(
        contactId: String,
        theirSigningPublic: ByteArray,
        theirAgreementPublic: ByteArray,
        trustLevel: TrustLevel = TrustLevel.UNVERIFIED,
        notes: String = "",
    ): ContactIdentity {
        val keyId = Hash.sha256(theirSigningPublic).copyOfRange(0, 8).joinToString("") { "%02X".format(it) }
        val now = System.currentTimeMillis() / 1000

        val db = dbHelper.writableDatabase
        val existing = db.rawQuery("SELECT contact_id FROM contact_identities WHERE contact_id = ?", arrayOf(contactId)).use { cursor ->
            cursor.moveToFirst()
        }

        if (existing) {
            db.execSQL("""
                UPDATE contact_identities SET
                    their_signing_public = ?, their_agreement_public = ?,
                    key_id = ?, trust_level = ?, last_seen = ?, notes = ?
                WHERE contact_id = ?
            """, arrayOf(
                theirSigningPublic, theirAgreementPublic, keyId,
                trustLevel.name, now, notes, contactId,
            ))
        } else {
            db.execSQL("""
                INSERT INTO contact_identities
                (contact_id, their_signing_public, their_agreement_public, key_id,
                 trust_level, first_seen, last_seen, verified_at, pinned_at,
                 safety_number_verified, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0, ?)
            """, arrayOf(
                contactId, theirSigningPublic, theirAgreementPublic, keyId,
                trustLevel.name, now, now, notes,
            ))
        }

        return getContact(contactId)!!
    }

    fun getContact(contactId: String): ContactIdentity? {
        val db = dbHelper.readableDatabase
        val cursor = db.rawQuery("SELECT * FROM contact_identities WHERE contact_id = ?", arrayOf(contactId))
        return try {
            if (cursor.moveToFirst()) ContactIdentity.fromCursor(cursor) else null
        } finally {
            cursor.close()
        }
    }

    fun updateContact(contact: ContactIdentity) {
        val db = dbHelper.writableDatabase
        db.execSQL("""
            UPDATE contact_identities SET
                their_signing_public = ?, their_agreement_public = ?,
                key_id = ?, trust_level = ?, last_seen = ?,
                verified_at = ?, pinned_at = ?,
                safety_number_verified = ?, notes = ?
            WHERE contact_id = ?
        """, arrayOf(
            contact.theirSigningPublic, contact.theirAgreementPublic,
            contact.keyId, contact.trustLevel.name, contact.lastSeen,
            contact.verifiedAt ?: 0, contact.pinnedAt ?: 0,
            if (contact.safetyNumberVerified) 1 else 0, contact.notes,
            contact.contactId,
        ))
    }

    fun listContacts(trustLevel: TrustLevel? = null): List<ContactIdentity> {
        val db = dbHelper.readableDatabase
        val cursor = if (trustLevel != null) {
            db.rawQuery("""
                SELECT * FROM contact_identities
                WHERE trust_level = ?
                ORDER BY last_seen DESC
            """, arrayOf(trustLevel.name))
        } else {
            db.rawQuery("SELECT * FROM contact_identities ORDER BY last_seen DESC", null)
        }

        return try {
            val list = mutableListOf<ContactIdentity>()
            while (cursor.moveToNext()) {
                list.add(ContactIdentity.fromCursor(cursor))
            }
            list
        } finally {
            cursor.close()
        }
    }

    fun removeContact(contactId: String): Boolean {
        val db = dbHelper.writableDatabase
        val count = db.delete("contact_identities", "contact_id = ?", arrayOf(contactId))
        return count > 0
    }

    fun verifyContactSafetyNumber(contactId: String, safetyNumber: String): Boolean {
        val contact = getContact(contactId)
        if (contact == null) return false

        if (contact.verify(safetyNumber)) {
            updateContact(contact)
            return true
        }
        return false
    }

    fun detectKeyRotation(
        contactId: String,
        newSigningPublic: ByteArray,
        newAgreementPublic: ByteArray,
    ): Boolean {
        val contact = getContact(contactId)
        if (contact == null) return false

        if (!CryptoUtils.constantTimeCompare(contact.theirSigningPublic, newSigningPublic) ||
            !CryptoUtils.constantTimeCompare(contact.theirAgreementPublic, newAgreementPublic)) {
            contact.trustLevel = TrustLevel.UNVERIFIED
            contact.safetyNumberVerified = false
            contact.theirSigningPublic = newSigningPublic
            contact.theirAgreementPublic = newAgreementPublic
            contact.keyId = Hash.sha256(newSigningPublic).copyOfRange(0, 8).joinToString("") { "%02X".format(it) }
            contact.updateSeen()
            updateContact(contact)
            return true
        }
        return false
    }
}

/**
 * High-level identity management for DropNet Android.
 */
class IdentityManager(
    private val context: Context,
    private val config: Map<String, Any> = emptyMap(),
) {
    private val TAG = "IdentityManager"
    private val dbHelper = IdentityDatabaseHelper(context)
    private val store = IdentityStore(dbHelper)

    private val rotationIntervalDays = config["rotation_interval_days"] as? Int ?: 90
    private val requireVerification = config["require_verification"] as? Boolean ?: true

    fun initialize(): IdentityKeyPair {
        val identity = store.getActiveIdentity() ?: store.generateIdentity(
            keyType = IdentityType.LONG_TERM,
            expiresInDays = rotationIntervalDays,
        )
        if (identity.isExpired) {
            return rotateIdentity()
        }
        return identity
    }

    fun getIdentity(): IdentityKeyPair? = store.getActiveIdentity()

    fun rotateIdentity(): IdentityKeyPair = store.rotateIdentity(expiresInDays = rotationIntervalDays)

    fun getMySafetyNumber(): String? = getIdentity()?.safetyNumber

    fun addContact(
        contactId: String,
        theirSigningPublic: ByteArray,
        theirAgreementPublic: ByteArray,
        notes: String = "",
    ): ContactIdentity = store.addContact(contactId, theirSigningPublic, theirAgreementPublic, TrustLevel.UNVERIFIED, notes)

    fun getContact(contactId: String): ContactIdentity? = store.getContact(contactId)

    fun verifyContact(contactId: String, safetyNumber: String): Boolean = store.verifyContactSafetyNumber(contactId, safetyNumber)

    fun listContacts(trustLevel: TrustLevel? = null): List<ContactIdentity> = store.listContacts(trustLevel)

    fun removeContact(contactId: String): Boolean = store.removeContact(contactId)

    fun performHandshakeInitiator(
        contactId: String,
        sendMessage: (ByteArray) -> Unit,
        recvMessage: () -> ByteArray,
        prologue: ByteArray = ByteArray(0),
    ): HandshakeResult? {
        val myIdentity = getIdentity() ?: return null
        val contact = getContact(contactId) ?: return null

        val peerStatic = contact.theirAgreementPublic

        val result = performIkHandshakeInitiator(
            ourStatic = myIdentity.agreementKey,
            peerStaticPublic = peerStatic,
            prologue = prologue,
            sendMessage = sendMessage,
            recvMessage = recvMessage,
        )

        if (!CryptoUtils.constantTimeCompare(result.peerStaticPublic, peerStatic)) {
            throw SecurityException("Peer static key mismatch - possible MITM")
        }

        return result
    }

    fun performHandshakeResponder(
        sendMessage: (ByteArray) -> Unit,
        recvMessage: () -> ByteArray,
        prologue: ByteArray = ByteArray(0),
    ): HandshakeResult? {
        val myIdentity = getIdentity() ?: return null

        return performIkHandshakeResponder(
            ourStatic = myIdentity.agreementKey,
            prologue = prologue,
            sendMessage = sendMessage,
            recvMessage = recvMessage,
        )
    }
}

/**
 * Key rotation verification.
 */
fun verifyRotationChain(
    store: IdentityStore,
    oldKeyId: String,
    newSigningPublic: ByteArray,
    newAgreementPublic: ByteArray,
    signature: ByteArray,
): Boolean {
    val oldIdentity = store.getIdentity(oldKeyId) ?: return false
    val message = newSigningPublic + newAgreementPublic
    return oldIdentity.verifySignature(message, signature)
}

fun createRotationProof(
    oldIdentity: IdentityKeyPair,
    newSigningPublic: ByteArray,
    newAgreementPublic: ByteArray,
): ByteArray {
    val message = newSigningPublic + newAgreementPublic
    return oldIdentity.sign(message)
}
