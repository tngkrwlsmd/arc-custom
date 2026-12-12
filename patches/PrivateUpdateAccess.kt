package com.danielealbano.androidremotecontrolmcp.services.update

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Same encrypted storage and key alias as previous ARC releases. */
internal object PrivateUpdateAccess {
    private const val ALIAS = "arc_private_update_access_v1"
    private const val TRANSFORM = "AES/GCM/NoPadding"

    private fun file(context: Context) = File(context.noBackupFilesDir, "arc-update-token.enc")

    @Synchronized
    fun exists(context: Context): Boolean {
        val base = file(context)
        return base.exists() || File(base.path + ".bak").exists() || File(base.path + ".new").exists()
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return (store.getKey(ALIAS, null) as? SecretKey) ?: KeyGenerator
            .getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            .apply {
                init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .build())
            }.generateKey()
    }

    @Synchronized
    fun read(context: Context): String? = runCatching {
        val bytes = AtomicFile(file(context)).readFully()
        require(bytes.size in 29..1024)
        val cipher = Cipher.getInstance(TRANSFORM)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
        cipher.doFinal(bytes.copyOfRange(12, bytes.size)).toString(Charsets.UTF_8)
            .takeIf(::validReleaseToken)
    }.getOrNull()

    @Synchronized
    fun save(context: Context, value: String): Boolean = runCatching {
        val token = value.trim()
        require(validReleaseToken(token))
        val cipher = Cipher.getInstance(TRANSFORM)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        require(cipher.iv.size == 12)
        val dest = AtomicFile(file(context))
        val out = dest.startWrite()
        try {
            out.write(cipher.iv + cipher.doFinal(token.toByteArray(Charsets.UTF_8)))
            dest.finishWrite(out)
        } catch (e: Exception) {
            dest.failWrite(out)
            throw e
        }
        true
    }.getOrDefault(false)

    @Synchronized
    fun remove(context: Context): Boolean = runCatching {
        val target = AtomicFile(file(context))
        target.delete()
        check(!exists(context))
        runCatching { KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(ALIAS) }
        true
    }.getOrDefault(false)
}
