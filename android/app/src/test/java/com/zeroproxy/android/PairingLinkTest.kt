package com.zeroproxy.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingLinkTest {
    @Test
    fun parsesPanelDeepLink() {
        val input = PairingLink.parse(
            "zeroproxy://pair?panel=https%3A%2F%2Fpanel.example%2F&code=ZP-TEST&insecure=1",
        )
        assertEquals("https://panel.example", input.panel)
        assertEquals("ZP-TEST", input.code)
        assertTrue(input.insecure)
    }

    @Test
    fun parsesPortablePairingCode() {
        val payload = "{\"v\":1,\"p\":\"https://panel.example\",\"c\":\"ZP-TEST\",\"i\":1}"
        val encoded = java.util.Base64.getUrlEncoder().withoutPadding()
            .encodeToString(payload.toByteArray())
        val input = PairingLink.parse("ZPM1~$encoded~abc123")
        assertEquals("https://panel.example", input.panel)
        assertEquals("ZP-TEST", input.code)
        assertTrue(input.insecure)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsMissingPairingCode() {
        PairingLink.parse("zeroproxy://pair?panel=https%3A%2F%2Fpanel.example")
    }

    @Test
    fun parsesRawCodeWithHttpPanelFallback() {
        val input = PairingLink.parse("ZP-TEST", "http://127.0.0.1:8899/")
        assertEquals("http://127.0.0.1:8899", input.panel)
        assertEquals("ZP-TEST", input.code)
        assertFalse(input.insecure)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsRawCodeWithoutPanel() {
        PairingLink.parse("ZP-TEST")
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsForeignDeepLinkScheme() {
        PairingLink.parse("https://pair?panel=https%3A%2F%2Fpanel.example&code=ZP-TEST")
    }

    @Test
    fun keepsManualTlsFallbackForRawPairingCode() {
        val input = PairingLink.parse("ZP-TEST", "https://panel.example", fallbackInsecure = true)
        assertTrue(input.insecure)
    }
}
