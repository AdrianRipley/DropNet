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
    private const val FILE_BYTES = 4 + 12 + 64 + 16
    private val MAGIC = byteArrayOf('D'.code.toByte(), 'N'.code.toByte(), 'I'.code.toByte(), 1)
    private val AAD = "DropNet/identity/1".toByteArray(Charsets.US_ASCII)

    /** The keys are gone for good; the user may confirm a new identity, which contacts have to verify again. */
    class Lost : IllegalStateException("identity lost")

    @Synchronized
    fun loadOrCreate(context: Context, replaceLost: Boolean = false): LocalIdentity {
        val prefs = context.getSharedPreferences("node", Context.MODE_PRIVATE)
        val recorded = prefs.getString("identityFingerprint", null)
        fun record(identity: LocalIdentity): LocalIdentity {
            val fingerprint = identity.public.fingerprint.joinToString("") { "%02x".format(it) }
            if (recorded != fingerprint) {
                check(recorded == null || replaceLost) { "the fingerprint differs from the recorded one" }
                check(prefs.edit().putString("identityFingerprint", fingerprint).commit()) { "cannot record the fingerprint" }
            }
            return identity
        }
        val file = File(context.noBackupFilesDir, FILE)
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        // Without its wrapping key the file can never be opened again: same as a missing file. Checked again
        // when the user confirms, so a Keystore that was only temporarily unavailable replaces nothing.
        val readable = file.exists() && keyStore.containsAlias(ALIAS)
        if (replaceLost) {
            check(!readable) { "the identity is not lost" }
            // Forgotten first: if this stops halfway, the old fingerprint must not refuse the new identity.
            check(prefs.edit().remove("identityFingerprint").commit()) { "cannot forget the fingerprint" }
        } else if (!readable && (file.exists() || recorded != null)) throw Lost()
        if (readable) {
            val key = keyStore.getKey(ALIAS, null) as? SecretKey
                ?: throw IllegalStateException("wrapping key missing")
            return record(unwrap(key, file))
        }
        // Never create a new alias beside old ciphertext, even if replacement fails halfway.
        check(!file.exists() || replaceLost && file.delete()) { "cannot remove the lost identity" }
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
            check(tmp.renameTo(file)) { "cannot save the identity" }
            // Best effort: the identity is already saved, so a file system that cannot sync a directory must not disable it.
            runCatching {
                val directory = android.system.Os.open(context.noBackupFilesDir.path, android.system.OsConstants.O_RDONLY, 0)
                try { android.system.Os.fsync(directory) } finally { android.system.Os.close(directory) }
            }
        } finally { secret.fill(0) }
        // Read back once so a broken Keystore is detected now, not on first receive.
        return record(unwrap(key, file).also { check(it.public == identity.public) })
    }

    @Synchronized
    internal fun erase(context: Context) {
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(ALIAS)
        for (name in listOf(FILE, "$FILE.tmp")) {
            val file = File(context.noBackupFilesDir, name)
            check(!file.exists() || file.delete())
        }
    }

    private fun unwrap(key: SecretKey, file: File): LocalIdentity {
        val blob = ByteArray(FILE_BYTES)
        file.inputStream().use {
            java.io.DataInputStream(it).readFully(blob)
            require(it.read() == -1 && blob.copyOfRange(0, 4).contentEquals(MAGIC)) { "damaged identity file" }
        }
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
