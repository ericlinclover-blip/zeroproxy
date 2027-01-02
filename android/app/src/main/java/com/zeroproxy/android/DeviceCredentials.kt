package com.zeroproxy.android

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import org.json.JSONObject
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** 设备 identity。secret 只经过 Android Keystore 加密后落盘，不写入 URL 或日志。 */
data class DeviceCredentials(
    val panel: String,
    val deviceId: String,
    val secret: String,
    val insecure: Boolean,
    val revision: String = "",
    val structuralRevision: String = "",
) {
    fun toJson(): String = JSONObject()
        .put("panel", panel)
        .put("device_id", deviceId)
        .put("secret", secret)
        .put("insecure", insecure)
        .put("revision", revision)
        .put("structural_revision", structuralRevision)
        .toString()

    companion object {
        fun fromJson(raw: String): DeviceCredentials {
            val json = JSONObject(raw)
            return DeviceCredentials(
                panel = json.getString("panel"),
                deviceId = json.getString("device_id"),
                secret = json.getString("secret"),
                insecure = json.optBoolean("insecure", false),
                revision = json.optString("revision"),
                structuralRevision = json.optString("structural_revision"),
            )
        }
    }
}

/** AndroidKeyStore AES/GCM 凭据存储；SharedPreferences 只保存密文。 */
class DeviceCredentialStore(context: Context) {
    private val appContext = context.applicationContext
    private val preferences = appContext.getSharedPreferences("zeroproxy_credentials", Context.MODE_PRIVATE)
    private val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    fun save(credentials: DeviceCredentials) {
        val key = encryptionKey()
        val iv = ByteArray(12).also { java.security.SecureRandom().nextBytes(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, iv))
        val encrypted = cipher.doFinal(credentials.toJson().toByteArray(Charsets.UTF_8))
        val payload = Base64.getEncoder().encodeToString(iv + encrypted)
        preferences.edit().putString(STORAGE_KEY, payload).apply()
    }

    fun load(): DeviceCredentials? {
        val payload = preferences.getString(STORAGE_KEY, "") ?: return null
        if (payload.isBlank()) return null
        return try {
            val bytes = Base64.getDecoder().decode(payload)
            require(bytes.size > 12) { "credentials payload is too short" }
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, encryptionKey(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
            val plain = cipher.doFinal(bytes, 12, bytes.size - 12)
            DeviceCredentials.fromJson(plain.toString(Charsets.UTF_8))
        } catch (_: GeneralSecurityException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        } catch (_: org.json.JSONException) {
            null
        }
    }

    fun clear() {
        preferences.edit().remove(STORAGE_KEY).apply()
        runCatching { keyStore.deleteEntry(ALIAS) }
    }

    private fun encryptionKey(): SecretKey {
        val existing = keyStore.getKey(ALIAS, null)
        if (existing is SecretKey) return existing
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(
                ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            ).apply {
                setKeySize(256)
                setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                setUserAuthenticationRequired(false)
            }.build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val ALIAS = "zeroproxy-device-credentials-v1"
        const val STORAGE_KEY = "encrypted_credentials"
    }
}
