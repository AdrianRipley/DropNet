// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import org.dropnet.core.LocalIdentity
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Per-install identity (Ed25519 + X25519 private keys, 64 bytes) wrapped with an Android
 * Keystore AES-256-GCM key that is not bound to user authentication (background receive
 * needs it). Fresh provider-generated IV per write. Stored in noBackupFilesDir; the app
 * also sets allowBackup=false. No rotation: a lost or unreadable file is never silently
 * replaced, because a new key is a new identity that contacts must re-verify.
 * Not verified on physical phones.
 */
object IdentityStore {
    private const val ALIAS = "dropnet_identity_wrap_v1"
    private const val FILE = "identity_v1.bin"
    private val MAGIC = byteArrayOf('D'.code.toByte(), 'N'.code.toByte(), 'I'.code.toByte(), 1)
    private val AAD = "DropNet/identity/1".toByteArray(Charsets.US_ASCII)

    fun loadOrCreate(context: Context): LocalIdentity {
        val file = File(context.noBackupFilesDir, FILE)
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        if (file.exists()) {
            val key = keyStore.getKey(ALIAS, null) as? SecretKey
                ?: throw IllegalStateException("Chiave di cifratura dell'identità assente")
            return unwrap(key, file.readBytes())
        }
        val key = (keyStore.getKey(ALIAS, null) as? SecretKey) ?: generateKey()
        val identity = LocalIdentity.generate()
        val secret = identity.export()
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key) // Keystore generates a fresh random IV.
            cipher.updateAAD(AAD)
            val ct = cipher.doFinal(secret)
            val iv = cipher.iv
            require(iv.size == 12)
            val tmp = File(context.noBackupFilesDir, "$FILE.tmp")
            tmp.outputStream().use { out ->
                out.write(MAGIC); out.write(iv); out.write(ct)
                out.fd.sync()
            }
            check(tmp.renameTo(file)) { "Salvataggio identità non riuscito" }
        } finally { secret.fill(0) }
        // Read back once so a broken Keystore is detected now, not on first receive.
        return unwrap(key, file.readBytes()).also { check(it.public == identity.public) }
    }

    private fun unwrap(key: SecretKey, blob: ByteArray): LocalIdentity {
        require(blob.size == 4 + 12 + 64 + 16 && blob.copyOfRange(0, 4).contentEquals(MAGIC)) { "Identità danneggiata" }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob, 4, 12))
        cipher.updateAAD(AAD)
        val secret = cipher.doFinal(blob, 16, blob.size - 16)
        try { return LocalIdentity.import(secret) } finally { secret.fill(0) }
    }

    private fun generateKey(): SecretKey = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
        init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setRandomizedEncryptionRequired(true)
            .build())
        generateKey()
    }
}
