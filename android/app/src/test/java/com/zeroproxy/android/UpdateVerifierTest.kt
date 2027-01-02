package com.zeroproxy.android

import org.json.JSONObject
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateVerifierTest {
    private val manifest = JSONObject("""
        {"assets":{"ZeroProxy-test.apk":{"sha256":"1e10ba560383b17472b4cf72fef8f9e76c66815a3e6ae8c5a9b0c5e696b0bdf8","size":9}},"issued_at":1798356845,"key_id":"test","version":"0.1.0","signature":"+5ACs4Rj2XLoX1Zxa9McUereOdXA1iHna2k5JNxle7/S32dyYcH2solQ+aBCbVeAYPwoqBkzDT/nMI4fe0LwAw=="}
    """.trimIndent())
    private val verifier = ReleaseManifestVerifier(
        mapOf("test" to TrustedReleaseKey("D2//hrGBytAXmGOu0m0n3h9qr2W9ofY1tFuj2gLXIm4=")),
    )

    @Test
    fun verifiesEd25519ManifestAndAssetDigest() {
        assertTrue(verifier.verifyManifest(manifest, now = 1798356845).ok)
        assertTrue(verifier.verifyAsset(manifest, "ZeroProxy-test.apk", "apk-bytes".toByteArray(), now = 1798356845).ok)
    }

    @Test
    fun rejectsTamperedAsset() {
        assertFalse(verifier.verifyAsset(manifest, "ZeroProxy-test.apk", "tampered".toByteArray(), now = 1798356845).ok)
    }

    @Test
    fun rejectsTamperedManifest() {
        manifest.put("version", "0.2.0")
        assertFalse(verifier.verifyManifest(manifest, now = 1798356845).ok)
    }
}
