// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.demo

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import org.dropnet.core.KeyVault
import java.io.File
import java.security.KeyStore
import java.security.MessageDigest
import java.util.Base64
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** One wrapping key per secret. A restored file cannot be opened after key deletion. */
class AndroidVault(context: Context) : KeyVault {
    private val directory = context.noBackupFilesDir
    private val keys by lazy { KeyStore.getInstance("AndroidKeyStore").apply { load(null) } }

    private fun alias(name: String): String = PREFIX + Base64.getUrlEncoder().withoutPadding()
        .encodeToString(MessageDigest.getInstance("SHA-256").digest(name.toByteArray()))

    override fun save(name: String, secret: ByteArray) {
        require(secret.size == 32)
        val alias = alias(name)
        val file = AtomicFile(File(directory, alias))
        val key = keys.getKey(alias, null) as? SecretKey ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build())
            generateKey()
        }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key)
        cipher.updateAAD(alias.toByteArray())
        val encrypted = cipher.doFinal(secret)
        check(cipher.iv.size == 12)
        val output = file.startWrite()
        try {
            output.write(cipher.iv)
            output.write(encrypted)
            output.fd.sync()
            file.finishWrite(output)
        } catch (failure: Exception) {
            file.failWrite(output)
            throw failure
        }
        val saved = checkNotNull(load(name))
        try { check(saved.contentEquals(secret)) } finally { saved.fill(0) }
    }

    override fun load(name: String): ByteArray? {
        val alias = alias(name)
        val file = AtomicFile(File(directory, alias))
        if (!file.baseFile.exists() && !File(directory, "$alias.bak").exists()) return null
        val key = keys.getKey(alias, null) as? SecretKey ?: return null
        val blob = ByteArray(12 + 32 + 16)
        file.openRead().use {
            try { java.io.DataInputStream(it).readFully(blob) } catch (_: java.io.EOFException) { return null }
            if (it.read() != -1) return null
        }
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob, 0, 12))
            cipher.updateAAD(alias.toByteArray())
            cipher.doFinal(blob, 12, blob.size - 12)
        } catch (_: AEADBadTagException) { null } catch (_: KeyPermanentlyInvalidatedException) { null }
    }

    override fun delete(name: String) {
        val alias = alias(name)
        keys.deleteEntry(alias)
        val file = AtomicFile(File(directory, alias))
        file.delete()
        check(!file.baseFile.exists() && !File(directory, "$alias.bak").exists() && !File(directory, "$alias.new").exists())
    }

    internal fun erase() {
        keys.aliases().toList().filter { it.startsWith(PREFIX) }.forEach { keys.deleteEntry(it) }
        checkNotNull(directory.listFiles()).filter { it.name.startsWith(PREFIX) }.forEach { check(it.delete()) }
    }

    private companion object { const val PREFIX = "dropnet_receive_v4_" }
}
