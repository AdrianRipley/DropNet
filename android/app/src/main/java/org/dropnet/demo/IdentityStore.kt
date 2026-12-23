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

    class Lost : IllegalStateException("Le chiavi dell’identità non sono più disponibili su questo telefono. Puoi creare una nuova identità e farla verificare ai contatti.")

    @Synchronized
    fun loadOrCreate(context: Context, replaceLost: Boolean = false): LocalIdentity {
        val prefs = context.getSharedPreferences("node", Context.MODE_PRIVATE)
        val recorded = prefs.getString("identityFingerprint", null)
        fun record(identity: LocalIdentity): LocalIdentity {
            val fingerprint = identity.public.fingerprint.joinToString("") { "%02x".format(it) }
            if (recorded != fingerprint) {
                check(recorded == null || replaceLost) { "L’impronta dell’identità è diversa da quella salvata" }
                check(prefs.edit().putString("identityFingerprint", fingerprint).commit()) { "Impossibile salvare l’impronta" }
            }
            return identity
        }
        val file = File(context.noBackupFilesDir, FILE)
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        // Without its wrapping key the file can never be opened again: same as a missing file. Checked again
        // when the user confirms, so a Keystore that was only temporarily unavailable replaces nothing.
        val readable = file.exists() && keyStore.containsAlias(ALIAS)
        if (replaceLost) {
            check(!readable) { "L’identità non risulta persa" }
            // Forgotten first: if this stops halfway, the old fingerprint must not refuse the new identity.
            check(prefs.edit().remove("identityFingerprint").commit()) { "Impossibile aggiornare l’impronta" }
        } else if (!readable && (file.exists() || recorded != null)) throw Lost()
        if (readable) {
            val key = keyStore.getKey(ALIAS, null) as? SecretKey
                ?: throw IllegalStateException("Chiave di cifratura dell'identità assente")
            return record(unwrap(key, file.readBytes()))
        }
        // A new key cannot open the old file: left there, it would look readable if saving the new one failed.
        val key = (keyStore.getKey(ALIAS, null) as? SecretKey) ?: generateKey().also { file.delete() }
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
            // Best effort: the identity is already saved, so a file system that cannot sync a directory must not disable it.
            runCatching {
                val directory = android.system.Os.open(context.noBackupFilesDir.path, android.system.OsConstants.O_RDONLY, 0)
                try { android.system.Os.fsync(directory) } finally { android.system.Os.close(directory) }
            }
        } finally { secret.fill(0) }
        // Read back once so a broken Keystore is detected now, not on first receive.
        return record(unwrap(key, file.readBytes()).also { check(it.public == identity.public) })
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
