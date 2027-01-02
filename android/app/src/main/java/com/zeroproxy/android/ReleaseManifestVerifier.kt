package com.zeroproxy.android

import net.i2p.crypto.eddsa.EdDSAEngine
import net.i2p.crypto.eddsa.EdDSAPublicKey
import net.i2p.crypto.eddsa.spec.EdDSANamedCurveTable
import net.i2p.crypto.eddsa.spec.EdDSAPublicKeySpec
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.Base64

/** 一个受信任的 Ed25519 发布公钥；公钥不是密钥，可随客户端版本更新。 */
data class TrustedReleaseKey(
    val publicKeyBase64: String,
    val validFrom: Long = 0,
    val validUntil: Long? = null,
    val revoked: Boolean = false,
)

data class VerificationResult(val ok: Boolean, val code: String, val message: String)

/** fail-closed 的manifest验签与资产摘要校验， canonicalize 与服务端 release_signing 保持一致。 */
class ReleaseManifestVerifier(
    private val trustedKeys: Map<String, TrustedReleaseKey> = DEFAULT_TRUSTED_KEYS,
) {
    fun verifyManifest(
        manifest: JSONObject,
        now: Long? = null,
        expectedVersion: String? = null,
    ): VerificationResult {
        return try {
            val keyId = manifest.getString("key_id")
            val key = trustedKeys[keyId] ?: return VerificationResult(false, "unknown_key", "unknown release key")
            if (key.revoked) return VerificationResult(false, "key_revoked", "release key is revoked")
            val timestamp = now ?: System.currentTimeMillis() / 1000
            val issued = manifest.getLong("issued_at")
            if (issued <= 0 || issued > timestamp + 86_400) {
                return VerificationResult(false, "issued_invalid", "invalid manifest issue time")
            }
            if (issued < key.validFrom) return VerificationResult(false, "key_not_yet_valid", "release key is not valid yet")
            if (key.validUntil != null && issued > key.validUntil) {
                return VerificationResult(false, "key_expired", "release key has expired")
            }
            val assets = manifest.getJSONObject("assets")
            if (assets.length() == 0) return VerificationResult(false, "manifest_malformed", "manifest has no assets")
            for (name in assetNames(assets)) {
                val info = assets.getJSONObject(name)
                if (!SHA256.matches(info.getString("sha256")) || info.getLong("size") <= 0) {
                    return VerificationResult(false, "manifest_malformed", "invalid asset digest or size")
                }
            }
            val publicBytes = Base64.getDecoder().decode(key.publicKeyBase64)
            val publicKey = EdDSAPublicKey(EdDSAPublicKeySpec(publicBytes, EdDSANamedCurveTable.ED_25519_CURVE_SPEC))
            val signature = Base64.getDecoder().decode(manifest.getString("signature"))
            val engine = EdDSAEngine()
            engine.initVerify(publicKey)
            engine.update(canonicalBytes(manifest))
            if (!engine.verify(signature)) return VerificationResult(false, "bad_signature", "Ed25519 verification failed")
            if (!expectedVersion.isNullOrBlank() && normalizeVersion(manifest.getString("version")) != normalizeVersion(expectedVersion)) {
                return VerificationResult(false, "version_mismatch", "manifest version does not match")
            }
            VerificationResult(true, "ok", "Ed25519 verification passed")
        } catch (error: Exception) {
            VerificationResult(false, "bad_signature", error.message ?: "manifest verification failed")
        }
    }

    fun verifyAsset(
        manifest: JSONObject,
        name: String,
        data: ByteArray,
        now: Long? = null,
        expectedVersion: String? = null,
    ): VerificationResult {
        val manifestResult = verifyManifest(manifest, now, expectedVersion)
        if (!manifestResult.ok) return manifestResult
        val info = manifest.getJSONObject("assets").optJSONObject(name)
            ?: return VerificationResult(false, "asset_missing", "asset is missing from manifest")
        val actualSha = sha256(data)
        if (info.getLong("size") != data.size.toLong() || info.getString("sha256") != actualSha) {
            return VerificationResult(false, "digest_mismatch", "asset SHA-256 or size does not match")
        }
        return VerificationResult(true, "ok", "manifest and asset verification passed")
    }

    fun verifyAssetFile(
        manifest: JSONObject,
        name: String,
        file: File,
        now: Long? = null,
        expectedVersion: String? = null,
    ): VerificationResult {
        val manifestResult = verifyManifest(manifest, now, expectedVersion)
        if (!manifestResult.ok) return manifestResult
        val info = manifest.getJSONObject("assets").optJSONObject(name)
            ?: return VerificationResult(false, "asset_missing", "asset is missing from manifest")
        return try {
            val digest = MessageDigest.getInstance("SHA-256")
            var size = 0L
            file.inputStream().use { input ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                    size += count
                }
            }
            if (info.getLong("size") != size || info.getString("sha256") != hex(digest.digest())) {
                VerificationResult(false, "digest_mismatch", "APK SHA-256 or size does not match")
            } else {
                VerificationResult(true, "ok", "APK verification passed")
            }
        } catch (error: Exception) {
            VerificationResult(false, "asset_read_error", error.message ?: "cannot read APK")
        }
    }

    private fun assetNames(assets: JSONObject): List<String> {
        val names = mutableListOf<String>()
        val keys = assets.keys()
        while (keys.hasNext()) names += keys.next()
        return names
    }

    private fun canonicalBytes(manifest: JSONObject): ByteArray {
        val copy = JSONObject(manifest.toString())
        copy.remove("signature")
        return canonicalize(copy).toByteArray(Charsets.UTF_8)
    }

    private fun canonicalize(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> {
            val names = mutableListOf<String>()
            val keys = value.keys()
            while (keys.hasNext()) names += keys.next()
            names.sorted().joinToString(",", "{", "}") { name ->
                quote(name) + ":" + canonicalize(value.get(name))
            }
        }
        is JSONArray -> (0 until value.length()).joinToString(",", "[", "]") { canonicalize(value.get(it)) }
        is String -> quote(value)
        is Boolean, is Number -> value.toString()
        else -> quote(value.toString())
    }

    private fun quote(value: String): String {
        val out = StringBuilder("\"")
        for (character in value) {
            when (character) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\b' -> out.append("\\b")
                '\u000C' -> out.append("\\f")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                else -> if (character < ' ') {
                    out.append("\\u%04x".format(character.code))
                } else {
                    out.append(character)
                }
            }
        }
        return out.append('"').toString()
    }

    private fun sha256(data: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(data))

    private fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }

    private fun normalizeVersion(value: String): String = value.trim().removePrefix("v").removePrefix("V")

    private companion object {
        val SHA256 = Regex("[a-f0-9]{64}")
        val DEFAULT_TRUSTED_KEYS = mapOf(
            "zp-release-2026-01" to TrustedReleaseKey(
                publicKeyBase64 = "vytpnT+1jLrqzsam5TV8emLQ7HoN/Fcm2jmgrcRqM/A=",
                validFrom = 1798356845,
            ),
        )
    }
}
