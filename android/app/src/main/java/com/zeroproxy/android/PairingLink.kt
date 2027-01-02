package com.zeroproxy.android

import org.json.JSONObject
import java.net.URI
import java.net.URLDecoder
import java.util.Base64

/** 一次性配对码或面板深链转换成应用需要的连接参数。
 * insecure 表示 HTTPS 自签证书跳过验证；HTTP 面板本身不需要该开关。 */
data class PairingInput(val panel: String, val code: String, val insecure: Boolean)

object PairingLink {
    fun parse(
        raw: String,
        fallbackPanel: String = "",
        fallbackInsecure: Boolean = false,
    ): PairingInput {
        val value = raw.trim()
        require(value.isNotEmpty()) { "配对码不能为空" }
        if (value.startsWith("ZPM1~")) return parsePortableCode(value, fallbackPanel)
        if (value.contains("://")) return parseDeepLink(value, fallbackPanel)
        return PairingInput(
            panel = normalizePanel(fallbackPanel),
            code = value,
            insecure = fallbackInsecure,
        )
    }

    fun normalizePanel(raw: String): String {
        val value = raw.trim()
        require(value.isNotEmpty()) { "面板地址不能为空" }
        val candidate = if (value.startsWith("http://") || value.startsWith("https://")) value else "https://$value"
        val uri = URI(candidate)
        require(uri.scheme == "http" || uri.scheme == "https") { "面板只支持 HTTP/HTTPS" }
        require(!uri.host.isNullOrBlank()) { "面板地址缺少主机名" }
        require(uri.rawQuery == null && uri.rawFragment == null) { "面板地址不能带查询参数或片段" }
        return candidate.trimEnd('/')
    }

    private fun parseDeepLink(raw: String, fallbackPanel: String): PairingInput {
        val uri = URI(raw)
        require(uri.scheme == "zeroproxy" && uri.host == "pair") { "深链只支持 zeroproxy://pair" }
        val params = uri.rawQuery.orEmpty().split('&')
            .mapNotNull { part ->
                val pieces = part.split('=', limit = 2)
                if (pieces.size != 2) return@mapNotNull null
                val key = URLDecoder.decode(pieces[0], "UTF-8")
                val value = URLDecoder.decode(pieces[1], "UTF-8")
                key to value
            }
            .toMap()
        val code = params["code"].orEmpty().trim()
        require(code.isNotEmpty()) { "深链缺少配对码" }
        val panel = params["panel"].orEmpty().ifBlank { fallbackPanel }
        return PairingInput(
            panel = normalizePanel(panel),
            code = code,
            insecure = params["insecure"] == "1" || params["insecure"]?.lowercase() == "true",
        )
    }

    private fun parsePortableCode(raw: String, fallbackPanel: String): PairingInput {
        val pieces = raw.split('~')
        require(pieces.size >= 3 && pieces[1].isNotEmpty()) { "ZPM1 配对码格式无效" }
        val decoded = try {
            Base64.getUrlDecoder().decode(pieces[1])
        } catch (error: IllegalArgumentException) {
            throw IllegalArgumentException("ZPM1 配对码内容无效", error)
        }
        val payload = JSONObject(decoded.toString(Charsets.UTF_8))
        val code = payload.optString("c").trim()
        require(code.isNotEmpty()) { "ZPM1 配对码缺少 code" }
        val panel = payload.optString("p").ifBlank { fallbackPanel }
        return PairingInput(
            panel = normalizePanel(panel),
            code = code,
            insecure = payload.optInt("i") == 1,
        )
    }
}
