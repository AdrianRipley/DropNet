// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import org.dropnet.core.LocalIdentity
import java.io.EOFException
import java.io.File
import java.security.KeyStore
import javax.crypto.AEADBadTagException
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

    private class InvalidFile : java.io.IOException()

    /** Missing keys or repeated file damage. Recovery requires confirmation and a new code. */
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
        val exists = file.exists()
        val wrapped = keyStore.containsAlias(ALIAS)
        val key = if (wrapped) checkNotNull(keyStore.getKey(ALIAS, null) as? SecretKey) else null
        if (exists && key != null) {
            val previous = readTwice { unwrap(key, file) }
            if (previous != null) {
                check(!replaceLost) { "the identity is readable again" }
                return record(previous)
            }
        }
        // A first start cut short leaves a wrapping key and nothing else: no file, no record and no history.
        val unfinished = wrapped && !exists && recorded == null &&
            listOf("dropnet4.sqlite", "dropnet.sqlite", "dropnet-old.sqlite").none { context.getDatabasePath(it).exists() }
        if (!replaceLost && !unfinished && (exists || recorded != null || wrapped)) throw Lost()
        // Never pair old ciphertext with a new alias. A damaged file with its own key stays until atomic rename.
        if (exists && key == null) check(file.delete()) { "cannot remove the lost identity" }
        val wrapping = key ?: generateKey()
        val identity = LocalIdentity.generate()
        val secret = identity.export()
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, wrapping) // Keystore generates a fresh random IV.
            cipher.updateAAD(AAD)
            val ct = cipher.doFinal(secret)
            val iv = cipher.iv
            require(iv.size == 12)
            val tmp = File(context.noBackupFilesDir, "$FILE.tmp")
            tmp.outputStream().use { out ->
                out.write(MAGIC); out.write(iv); out.write(ct)
                out.fd.sync()
            }
            // From here a restart can record the new fingerprint even if the final preference write was interrupted.
            if (replaceLost) check(prefs.edit().remove("identityFingerprint").commit())
            check(tmp.renameTo(file)) { "cannot save the identity" }
            // Best effort: the identity is already saved, so a file system that cannot sync a directory must not disable it.
            runCatching {
                val directory = android.system.Os.open(context.noBackupFilesDir.path, android.system.OsConstants.O_RDONLY, 0)
                try { android.system.Os.fsync(directory) } finally { android.system.Os.close(directory) }
            }
        } finally { secret.fill(0) }
        // Read back once so a broken Keystore is detected now, not on first receive.
        return record(unwrap(wrapping, file).also { check(it.public == identity.public) })
    }

    /** Null only on two definite failures. Temporary I/O or provider errors never authorise replacement. */
    internal fun <T : Any> readTwice(read: () -> T): T? {
        var damaged = false
        repeat(2) { attempt ->
            try { return read() } catch (failure: Exception) {
                val permanent = failure is EOFException || failure is InvalidFile || failure is AEADBadTagException
                if (attempt == 1 && !(damaged && permanent)) throw failure
                damaged = permanent
            }
        }
        return null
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
            if (it.read() != -1 || !blob.copyOfRange(0, 4).contentEquals(MAGIC)) throw InvalidFile()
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
